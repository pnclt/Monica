package com.monica.agent;

import android.accessibilityservice.*;
import android.app.KeyguardManager;
import android.content.Context;
import android.graphics.Bitmap;
import android.os.SystemClock;
import android.os.PowerManager;
import android.util.DisplayMetrics;
import android.view.Display;
import android.view.accessibility.*;
import com.monica.agent.thirdparty.MobiGestures;
import org.json.JSONObject;
import java.io.*;
import java.security.MessageDigest;
import java.util.UUID;

/** In-process controller. No shell, network endpoint, instrumentation or host callback. */
final class PhoneController {
    static final ScreenshotPolicy SCREENSHOTS=new ScreenshotPolicy();
    private static final NativeOperationGate NATIVE_OPERATIONS=new NativeOperationGate();
    static boolean nativeOperationPending() { return NATIVE_OPERATIONS.busy(); }
    static long beginNativeInput() { return NATIVE_OPERATIONS.begin(); }
    static void settleNativeInput(long id) { NATIVE_OPERATIONS.settle(id); }
    interface Result<T> { void success(T value);void failure(String error); }
    static final class Frame {
        final String id=UUID.randomUUID().toString();
        final long capturedElapsed=SystemClock.elapsedRealtime();
        final Bitmap bitmap;
        final String packageName;
        File file;
        String sha256;
        Frame(Bitmap bitmap,String packageName) { this.bitmap=bitmap;this.packageName=packageName; }
        JSONObject metadata() { return Json.obj("frame_id",id,"width",bitmap.getWidth(),"height",bitmap.getHeight(),
            "package",packageName,"path",file.getAbsolutePath(),"sha256",sha256,"captured_elapsed_ms",capturedElapsed); }
    }
    final AgentAccessibilityService service;
    RunRecord record;
    Runnable onDispatched;
    private String scope;
    private long expires;
    private int generation;
    private boolean busy;
    private long lastCapture;
    private Frame lastFrame;
    PhoneController(AgentAccessibilityService service) { this.service=service; }
    void arm(String target,RunRecord run) {
        stop();scope=target;expires=SystemClock.elapsedRealtime()+10*60*1000;record=run;
        emit("session_armed",Json.obj("target_package",target,"expires_elapsed_ms",expires));
    }
    void stop() {
        if(scope!=null) {
            emit("session_stopped",Json.obj("pending_action_may_have_been_submitted",busy));
            if(record!=null&&record.mode.startsWith("manual"))record.finishStatus("closed_unverified","手动控制会话已关闭，请核对实际页面效果");
        }
        generation++;scope=null;busy=false;
        if(lastFrame!=null&&!lastFrame.bitmap.isRecycled())lastFrame.bitmap.recycle();lastFrame=null;
    }
    boolean isArmed() { return scope!=null&&SystemClock.elapsedRealtime()<expires; }
    int sessionToken() { return generation; }
    void emit(String stage,JSONObject detail) { if(record!=null)record.event(stage,detail);if("action_dispatched".equals(stage)&&onDispatched!=null)onDispatched.run(); }
    String activePackage() {
        String active=null;
        for(AccessibilityWindowInfo window:service.getWindows()) {
            if(window.getType()!=AccessibilityWindowInfo.TYPE_APPLICATION||(!window.isActive()&&!window.isFocused()))continue;
            AccessibilityNodeInfo root=window.getRoot();
            if(root!=null) { try { if(root.getPackageName()!=null) { String pkg=root.getPackageName().toString();if(window.isFocused())return pkg;active=pkg; } } finally { root.recycle(); } }
        }
        if(active!=null)return active;
        AccessibilityNodeInfo root=service.getRootInActiveWindow();
        if(root!=null) { try { if(root.getPackageName()!=null)return root.getPackageName().toString(); } finally { root.recycle(); } }
        return "unknown";
    }
    /** Root/focus gaps are unknown; other apps, dialogs and overlays remain explicit blockers. */
    StreamWindowPolicy.State streamWindowState(String target) {
        android.view.WindowManager wm=service.getSystemService(android.view.WindowManager.class);android.view.WindowMetrics metrics=wm.getMaximumWindowMetrics();android.graphics.Rect display=metrics.getBounds();
        android.graphics.Insets bars=metrics.getWindowInsets().getInsetsIgnoringVisibility(android.view.WindowInsets.Type.statusBars()|android.view.WindowInsets.Type.navigationBars()|android.view.WindowInsets.Type.displayCutout());
        java.util.ArrayList<StreamWindowPolicy.Window> windows=new java.util.ArrayList<>();
        for(AccessibilityWindowInfo window:service.getWindows()) {
            android.graphics.Rect bounds=new android.graphics.Rect();window.getBoundsInScreen(bounds);if(bounds.isEmpty())continue;
            AccessibilityNodeInfo root=window.getRoot();String pkg=null;try { if(root!=null&&root.getPackageName()!=null)pkg=root.getPackageName().toString(); }finally { if(root!=null)root.recycle(); }
            boolean inBar=bounds.bottom<=display.top+bars.top||bounds.top>=display.bottom-bars.bottom||bounds.right<=display.left+bars.left||bounds.left>=display.right-bars.right;
            windows.add(new StreamWindowPolicy.Window(window.getType(),pkg,window.isActive(),window.isFocused(),inBar));
        }
        return StreamWindowPolicy.assess(target,service.getPackageName(),AgentInputMethodService.streamBoundTo(target),windows);
    }
    private void guard() {
        if(NATIVE_OPERATIONS.busy())throw new IllegalStateException("原生手势尚未结算，禁止下一操作");
        if(AgentAccessibilityService.instance!=service||!ServiceAccess.enabled(service))throw new IllegalStateException("手机控制服务或授权已断开");
        if(scope==null||SystemClock.elapsedRealtime()>expires)throw new IllegalStateException("控制会话未开启或已过期");
        KeyguardManager keyguard=(KeyguardManager)service.getSystemService(Context.KEYGUARD_SERVICE);
        if(keyguard.isKeyguardLocked())throw new IllegalStateException("手机已锁屏，停止注入操作");
        if(!((PowerManager)service.getSystemService(Context.POWER_SERVICE)).isInteractive())throw new IllegalStateException("手机已息屏，停止注入操作");
        if(record!=null&&record.detached)UsbState.get(service).requireDetached(record.startedElapsed);
        String actual=activePackage();
        if(!scope.equals(actual))throw new IllegalStateException("前台App不符合授权范围："+actual);
    }
    boolean allowsInput(String pkg) { try { guard();return scope.equals(pkg); } catch(Exception e) { return false; } }
    private void frameGuard(Frame frame,float... coordinates) {
        guard();
        if(frame==null||!scope.equals(frame.packageName)||SystemClock.elapsedRealtime()-frame.capturedElapsed>5000)
            throw new IllegalStateException("截图已过期或不属于当前App");
        DisplayMetrics current=new DisplayMetrics();service.getSystemService(android.view.WindowManager.class).getDefaultDisplay().getRealMetrics(current);
        if(current.widthPixels!=frame.bitmap.getWidth()||current.heightPixels!=frame.bitmap.getHeight())throw new IllegalStateException("屏幕几何变化，需要重新截图");
        for(int i=0;i<coordinates.length;i++) {
            float limit=i%2==0?current.widthPixels:current.heightPixels;
            if(!Float.isFinite(coordinates[i])||coordinates[i]<0||coordinates[i]>=limit)throw new IllegalArgumentException("坐标超出当前截图");
        }
    }
    void capture(String label,Result<Frame> callback) {
        try { guard();if(busy)throw new IllegalStateException("控制器正在执行另一个操作"); }
        catch(Exception e) { callback.failure(e.getMessage());return; }
        busy=true;int token=generation;final RunRecord captureRecord=record;final String capturePackage=scope;
        long delay=SCREENSHOTS.delay(SystemClock.uptimeMillis());
        service.handler.postDelayed(new Runnable() { public void run() {
            try { guard();if(token!=generation)throw new IllegalStateException("控制会话已停止"); }
            catch(Exception e) { if(token==generation)busy=false;callback.failure(e.getMessage());return; }
            final long screenshotTicket=SCREENSHOTS.acquire(SystemClock.uptimeMillis());if(screenshotTicket==0) { service.handler.postDelayed(this,Math.max(1,SCREENSHOTS.delay(SystemClock.uptimeMillis())));return; }
            long start=SystemClock.elapsedRealtime();lastCapture=start;
            try { service.takeScreenshot(Display.DEFAULT_DISPLAY,service.getMainExecutor(),new AccessibilityService.TakeScreenshotCallback() {
                @Override public void onSuccess(AccessibilityService.ScreenshotResult result) {
                    SCREENSHOTS.settle(screenshotTicket);
                    if(token!=generation) { result.getHardwareBuffer().close();return; }
                    Bitmap software=null;
                    try {
                        Bitmap hardware=Bitmap.wrapHardwareBuffer(result.getHardwareBuffer(),result.getColorSpace());
                        if(hardware==null)throw new IOException("Screenshot bitmap is empty");
                        software=hardware.copy(Bitmap.Config.ARGB_8888,false);hardware.recycle();
                    } catch(Exception error) { if(token==generation) { busy=false;callback.failure(error.toString()); } }
                    finally { result.getHardwareBuffer().close(); }
                    if(software==null)return;
                    final Bitmap bitmap=software;
                    try { service.io.execute(()->{
                        try {
                            Frame frame=new Frame(bitmap,capturePackage);
                            frame.file=new File(captureRecord.directory,frame.id+".png");
                            try(FileOutputStream out=new FileOutputStream(frame.file)) { if(!bitmap.compress(Bitmap.CompressFormat.PNG,100,out))throw new IOException("PNG encode failed"); }
                            MessageDigest digest=MessageDigest.getInstance("SHA-256");
                            try(InputStream in=new FileInputStream(frame.file)) { byte[] buf=new byte[16384];int n;while((n=in.read(buf))!=-1)digest.update(buf,0,n); }
                            StringBuilder hex=new StringBuilder();for(byte b:digest.digest())hex.append(String.format("%02x",b));frame.sha256=hex.toString();
                            service.handler.post(()->{
                                if(token!=generation) { bitmap.recycle();return; }
                                busy=false;
                                try { guard(); } catch(Exception e) { bitmap.recycle();callback.failure(e.getMessage());return; }
                                if(lastFrame!=null&&!lastFrame.bitmap.isRecycled())lastFrame.bitmap.recycle();lastFrame=frame;
                                emit("screenshot_saved",Json.obj("label",label,"frame",frame.metadata(),"capture_and_save_ms",SystemClock.elapsedRealtime()-start,"source","AccessibilityService.takeScreenshot"));
                                callback.success(frame);
                            });
                        } catch(Exception error) { service.handler.post(()->{bitmap.recycle();if(token==generation) {busy=false;callback.failure(error.toString());}}); }
                    }); }catch(java.util.concurrent.RejectedExecutionException error) { bitmap.recycle();if(token==generation) {busy=false;callback.failure("截图服务已停止");} }
                }
                @Override public void onFailure(int error) { SCREENSHOTS.settle(screenshotTicket);if(token==generation) {busy=false;callback.failure("系统截图失败，错误码="+error);} }
            }); } catch(Exception error) { SCREENSHOTS.settle(screenshotTicket);if(token==generation) {busy=false;callback.failure(error.getMessage());} }
        } },delay);
    }
    void tap(Frame frame,float x,float y,Result<JSONObject> callback) {
        try { frameGuard(frame,x,y);gesture(frame,new float[]{x,y},MobiGestures.click(x,y),"tap",callback); }
        catch(Exception error) { callback.failure(error.getMessage()); }
    }
    void back(Frame frame,Result<JSONObject> callback) {
        try {
            frameGuard(frame);if(busy)throw new IllegalStateException("控制器忙");
            String id=UUID.randomUUID().toString();emit("action_prepared",Json.obj("operation_id",id,"kind","back","frame_id",frame.id));
            if(!service.performGlobalAction(AccessibilityService.GLOBAL_ACTION_BACK))throw new IllegalStateException("系统未接受返回操作");
            emit("action_dispatched",Json.obj("operation_id",id,"kind","back"));
            callback.success(Json.obj("operation_id",id,"submitted",true,"effect_verified",false));
        }catch(Exception error) { callback.failure(error.getMessage()); }
    }
    void background(Frame frame,Result<JSONObject> callback) {
        try {
            frameGuard(frame);if(busy)throw new IllegalStateException("Controller busy");
            if(streamWindowState(scope)!=StreamWindowPolicy.State.SAFE)throw new IllegalStateException("Foreground windows cannot be safely confirmed");
            android.content.Intent home=new android.content.Intent(android.content.Intent.ACTION_MAIN).addCategory(android.content.Intent.CATEGORY_HOME);
            android.content.pm.ResolveInfo resolved=service.getPackageManager().resolveActivity(home,android.content.pm.PackageManager.MATCH_DEFAULT_ONLY);
            final String launcher=resolved==null||resolved.activityInfo==null?null:resolved.activityInfo.packageName;
            if(launcher==null||"android".equals(launcher)||launcher.equals(scope))throw new IllegalStateException("Default launcher cannot be verified");
            final String target=scope,id=UUID.randomUUID().toString();final int token=generation;final long limit=SystemClock.elapsedRealtime()+2000;
            emit("action_prepared",Json.obj("operation_id",id,"kind","app.background","frame_id",frame.id));
            if(!service.performGlobalAction(AccessibilityService.GLOBAL_ACTION_HOME))throw new IllegalStateException("System rejected HOME");
            emit("action_dispatched",Json.obj("operation_id",id,"kind","app.background"));
            service.handler.postDelayed(new Runnable() { public void run() {
                if(token!=generation)return;
                String actual=activePackage();
                if(AppBackgroundPolicy.verified(target,launcher,actual))callback.success(Json.obj("operation_id",id,"app_backgrounded",true,"foreground_package",actual,"effect_verified",true));
                else if(SystemClock.elapsedRealtime()>=limit)callback.failure("HOME submitted; foreground outcome unknown");
                else service.handler.postDelayed(this,100);
            } },100);
        }catch(Exception error) { callback.failure(error.getMessage()); }
    }
    void swipe(Frame frame,float x,float y,float endX,float endY,long duration,Result<JSONObject> callback) {
        if(duration<100||duration>1500) { callback.failure("滑动时长必须100至1500毫秒");return; }
        try { frameGuard(frame,x,y,endX,endY);gesture(frame,new float[]{x,y,endX,endY},MobiGestures.swipe(x,y,endX,endY,duration),"swipe",callback); }
        catch(Exception error) { callback.failure(error.getMessage()); }
    }
    private void gesture(Frame frame,float[] points,GestureDescription gesture,String kind,Result<JSONObject> callback) {
        try { frameGuard(frame,points);if(busy)throw new IllegalStateException("控制器忙"); }
        catch(Exception e) { callback.failure(e.getMessage());return; }
        long nativeTicket;
        try { nativeTicket=NATIVE_OPERATIONS.begin(); }catch(Exception error) { callback.failure(error.getMessage());return; }
        busy=true;int token=generation;long start=SystemClock.elapsedRealtime();String operation=UUID.randomUUID().toString();
        emit("action_prepared",Json.obj("operation_id",operation,"kind",kind,"frame_id",frame.id,"coordinates",java.util.Arrays.toString(points)));
        boolean dispatched;
        try { dispatched=service.dispatchGesture(gesture,new AccessibilityService.GestureResultCallback() {
            @Override public void onCompleted(GestureDescription g) {
                NATIVE_OPERATIONS.settle(nativeTicket);
                if(token!=generation)return;
                busy=false;emit("gesture_completed",Json.obj("operation_id",operation,"kind",kind,"duration_ms",SystemClock.elapsedRealtime()-start));
                if(token!=generation)callback.failure("动作已提交但会话已停止，请核对界面");else callback.success(Json.obj("operation_id",operation,"gesture_completed",true));
            }
            @Override public void onCancelled(GestureDescription g) { NATIVE_OPERATIONS.settle(nativeTicket);if(token!=generation)return;busy=false;emit("gesture_cancelled",Json.obj("operation_id",operation));callback.failure("系统取消手势；不自动重试"); }
        },service.handler); }catch(RuntimeException error) { NATIVE_OPERATIONS.settle(nativeTicket);busy=false;callback.failure("系统拒绝原生手势");return; }
        if(!dispatched) { NATIVE_OPERATIONS.settle(nativeTicket);busy=false;emit("gesture_rejected",Json.obj("operation_id",operation));callback.failure("系统未接受手势"); }
        else emit("action_dispatched",Json.obj("operation_id",operation,"kind",kind));
    }
}
