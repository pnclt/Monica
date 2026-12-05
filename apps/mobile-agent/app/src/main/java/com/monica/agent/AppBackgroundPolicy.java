package com.monica.agent;

/** HOME is verified only against the actual default Launcher identity, without reading its screen. */
final class AppBackgroundPolicy {
    static boolean verified(String target,String launcher,String actual) {
        return launcher!=null&&!launcher.isEmpty()&&!"android".equals(launcher)&&!launcher.equals(target)&&launcher.equals(actual);
    }
}
