package com.monica.agent;

/** An enrollment is not permission to auto-connect. Intent is explicit and bound to one transport identity. */
final class ConnectionIntentPolicy {
    static boolean restore(boolean enabled,String intentBinding,String currentBinding,boolean configured) { return enabled&&configured&&intentBinding!=null&&intentBinding.equals(currentBinding); }
}
