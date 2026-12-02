package com.monica.agent;
import android.content.*;

/** Persist only owner connection intent, never a Projection token or an Agent goal. */
final class RelayConnectionIntent {
    private static final String PREFS="relay-connection-intent-v2";
    static void enableAndStart(Context context) throws Exception {
        RelayConfig config=RelayConfig.load(context);String binding=RelayStore.get(context).binding();
        if(config==null||binding==null||!config.deviceId.equals(RelayStore.get(context).meta("paired_device","")))throw new IllegalStateException("请先初始化连接");
        if(!context.getSharedPreferences(PREFS,0).edit().putBoolean("connection_enabled",true).putString("binding",binding).commit())throw new IllegalStateException("无法保存连接选择");
        context.startForegroundService(new Intent(context,RelayConnectionService.class));
    }
    static void disable(Context context) { if(!context.getSharedPreferences(PREFS,0).edit().putBoolean("connection_enabled",false).remove("binding").commit())context.deleteSharedPreferences(PREFS); }
    static boolean enabled(Context context) {
        android.content.SharedPreferences p=context.getSharedPreferences(PREFS,0);
        return ConnectionIntentPolicy.restore(p.getBoolean("connection_enabled",false),p.getString("binding",null),RelayStore.get(context).binding(),true);
    }
    static void restoreIfEnabled(Context context) {
        if(!enabled(context))return;
        try { RelayConfig config=RelayConfig.load(context);if(config==null||!config.deviceId.equals(RelayStore.get(context).meta("paired_device","")))return;RelayConnectionService service=RelayConnectionService.instance;if(service==null||!service.connectionActive())context.startForegroundService(new Intent(context,RelayConnectionService.class)); }
        catch(Exception ignored) { /* Background FGS or locked Keystore may defer restore until visible Main. No downgrade/reset. */ }
    }
}
