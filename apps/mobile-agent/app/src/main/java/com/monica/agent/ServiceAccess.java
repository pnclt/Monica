package com.monica.agent;

import android.content.*;
import android.provider.Settings;

final class ServiceAccess {
    static boolean enabled(Context context) {
        if(Settings.Secure.getInt(context.getContentResolver(),Settings.Secure.ACCESSIBILITY_ENABLED,0)!=1)return false;
        String value=Settings.Secure.getString(context.getContentResolver(),Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES);
        if(value==null)return false;
        ComponentName expected=new ComponentName(context,AgentAccessibilityService.class);
        for(String item:value.split(":"))if(expected.equals(ComponentName.unflattenFromString(item)))return true;
        return false;
    }
}
