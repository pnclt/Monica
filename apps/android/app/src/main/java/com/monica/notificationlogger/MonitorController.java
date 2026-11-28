package com.monica.notificationlogger;

import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.service.notification.NotificationListenerService;
import org.json.JSONArray;
import org.json.JSONObject;
import java.util.*;
import java.util.concurrent.Callable;
import java.util.concurrent.FutureTask;
import java.util.concurrent.TimeUnit;

/** Shared commands for the UI and the shell-only control provider. Mutations run on the main thread. */
final class MonitorController {
    static final String AUTHORITY = "com.monica.notificationlogger.control";
    private static final Handler MAIN = new Handler(Looper.getMainLooper());

    static ComponentName component(Context context) { return new ComponentName(context, NotificationCaptureService.class); }

    static boolean hasAccess(Context context) {
        if (android.os.Build.VERSION.SDK_INT >= 27)
            return context.getSystemService(android.app.NotificationManager.class)
                    .isNotificationListenerAccessGranted(component(context));
        String listeners = Settings.Secure.getString(context.getContentResolver(), "enabled_notification_listeners");
        if (listeners == null) return false;
        ComponentName ours = component(context);
        for (String name : listeners.split(":")) if (ours.equals(ComponentName.unflattenFromString(name))) return true;
        return false;
    }

    static boolean componentEnabled(Context context) {
        int state = context.getPackageManager().getComponentEnabledSetting(component(context));
        return state == PackageManager.COMPONENT_ENABLED_STATE_DEFAULT || state == PackageManager.COMPONENT_ENABLED_STATE_ENABLED;
    }

    static JSONObject status(Context context) throws Exception {
        MonitorSettings settings = new MonitorSettings(context);
        boolean allowed = hasAccess(context), desired = settings.isServiceEnabled();
        boolean connected = NotificationCaptureService.isConnected(), enabled = componentEnabled(context);
        String state;
        if (!desired || !enabled) state = connected ? "stopping" : "stopped";
        else if (!allowed) state = "permission_required";
        else if (!connected) state = "waiting_connection";
        else if (!settings.isEnabled()) state = "paused";
        else if (settings.packages().isEmpty()) state = "no_apps_selected";
        else state = "listening";
        JSONObject result = new JSONObject();
        result.put("state", state);
        result.put("permission_granted", allowed);
        result.put("service_enabled", desired);
        result.put("component_enabled", enabled);
        result.put("listener_connected", connected);
        result.put("recording_enabled", settings.isEnabled());
        result.put("content_enabled", settings.includesContent());
        result.put("selected_packages", new JSONArray(new TreeSet<>(settings.packages())));
        result.put("storage_error", EventLog.lastError() == null ? JSONObject.NULL : EventLog.lastError());
        return result;
    }

    static void setServiceEnabled(Context context, boolean enabled) throws Exception {
        onMain(() -> {
            new MonitorSettings(context).setServiceEnabled(enabled);
            if (!enabled) {
                try { NotificationCaptureService.unbindIfConnected(); }
                catch (RuntimeException e) { android.util.Log.w(EventLog.TAG, "Unbind failed; disabling listener component", e); }
            }
            context.getPackageManager().setComponentEnabledSetting(component(context), enabled
                    ? PackageManager.COMPONENT_ENABLED_STATE_ENABLED : PackageManager.COMPONENT_ENABLED_STATE_DISABLED,
                    PackageManager.DONT_KILL_APP);
            if (enabled && hasAccess(context) && !NotificationCaptureService.isConnected())
                NotificationListenerService.requestRebind(component(context));
            EventLog.lifecycle(context, enabled ? "service_start_requested" : "service_stop_requested");
            EventLog.notifyChanged();
            return null;
        });
    }

    static void setRecording(Context context, boolean enabled) throws Exception {
        onMain(() -> {
            new MonitorSettings(context).saveControlValue("enabled", enabled);
            EventLog.lifecycle(context, enabled ? "monitor_resumed" : "monitor_paused");
            EventLog.notifyChanged(); return null;
        });
    }

    static void setContent(Context context, boolean enabled) throws Exception {
        onMain(() -> {
            new MonitorSettings(context).saveControlValue("include_content", enabled);
            EventLog.lifecycle(context, enabled ? "content_capture_enabled" : "content_capture_disabled");
            EventLog.notifyChanged(); return null;
        });
    }

    static Set<String> parsePackages(String argument) {
        Set<String> result = new TreeSet<>();
        if (argument == null || argument.trim().isEmpty()) return result;
        if (argument.length() > 32768) throw new IllegalArgumentException("包名列表过长");
        for (String pkg : argument.trim().split("[\\s,;，；]+")) {
            if (!pkg.matches("[A-Za-z_][A-Za-z0-9_]*(\\.[A-Za-z_][A-Za-z0-9_]*)+"))
                throw new IllegalArgumentException("包名格式不正确：" + pkg);
            result.add(pkg);
        }
        if (result.size() > 256) throw new IllegalArgumentException("最多监控 256 个 App");
        return result;
    }

    static void changePackages(Context context, String operation, String argument) throws Exception {
        Set<String> requested = parsePackages(argument);
        if (!operation.equals("packages_set") && requested.isEmpty()) throw new IllegalArgumentException("请提供包名");
        onMain(() -> {
            MonitorSettings settings = new MonitorSettings(context);
            Set<String> packages = operation.equals("packages_set") ? new TreeSet<>() : settings.packages();
            if (operation.equals("packages_remove")) packages.removeAll(requested); else packages.addAll(requested);
            if (packages.size() > 256) throw new IllegalArgumentException("最多监控 256 个 App");
            settings.savePackages(packages);
            EventLog.lifecycle(context, "monitored_apps_changed");
            EventLog.notifyChanged(); return null;
        });
    }

    static JSONArray apps(Context context, String search) throws Exception {
        PackageManager pm = context.getPackageManager();
        Map<String, String> labels = new TreeMap<>();
        Intent launcher = new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER);
        for (ResolveInfo item : pm.queryIntentActivities(launcher, 0)) {
            if (!context.getPackageName().equals(item.activityInfo.packageName))
                labels.put(item.activityInfo.packageName, item.loadLabel(pm).toString());
        }
        Set<String> selected = new MonitorSettings(context).packages();
        for (String pkg : selected) if (!labels.containsKey(pkg)) labels.put(pkg, pkg);
        String term = search == null ? "" : search.toLowerCase(Locale.ROOT);
        JSONArray apps = new JSONArray();
        for (Map.Entry<String, String> item : labels.entrySet()) {
            if (!item.getKey().toLowerCase(Locale.ROOT).contains(term)
                    && !item.getValue().toLowerCase(Locale.ROOT).contains(term)) continue;
            JSONObject app = new JSONObject();
            app.put("package", item.getKey()); app.put("label", item.getValue());
            app.put("selected", selected.contains(item.getKey())); apps.put(app);
        }
        return apps;
    }

    private static <T> T onMain(Callable<T> action) throws Exception {
        if (Looper.myLooper() == Looper.getMainLooper()) return action.call();
        FutureTask<T> task = new FutureTask<>(action);
        MAIN.post(task);
        try { return task.get(8, TimeUnit.SECONDS); }
        catch (java.util.concurrent.ExecutionException e) {
            Throwable cause = e.getCause();
            if (cause instanceof Exception) throw (Exception) cause;
            throw new IllegalStateException(cause);
        }
    }
}
