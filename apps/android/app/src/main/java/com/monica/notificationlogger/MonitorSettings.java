package com.monica.notificationlogger;

import android.content.Context;
import android.content.SharedPreferences;
import java.util.Collections;
import java.util.HashSet;
import java.util.Set;

final class MonitorSettings {
    private final SharedPreferences prefs;

    MonitorSettings(Context context) {
        prefs = context.getSharedPreferences("monitor", Context.MODE_PRIVATE);
    }

    boolean isEnabled() { return prefs.getBoolean("enabled", true); }
    boolean isServiceEnabled() { return prefs.getBoolean("service_enabled", true); }
    boolean includesContent() { return prefs.getBoolean("include_content", false); }
    Set<String> packages() {
        return new HashSet<>(prefs.getStringSet("packages", Collections.emptySet()));
    }
    boolean accepts(String packageName) { return isServiceEnabled() && isEnabled() && packages().contains(packageName); }
    void setEnabled(boolean enabled) { prefs.edit().putBoolean("enabled", enabled).apply(); }
    void setIncludesContent(boolean include) { prefs.edit().putBoolean("include_content", include).apply(); }
    void setPackages(Set<String> packages) { prefs.edit().putStringSet("packages", new HashSet<>(packages)).apply(); }

    void setServiceEnabled(boolean enabled) {
        if (!prefs.edit().putBoolean("service_enabled", enabled).commit())
            throw new IllegalStateException("无法保存监听服务状态");
    }

    void saveControlValue(String key, boolean value) {
        if (!prefs.edit().putBoolean(key, value).commit()) throw new IllegalStateException("无法保存设置");
    }

    void savePackages(Set<String> packages) {
        if (!prefs.edit().putStringSet("packages", new HashSet<>(packages)).commit())
            throw new IllegalStateException("无法保存监控名单");
    }
}
