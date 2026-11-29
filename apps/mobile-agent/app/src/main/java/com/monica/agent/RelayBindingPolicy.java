package com.monica.agent;

/** Shared production predicate for asynchronous work captured under a transport identity. */
final class RelayBindingPolicy {
    static boolean publish(String captured,String currentActive) { return captured!=null&&captured.equals(currentActive); }
    static boolean activate(String captured,String currentPairing,boolean alreadyBound) { return captured!=null&&!alreadyBound&&captured.equals(currentPairing); }
}
