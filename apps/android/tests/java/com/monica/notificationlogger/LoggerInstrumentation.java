package com.monica.notificationlogger;

import android.app.Instrumentation;
import android.content.Context;
import android.content.ContextWrapper;
import android.content.SharedPreferences;
import android.net.Uri;
import android.os.Bundle;
import android.os.ParcelFileDescriptor;
import android.provider.Settings;
import org.json.JSONArray;
import org.json.JSONObject;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.*;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

/** Uses real system notifications from com.android.shell; never selects messaging Apps. */
public final class LoggerInstrumentation extends Instrumentation {
    private static final String COMPONENT = "com.monica.notificationlogger/.NotificationCaptureService";
    private Context app;
    private final JSONArray checks = new JSONArray();
    private final String token = "monica_test_" + System.currentTimeMillis();

    @Override public void onCreate(Bundle arguments) { super.onCreate(arguments); start(); }

    @Override public void onStart() {
        app = getTargetContext();
        MonitorSettings settings = new MonitorSettings(app);
        Set<String> oldPackages = settings.packages();
        boolean oldEnabled = settings.isEnabled(), oldContent = settings.includesContent();
        boolean oldService = settings.isServiceEnabled();
        int oldComponent = app.getPackageManager().getComponentEnabledSetting(MonitorController.component(app));
        String oldAccess = Settings.Secure.getString(app.getContentResolver(), "enabled_notification_listeners");
        boolean hadAccess = oldAccess != null && oldAccess.contains("com.monica.notificationlogger/");
        Bundle result = new Bundle();
        int resultCode = 0;
        try {
            settings.setPackages(Collections.singleton("com.android.shell"));
            settings.setEnabled(true);
            settings.setIncludesContent(true);
            MonitorController.setServiceEnabled(app, true);
            shell("cmd notification allow_listener " + COMPONENT);
            awaitConnected(true);
            record("system_listener_connected", NotificationCaptureService.isConnected());

            post("allowed", "第一条测试消息");
            JSONObject first = awaitEvent("allowed");
            record("real_system_callback", first.optString("package").equals("com.android.shell"));
            record("utf8_content_capture", first.optString("title").equals("Monica中文测试")
                    && first.optString("text").equals("第一条测试消息"));

            post("allowed", "更新后的消息");
            JSONObject update = awaitText("allowed", "更新后的消息");
            record("notification_update_detected", update.optBoolean("is_update_in_session"));

            settings.setEnabled(false);
            post("paused", "must not be stored");
            Thread.sleep(1200);
            idle(app);
            record("pause_blocks_capture", find("paused") == null);

            settings.setEnabled(true);
            settings.setPackages(Collections.singleton("com.example.unselected"));
            post("filtered", "must not be stored");
            Thread.sleep(1200);
            idle(app);
            record("unselected_app_is_filtered", find("filtered") == null);

            settings.setPackages(Collections.emptySet());
            post("empty", "must not be stored");
            Thread.sleep(1200);
            idle(app);
            record("empty_selection_captures_nothing", find("empty") == null);

            settings.setPackages(Collections.singleton("com.android.shell"));
            settings.setIncludesContent(false);
            post("metadata", "private test content");
            JSONObject metadata = awaitEvent("metadata");
            record("content_disabled_omits_text", !metadata.optBoolean("content_included")
                    && !metadata.has("title") && !metadata.has("text") && !metadata.has("messages"));

            shell("cmd notification disallow_listener " + COMPONENT);
            awaitConnected(false);
            shell("cmd notification allow_listener " + COMPONENT);
            awaitConnected(true);
            post("reconnected", "after reconnect");
            record("capture_after_listener_reconnect", awaitEvent("reconnected") != null);

            checkControlApi();

            File export = new File(app.getCacheDir(), "instrumentation-export.jsonl");
            exportTo(app, export);
            String exported = new String(Files.readAllBytes(export.toPath()), StandardCharsets.UTF_8);
            record("export_preserves_jsonl_and_unicode", exported.contains("第一条测试消息") && exported.endsWith("\n"));
            for (String line : exported.split("\n")) new JSONObject(line);
            record("export_has_valid_json_per_line", true);

            checkRotation();
            resultCode = -1;
        } catch (Throwable failure) {
            result.putString("stream", "\nFAIL: " + failure + "\n" + checks.toString() + "\n");
        } finally {
            if (!hadAccess) {
                try { shell("cmd notification disallow_listener " + COMPONENT); } catch (Exception ignored) {}
            }
            // finish() may terminate the target process immediately; apply() is not sufficient here.
            boolean restored = app.getSharedPreferences("monitor", Context.MODE_PRIVATE).edit()
                    .putStringSet("packages", new HashSet<>(oldPackages))
                    .putBoolean("enabled", oldEnabled)
                    .putBoolean("include_content", oldContent)
                    .putBoolean("service_enabled", oldService).commit();
            if (!restored) {
                resultCode = 0;
                result.putString("stream", "\nFAIL: could not restore monitor preferences\n");
            }
            try {
                MonitorController.setServiceEnabled(app, oldService);
                runOnMainSync(() -> app.getPackageManager().setComponentEnabledSetting(MonitorController.component(app),
                        oldComponent, android.content.pm.PackageManager.DONT_KILL_APP));
                record("original_configuration_restored", settings.packages().equals(oldPackages)
                        && settings.isEnabled() == oldEnabled && settings.includesContent() == oldContent
                        && settings.isServiceEnabled() == oldService);
            } catch (Exception error) {
                resultCode = 0;
                result.putString("stream", "\nFAIL: restore: " + error + "\n");
            }
        }
        if (resultCode == -1) {
            try { result.putString("stream", "\nPASS: " + checks.length() + " checks\n" + checks.toString(2) + "\n"); }
            catch (Exception ignored) {}
            result.putString("report", checks.toString());
        }
        finish(resultCode, result);
    }

    private void checkControlApi() throws Exception {
        JSONObject status = control("status", null);
        record("control_status_has_actual_connection", status.getJSONObject("status").getBoolean("listener_connected"));
        JSONObject apps = control("apps", "com.android.shell");
        boolean found = false;
        JSONArray candidates = apps.getJSONArray("apps");
        for (int i = 0; i < candidates.length(); i++) found |= candidates.getJSONObject(i).optString("package").equals("com.android.shell");
        record("control_can_find_app_by_package", found);
        control("packages_add", "com.example.synthetic");
        record("control_adds_package", new MonitorSettings(app).packages().contains("com.example.synthetic"));
        control("packages_remove", "com.example.synthetic");
        record("control_removes_package", !new MonitorSettings(app).packages().contains("com.example.synthetic"));
        Set<String> before = new MonitorSettings(app).packages();
        Bundle invalid = app.getContentResolver().call(Uri.parse("content://" + MonitorController.AUTHORITY), "packages_set", "bad;reboot", null);
        JSONObject rejected = new JSONObject(invalid.getString("result"));
        record("control_rejects_invalid_package_atomically", !rejected.getBoolean("ok") && new MonitorSettings(app).packages().equals(before));
        Bundle unknown = app.getContentResolver().call(Uri.parse("content://" + MonitorController.AUTHORITY), "execute_sql", "DELETE", null);
        record("control_rejects_unknown_commands", !new JSONObject(unknown.getString("result")).getBoolean("ok"));
        control("recording_pause", null);
        record("control_can_pause_recording", !new MonitorSettings(app).isEnabled());
        control("recording_resume", null);
        control("content_on", null);
        record("control_can_enable_content", new MonitorSettings(app).includesContent());
        control("content_off", null);
        control("service_stop", null);
        awaitConnected(false);
        record("service_stop_disconnects_listener", !NotificationCaptureService.isConnected()
                && !MonitorController.componentEnabled(app) && !new MonitorSettings(app).isServiceEnabled());
        post("stopped", "must_not_be_stored");
        Thread.sleep(1200);
        idle(app);
        record("stopped_service_does_not_capture", find("stopped") == null);
        android.app.Activity activity = startActivitySync(new android.content.Intent(app, MainActivity.class).addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK));
        Thread.sleep(1000);
        record("opening_ui_does_not_restart_stopped_service", !NotificationCaptureService.isConnected()
                && !MonitorController.componentEnabled(app));
        control("service_start", null);
        awaitConnected(true);
        post("started_again", "after_explicit_start");
        record("explicit_start_resumes_capture", awaitEvent("started_again") != null);
        runOnMainSync(() -> findButton(activity.getWindow().getDecorView(), "停止监听服务").performClick());
        awaitConnected(false);
        record("ui_stop_button_disconnects_listener", !MonitorController.componentEnabled(app));
        runOnMainSync(() -> findButton(activity.getWindow().getDecorView(), "开启监听服务").performClick());
        awaitConnected(true);
        record("ui_start_button_reconnects_listener", MonitorController.componentEnabled(app));
        runOnMainSync(() -> findButton(activity.getWindow().getDecorView(), "停止监听并退出").performClick());
        awaitConnected(false);
        record("ui_stop_and_exit_closes_task", activity.isFinishing() && !MonitorController.componentEnabled(app));
    }

    private android.widget.Button findButton(android.view.View view, String text) {
        if (view instanceof android.widget.Button && ((android.widget.Button) view).getText().toString().equals(text))
            return (android.widget.Button) view;
        if (view instanceof android.view.ViewGroup) {
            android.view.ViewGroup group = (android.view.ViewGroup) view;
            for (int i = 0; i < group.getChildCount(); i++) {
                android.widget.Button found = findButton(group.getChildAt(i), text);
                if (found != null) return found;
            }
        }
        return null;
    }

    private JSONObject control(String method, String argument) throws Exception {
        Bundle bundle = app.getContentResolver().call(Uri.parse("content://" + MonitorController.AUTHORITY), method, argument, null);
        JSONObject result = new JSONObject(bundle.getString("result"));
        if (!result.optBoolean("ok")) throw new AssertionError(result.toString());
        return result;
    }

    private void checkRotation() throws Exception {
        final File isolated = new File(app.getCacheDir(), "rotation-" + token);
        if (!isolated.mkdirs()) throw new IOException("Cannot create isolated rotation directory");
        Context context = new ContextWrapper(app) {
            @Override public File getFilesDir() { return isolated; }
            @Override public Context getApplicationContext() { return this; }
        };
        char[] chars = new char[1100000];
        Arrays.fill(chars, 'x');
        String payload = new String(chars);
        for (int i = 0; i < 5; i++) {
            JSONObject item = EventLog.event("rotation_test");
            item.put("sequence", i);
            item.put("payload", payload);
            EventLog.append(context, item);
        }
        idle(context);
        File[] files = new File(isolated, "notification-logs").listFiles();
        record("bounded_rotation_keeps_four_files", files != null && files.length == 4);
        File exported = new File(app.getCacheDir(), "rotation-export.jsonl");
        exportTo(context, exported);
        String[] lines = new String(Files.readAllBytes(exported.toPath()), StandardCharsets.UTF_8).trim().split("\n");
        boolean ordered = lines.length == 4;
        for (int i = 0; i < lines.length; i++) ordered &= new JSONObject(lines[i]).getInt("sequence") == i + 1;
        record("rotation_export_is_chronological", ordered);
        CountDownLatch cleared = new CountDownLatch(1);
        EventLog.clear(context, (value, failure) -> cleared.countDown());
        if (!cleared.await(10, TimeUnit.SECONDS)) throw new IOException("Clear timeout");
        record("clear_removes_all_archives", new File(isolated, "notification-logs").listFiles().length == 0);
        new File(isolated, "notification-logs").delete();
        isolated.delete();
        exported.delete();
    }

    private void exportTo(Context context, File file) throws Exception {
        CountDownLatch latch = new CountDownLatch(1);
        final Exception[] errors = new Exception[1];
        EventLog.export(context, Uri.fromFile(file), (count, failure) -> { errors[0] = failure; latch.countDown(); });
        if (!latch.await(15, TimeUnit.SECONDS)) throw new IOException("Export timeout");
        if (errors[0] != null) throw errors[0];
    }

    private void awaitConnected(boolean value) throws Exception {
        long deadline = System.currentTimeMillis() + 12000;
        while (NotificationCaptureService.isConnected() != value && System.currentTimeMillis() < deadline) Thread.sleep(100);
        if (NotificationCaptureService.isConnected() != value) throw new AssertionError("Listener connection timeout: " + value);
    }

    private void post(String name, String body) throws Exception {
        // UiAutomation tokenizes arguments itself; quote characters are literal, not shell syntax.
        shell("cmd notification post -t Monica中文测试 " + token + "_" + name + " " + body.replace(' ', '_'));
    }

    private JSONObject awaitEvent(String name) throws Exception { return awaitText(name, null); }
    private JSONObject awaitText(String name, String text) throws Exception {
        long deadline = System.currentTimeMillis() + 10000;
        while (System.currentTimeMillis() < deadline) {
            idle(app);
            JSONObject event = find(name);
            if (event != null && (text == null || event.optString("text").equals(text))) return event;
            Thread.sleep(100);
        }
        throw new AssertionError("No callback for " + name);
    }

    private JSONObject find(String name) throws Exception {
        File file = new File(app.getFilesDir(), "notification-logs/events.jsonl");
        if (!file.exists()) return null;
        JSONObject last = null;
        for (String line : Files.readAllLines(file.toPath(), StandardCharsets.UTF_8)) {
            JSONObject item = new JSONObject(line);
            if (item.optString("tag").equals(token + "_" + name)) last = item;
        }
        return last;
    }

    private void idle(Context context) throws Exception {
        CountDownLatch latch = new CountDownLatch(1);
        EventLog.preview(context, (value, failure) -> latch.countDown());
        if (!latch.await(15, TimeUnit.SECONDS)) throw new IOException("I/O timeout");
    }

    private void record(String name, boolean passed) throws Exception {
        JSONObject check = new JSONObject();
        check.put("check", name); check.put("passed", passed); checks.put(check);
        if (!passed) throw new AssertionError(name);
    }

    private String shell(String command) throws Exception {
        try (ParcelFileDescriptor descriptor = getUiAutomation().executeShellCommand(command);
             InputStream input = new ParcelFileDescriptor.AutoCloseInputStream(descriptor);
             ByteArrayOutputStream output = new ByteArrayOutputStream()) {
            byte[] buffer = new byte[4096];
            int n;
            while ((n = input.read(buffer)) != -1) output.write(buffer, 0, n);
            return output.toString("UTF-8");
        }
    }
}
