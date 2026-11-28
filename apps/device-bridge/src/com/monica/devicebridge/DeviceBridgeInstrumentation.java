package com.monica.devicebridge;

import android.accessibilityservice.AccessibilityServiceInfo;
import android.app.Instrumentation;
import android.app.UiAutomation;
import android.content.Intent;
import android.content.pm.ResolveInfo;
import android.graphics.Bitmap;
import android.graphics.Rect;
import android.os.Build;
import android.os.Bundle;
import android.os.ParcelFileDescriptor;
import android.os.SystemClock;
import android.util.DisplayMetrics;
import android.view.KeyEvent;
import android.view.WindowManager;
import android.view.accessibility.AccessibilityEvent;
import android.view.accessibility.AccessibilityNodeInfo;
import android.view.accessibility.AccessibilityWindowInfo;
import org.json.JSONArray;
import org.json.JSONObject;
import java.io.File;
import java.io.FileOutputStream;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;

/** Finite ADB-started sessions; no Activity, network listener or background service. */
public final class DeviceBridgeInstrumentation extends Instrumentation {
    private static final int MAX_NODES = 3000, MAX_DEPTH = 70, MAX_EVENTS = 2048;
    private Bundle args;
    private UiAutomation automation;
    private final JSONArray events = new JSONArray();
    private int droppedEvents;
    private int width, height;
    private String homePackage = "";
    private volatile boolean collecting;

    @Override public void onCreate(Bundle arguments) {
        super.onCreate(arguments);
        args = arguments == null ? new Bundle() : arguments;
        start();
    }

    @Override public void onStart() {
        JSONObject report = new JSONObject();
        boolean ok = false;
        try {
            report.put("schema_version", 1);
            report.put("backend", "android.uiautomation");
            report.put("run_id", args.getString("run_id", "manual"));
            report.put("captured_at_epoch_ms", System.currentTimeMillis());
            report.put("mode", args.getString("mode", "snapshot"));
            automation = getUiAutomation(UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES);
            AccessibilityServiceInfo info = automation.getServiceInfo();
            info.flags |= AccessibilityServiceInfo.FLAG_REPORT_VIEW_IDS
                | AccessibilityServiceInfo.FLAG_INCLUDE_NOT_IMPORTANT_VIEWS
                | AccessibilityServiceInfo.FLAG_RETRIEVE_INTERACTIVE_WINDOWS;
            automation.setServiceInfo(info);
            DisplayMetrics metrics = new DisplayMetrics();
            ((WindowManager)getTargetContext().getSystemService(android.content.Context.WINDOW_SERVICE)).getDefaultDisplay().getRealMetrics(metrics);
            width = metrics.widthPixels; height = metrics.heightPixels;
            ResolveInfo home = getTargetContext().getPackageManager().resolveActivity(
                new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_HOME), 0);
            if (home != null && home.activityInfo != null) homePackage = home.activityInfo.packageName;
            JSONObject device = new JSONObject();
            device.put("manufacturer", Build.MANUFACTURER); device.put("model", Build.MODEL);
            device.put("android", Build.VERSION.RELEASE); device.put("sdk", Build.VERSION.SDK_INT);
            device.put("width", width); device.put("height", height); device.put("home_package", homePackage);
            report.put("device", device);
            collecting = true;
            automation.setOnAccessibilityEventListener(this::event);
            SystemClock.sleep(300);

            String mode = args.getString("mode", "snapshot");
            int count = integer("samples", 3, 1, 10);
            int settleMs = integer("settle_ms", 900, 0, 5000);
            int seconds = "observe".equals(mode) ? integer("seconds", 10, 1, 60) : 0;
            if ("control".equals(mode)) {
                report.put("before", snapshot());
                report.put("action", control());
                SystemClock.sleep(settleMs);
            } else if ("observe".equals(mode)) {
                report.put("before", snapshot());
                report.put("observation_seconds", seconds);
                SystemClock.sleep(seconds * 1000L);
            } else if (!"snapshot".equals(mode)) {
                throw new IllegalArgumentException("Unknown mode: " + mode);
            }

            report.put("snapshot", snapshot());
            JSONArray repeats = new JSONArray();
            for (int i=1; i<count; i++) {
                SystemClock.sleep(100);
                JSONObject sample = snapshot();
                sample.remove("nodes");
                repeats.put(sample);
            }
            report.put("repeat_samples", repeats);
            report.put("windows", windows());
            if ("true".equals(args.getString("screenshot", "true"))) {
                report.put("screenshot", screenshot());
            }
            ok = true;
        } catch (Throwable failure) {
            try {
                JSONObject error = new JSONObject();
                error.put("type", failure.getClass().getSimpleName());
                error.put("message", String.valueOf(failure.getMessage()));
                report.put("error", error);
            } catch (Exception ignored) { }
        } finally {
            collecting = false;
            try {
                synchronized(events) {
                    report.put("events", new JSONArray(events.toString()));
                    report.put("dropped_events", droppedEvents);
                }
                report.put("ok", ok);
                write("result.json", report.toString(2).getBytes(StandardCharsets.UTF_8));
            } catch (Throwable saveFailure) {
                ok = false;
            }
            Bundle result = new Bundle();
            result.putString("stream", (ok ? "DEVICE_BRIDGE_OK" : "DEVICE_BRIDGE_ERROR")
                + " run_id=" + args.getString("run_id", "manual") + "\n");
            finish(ok ? -1 : 0, result);
        }
    }

    private int integer(String name, int fallback, int min, int max) {
        int value = Integer.parseInt(args.getString(name, String.valueOf(fallback)));
        if (value < min || value > max) throw new IllegalArgumentException(name + " must be " + min + ".." + max);
        return value;
    }

    private void event(AccessibilityEvent event) {
        if (!collecting) return;
        try {
            JSONObject e = new JSONObject();
            e.put("received_at_epoch_ms", System.currentTimeMillis());
            e.put("event_uptime_ms", event.getEventTime());
            e.put("delivery_ms", SystemClock.uptimeMillis() - event.getEventTime());
            e.put("type", AccessibilityEvent.eventTypeToString(event.getEventType()));
            e.put("package", event.getPackageName() == null ? "" : event.getPackageName().toString());
            e.put("class", event.getClassName() == null ? "" : event.getClassName().toString());
            e.put("scroll_x", event.getScrollX()); e.put("scroll_y", event.getScrollY());
            e.put("from_index", event.getFromIndex()); e.put("to_index", event.getToIndex());
            e.put("item_count", event.getItemCount()); e.put("content_changes", event.getContentChangeTypes());
            synchronized(events) {
                if (events.length() < MAX_EVENTS) events.put(e); else droppedEvents++;
            }
        } catch (Exception ignored) { }
    }

    private JSONObject snapshot() throws Exception {
        long begin = SystemClock.elapsedRealtimeNanos();
        AccessibilityNodeInfo root = automation.getRootInActiveWindow();
        long rootDone = SystemClock.elapsedRealtimeNanos();
        JSONArray nodes = new JSONArray();
        boolean[] truncated = {false};
        if (root != null) {
            try { walk(root, -1, nodes, 0, truncated); } finally { root.recycle(); }
        }
        long done = SystemClock.elapsedRealtimeNanos();
        JSONObject result = new JSONObject();
        result.put("read_ms", (done-begin)/1000000.0);
        result.put("root_ms", (rootDone-begin)/1000000.0);
        result.put("traversal_ms", (done-rootDone)/1000000.0);
        result.put("captured_at_epoch_ms", System.currentTimeMillis());
        result.put("nodes", nodes); result.put("node_count", nodes.length());
        result.put("truncated", truncated[0]);
        int visible=0, clickable=0, labeled=0;
        for (int i=0; i<nodes.length(); i++) {
            JSONObject node=nodes.getJSONObject(i);
            if (node.getBoolean("visible_in_screen")) {
                visible++;
                if (node.getBoolean("clickable")) clickable++;
                if (!node.getString("text").isEmpty() || !node.getString("description").isEmpty()) labeled++;
            }
        }
        result.put("visible_nodes", visible); result.put("visible_clickable_nodes", clickable);
        result.put("visible_labeled_nodes", labeled);
        return result;
    }

    private void walk(AccessibilityNodeInfo node, int parent, JSONArray out, int depth, boolean[] truncated) throws Exception {
        if (depth > MAX_DEPTH || out.length() >= MAX_NODES) { truncated[0]=true; return; }
        int index=out.length();
        Rect bounds=new Rect(); node.getBoundsInScreen(bounds);
        JSONObject n=new JSONObject();
        n.put("index", index); n.put("parent", parent); n.put("window_id", node.getWindowId());
        n.put("text", string(node.getText())); n.put("description", string(node.getContentDescription()));
        n.put("resource_id", string(node.getViewIdResourceName()));
        n.put("class", string(node.getClassName())); n.put("package", string(node.getPackageName()));
        n.put("bounds", new JSONArray(new int[]{bounds.left,bounds.top,bounds.right,bounds.bottom}));
        n.put("visible", node.isVisibleToUser());
        n.put("visible_in_screen", node.isVisibleToUser() && !bounds.isEmpty()
            && bounds.right>0 && bounds.bottom>0 && bounds.left<width && bounds.top<height);
        n.put("enabled", node.isEnabled()); n.put("clickable", node.isClickable());
        n.put("long_clickable", node.isLongClickable()); n.put("scrollable", node.isScrollable());
        n.put("checkable", node.isCheckable()); n.put("checked", node.isChecked());
        n.put("selected", node.isSelected()); n.put("editable", node.isEditable());
        n.put("password", node.isPassword()); n.put("child_count", node.getChildCount());
        JSONArray actions=new JSONArray();
        for (AccessibilityNodeInfo.AccessibilityAction action:node.getActionList()) {
            JSONObject a=new JSONObject(); a.put("id",action.getId()); a.put("label",string(action.getLabel())); actions.put(a);
        }
        n.put("actions",actions); out.put(n);
        for (int i=0;i<node.getChildCount();i++) {
            AccessibilityNodeInfo child=node.getChild(i);
            if (child!=null) {
                try { walk(child,index,out,depth+1,truncated); } finally { child.recycle(); }
            }
            if (out.length()>=MAX_NODES) { truncated[0]=true; break; }
        }
    }

    private JSONArray windows() throws Exception {
        JSONArray out=new JSONArray();
        for (AccessibilityWindowInfo window:automation.getWindows()) {
            try {
                JSONObject w=new JSONObject();
                w.put("id",window.getId()); w.put("type",window.getType()); w.put("layer",window.getLayer());
                w.put("title",string(window.getTitle())); w.put("active",window.isActive()); w.put("focused",window.isFocused());
                Rect bounds=new Rect();window.getBoundsInScreen(bounds);
                w.put("bounds",new JSONArray(new int[]{bounds.left,bounds.top,bounds.right,bounds.bottom}));
                AccessibilityNodeInfo root=window.getRoot();JSONArray nodes=new JSONArray();boolean[] truncated={false};
                if (root!=null) { try { walk(root,-1,nodes,0,truncated); } finally { root.recycle(); } }
                w.put("nodes",nodes); w.put("truncated",truncated[0]);out.put(w);
            } finally { window.recycle(); }
        }
        return out;
    }

    private JSONObject control() throws Exception {
        String action=args.getString("action", "");
        JSONObject result=new JSONObject();result.put("name",action);
        boolean accepted;
        switch (action) {
            case "home": accepted=key(KeyEvent.KEYCODE_HOME);break;
            case "back": accepted=key(KeyEvent.KEYCODE_BACK);break;
            case "recents": accepted=key(KeyEvent.KEYCODE_APP_SWITCH);break;
            case "notifications": accepted=shell("cmd statusbar expand-notifications");break;
            case "quick-settings": accepted=shell("cmd statusbar expand-settings");break;
            case "collapse": accepted=shell("cmd statusbar collapse");break;
            case "tap":
                requireSystemWindow();
                accepted=gesture(integer("x",-1,0,width-1),integer("y",-1,0,height-1),-1,-1,0);break;
            case "swipe":
                requireSystemWindow();
                accepted=gesture(integer("x1",-1,0,width-1),integer("y1",-1,0,height-1),
                    integer("x2",-1,0,width-1),integer("y2",-1,0,height-1),integer("duration_ms",350,100,2000));break;
            case "click": case "scroll-forward": case "scroll-backward":
                requireSystemWindow();
                AccessibilityNodeInfo root=automation.getRootInActiveWindow();
                if (root==null) throw new IllegalStateException("No active window");
                List<AccessibilityNodeInfo> candidates=new ArrayList<>();
                try { find(root,candidates,!"click".equals(action)); } finally { root.recycle(); }
                if (candidates.size()!=1) {
                    for (AccessibilityNodeInfo n:candidates) n.recycle();
                    throw new IllegalArgumentException("Expected exactly one visible matching node, found "+candidates.size());
                }
                AccessibilityNodeInfo target=candidates.get(0);
                try {
                    if ("click".equals(action)) {
                        for (int depth=0;!target.isClickable() && depth<10;depth++) {
                            AccessibilityNodeInfo parent=target.getParent();
                            if (parent==null) break;
                            target.recycle();target=parent;
                        }
                        if (!target.isClickable() || !target.isEnabled()) throw new IllegalStateException("Matching node has no enabled clickable ancestor");
                    }
                    result.put("target_package",string(target.getPackageName()));
                    result.put("target_class",string(target.getClassName()));
                    accepted=target.performAction("click".equals(action)?AccessibilityNodeInfo.ACTION_CLICK:
                        "scroll-forward".equals(action)?AccessibilityNodeInfo.ACTION_SCROLL_FORWARD:AccessibilityNodeInfo.ACTION_SCROLL_BACKWARD);
                } finally { target.recycle(); }
                break;
            default: throw new IllegalArgumentException("Unknown control action: "+action);
        }
        // Acceptance is not proof that the intended screen transition happened.
        result.put("accepted",accepted);
        return result;
    }

    private void requireSystemWindow() {
        AccessibilityNodeInfo root=automation.getRootInActiveWindow();
        String pkg=root==null?"":string(root.getPackageName());
        if (root!=null) root.recycle();
        if (!pkg.equals(homePackage) && !pkg.equals("com.android.systemui") && !pkg.equals("com.android.settings"))
            throw new IllegalStateException("This version controls system windows only; active package="+pkg);
    }

    private void find(AccessibilityNodeInfo node,List<AccessibilityNodeInfo> matches,boolean scrolling) {
        String text=args.getString("text","");String id=args.getString("resource_id","");
        boolean selected=(!text.isEmpty() || !id.isEmpty());
        boolean match=node.isVisibleToUser() && node.isEnabled()
            && (text.isEmpty() || text.equals(string(node.getText())) || text.equals(string(node.getContentDescription())))
            && (id.isEmpty() || id.equals(node.getViewIdResourceName()))
            && (!scrolling || node.isScrollable());
        if (match && (selected || scrolling)) matches.add(AccessibilityNodeInfo.obtain(node));
        for (int i=0;i<node.getChildCount();i++) {
            AccessibilityNodeInfo child=node.getChild(i);
            if (child!=null) { try { find(child,matches,scrolling); } finally { child.recycle(); } }
        }
    }

    private boolean key(int code) {
        long now=SystemClock.uptimeMillis();
        boolean down=automation.injectInputEvent(new KeyEvent(now,now,KeyEvent.ACTION_DOWN,code,0),true);
        boolean up=automation.injectInputEvent(new KeyEvent(now,SystemClock.uptimeMillis(),KeyEvent.ACTION_UP,code,0),true);
        return down && up;
    }

    private boolean gesture(int x1,int y1,int x2,int y2,int duration) {
        try {
            // Coordinates and duration were range-checked before reaching this fixed command.
            return shell(duration>0 ? "input swipe "+x1+" "+y1+" "+x2+" "+y2+" "+duration
                : "input tap "+x1+" "+y1);
        } catch (Exception failure) {
            throw new IllegalStateException("System input command failed",failure);
        }
    }

    private boolean shell(String command) throws Exception {
        // Only fixed SystemUI commands and validated numeric input commands reach this method.
        ParcelFileDescriptor fd=automation.executeShellCommand(command);
        try (ParcelFileDescriptor.AutoCloseInputStream input=new ParcelFileDescriptor.AutoCloseInputStream(fd)) {
            byte[] buffer=new byte[1024];while (input.read(buffer)!=-1) { }
        }
        return true; // Dispatched; callers must inspect the resulting snapshot.
    }

    private JSONObject screenshot() throws Exception {
        JSONObject result=new JSONObject();Bitmap bitmap=automation.takeScreenshot();
        result.put("captured",bitmap!=null);result.put("file","screen.png");
        if (bitmap!=null) {
            try (FileOutputStream out=new FileOutputStream(new File(getContext().getFilesDir(),"screen.png"))) {
                if (!bitmap.compress(Bitmap.CompressFormat.PNG,100,out)) throw new IllegalStateException("PNG encoding failed");
            } finally { bitmap.recycle(); }
        }
        return result;
    }

    private void write(String name,byte[] bytes) throws Exception {
        try (FileOutputStream out=new FileOutputStream(new File(getContext().getFilesDir(),name))) { out.write(bytes); }
    }

    private static String string(CharSequence value) { return value==null?"":value.toString(); }
}
