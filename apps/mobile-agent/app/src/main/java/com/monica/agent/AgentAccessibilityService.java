package com.monica.agent;

import android.accessibilityservice.AccessibilityService;
import android.content.*;
import android.database.ContentObserver;
import android.provider.Settings;
import android.os.*;
import android.view.accessibility.AccessibilityEvent;
import java.util.concurrent.*;

public final class AgentAccessibilityService extends AccessibilityService {
    static AgentAccessibilityService instance;
    final Handler handler=new Handler(Looper.getMainLooper());
    final ExecutorService io=Executors.newSingleThreadExecutor();
    PhoneController controller;
    ControlPanel panel;
    AgentRuntime runtime;
    VisionWorker vision;
    PageLearning learning;
    volatile int maintenanceEpoch;
    RunRecord maintenance;
    int beginMaintenance(RunRecord record) { maintenance=record;return ++maintenanceEpoch; }
    void finishMaintenance(int token) { if(maintenanceEpoch==token)maintenance=null; }
    private boolean receiverRegistered;
    private boolean observerRegistered;
    private final ContentObserver accessObserver=new ContentObserver(handler) {
        @Override public void onChange(boolean selfChange) { if(!ServiceAccess.enabled(AgentAccessibilityService.this))stopAll("无障碍权限已撤销"); }
    };
    private final BroadcastReceiver screenReceiver=new BroadcastReceiver() {
        @Override public void onReceive(Context context,Intent intent) { stopAll("手机已息屏，控制会话已撤销"); }
    };
    @Override protected void onServiceConnected() {
        super.onServiceConnected();stopAll("无障碍服务重新连接，旧会话已撤销");if(runtime!=null)runtime.shutdown();
        instance=this;UsbState.get(this);controller=new PhoneController(this);panel=new ControlPanel(this);
        // Keep old implementation files for evidence, but do not create an on-phone planner or model worker.
        runtime=null;if(learning!=null)learning.close();learning=null;if(vision==null)vision=new VisionWorker(this);
        if(!receiverRegistered) {
            IntentFilter filter=new IntentFilter(Intent.ACTION_SCREEN_OFF);
            if(Build.VERSION.SDK_INT>=33)registerReceiver(screenReceiver,filter,Context.RECEIVER_NOT_EXPORTED);else registerReceiver(screenReceiver,filter);
            receiverRegistered=true;
        }
        if(!observerRegistered) {
            getContentResolver().registerContentObserver(Settings.Secure.getUriFor(Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES),false,accessObserver);
            getContentResolver().registerContentObserver(Settings.Secure.getUriFor(Settings.Secure.ACCESSIBILITY_ENABLED),false,accessObserver);observerRegistered=true;
        }
    }
    @Override public void onAccessibilityEvent(AccessibilityEvent event) { if(event!=null&&(event.getEventType()==AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED||event.getEventType()==AccessibilityEvent.TYPE_WINDOWS_CHANGED)) { ScreenStreamService.foregroundChanged();RelayConnectionService.permissionsChanged(); } }
    void stopAll(String reason) {
        RelayConnectionService.localStopped(reason);
        maintenanceEpoch++;if(maintenance!=null) { maintenance.finishStatus("cancelled",reason);maintenance=null; }
        if(controller!=null&&controller.isArmed())controller.emit("control_revoked",Json.obj("reason",reason));
        if(runtime!=null)runtime.stop(reason);if(controller!=null)controller.stop();if(panel!=null)panel.hide();
        if(learning!=null)learning.stop(reason);
    }
    @Override public void onInterrupt() { stopAll("系统中断了无障碍服务"); }
    @Override public boolean onUnbind(Intent intent) { stopAll("无障碍授权或服务连接已撤销");if(runtime!=null)runtime.shutdown();return super.onUnbind(intent); }
    @Override public void onDestroy() {
        stopAll("手机控制服务已销毁");if(runtime!=null)runtime.shutdown();
        if(receiverRegistered) { unregisterReceiver(screenReceiver);receiverRegistered=false; }
        if(observerRegistered) { getContentResolver().unregisterContentObserver(accessObserver);observerRegistered=false; }
        if(vision!=null)vision.close();
        if(learning!=null)learning.close();
        if(instance==this)instance=null;io.shutdown();super.onDestroy();
    }
}
