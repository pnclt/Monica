package com.monica.agent;

import java.util.*;

/** Physical Android operations survive logical scope cancellation until their real callback settles. */
final class NativeOperationGate {
    private final Set<Long> pending=new HashSet<>();
    private long next;
    synchronized long begin() { if(!pending.isEmpty())throw new IllegalStateException("原生手势尚未结算");long id=++next;pending.add(id);return id; }
    synchronized void settle(long id) { pending.remove(id); }
    synchronized boolean busy() { return !pending.isEmpty(); }
}
