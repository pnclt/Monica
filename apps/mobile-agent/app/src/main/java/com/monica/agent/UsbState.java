package com.monica.agent;

import android.content.*;
import android.os.Build;
import android.os.SystemClock;
import android.provider.Settings;
import org.json.JSONObject;

/** Records OS USB broadcasts, not a claim inferred from the absence of host traffic. */
final class UsbState {
    private static UsbState instance;
    private final Context context;
    private boolean known,connected,adb;
    private long lastConnectedElapsed;
    private UsbState(Context source) {
        context=source.getApplicationContext();
        IntentFilter filter=new IntentFilter("android.hardware.usb.action.USB_STATE");
        BroadcastReceiver receiver=new BroadcastReceiver() {
            @Override public void onReceive(Context c,Intent intent) { update(intent); }
        };
        Intent sticky=Build.VERSION.SDK_INT>=33?context.registerReceiver(receiver,filter,Context.RECEIVER_NOT_EXPORTED):context.registerReceiver(receiver,filter);
        if(sticky!=null)update(sticky);
    }
    static synchronized UsbState get(Context context) { if(instance==null)instance=new UsbState(context);return instance; }
    private synchronized void update(Intent intent) {
        known=true;connected=intent.getBooleanExtra("connected",false);adb=intent.getBooleanExtra("adb",false);
        if(connected)lastConnectedElapsed=SystemClock.elapsedRealtime();
    }
    synchronized JSONObject snapshot() {
        int wifi;
        try { wifi=Settings.Global.getInt(context.getContentResolver(),"adb_wifi_enabled",0); }
        catch(Exception error) { wifi=-1; }
        return Json.obj("usb_state_known",known,"usb_connected",connected,"usb_adb_function",adb,
            "wireless_debugging_enabled",wifi,"last_usb_connected_elapsed_ms",lastConnectedElapsed);
    }
    void requireDetached(long runStart) {
        JSONObject s=snapshot();
        if(!s.optBoolean("usb_state_known"))throw new IllegalStateException("无法确认USB状态；请插拔一次数据线后重试");
        if(s.optBoolean("usb_connected")||s.optLong("last_usb_connected_elapsed_ms")>runStart)
            throw new IllegalStateException("离线验证要求全程断开USB；请拔线后在手机上重新开始");
        if(s.optInt("wireless_debugging_enabled",-1)!=0)
            throw new IllegalStateException("离线验证前请在开发者选项关闭无线调试");
    }
}
