package com.monica.agent;

import java.util.*;

/** Cancellation epoch plus registered cancellable I/O. Registration closes the pre-execute stop race. */
final class RelayWorkGate {
    interface Work { void cancel(); }
    private long epoch=1;
    private final Set<Work> active=new HashSet<>();
    synchronized long ticket() { return epoch; }
    synchronized boolean current(long ticket) { return ticket==epoch; }
    synchronized boolean register(long ticket,Work work) { if(ticket!=epoch)return false;active.add(work);return true; }
    synchronized void done(Work work) { active.remove(work); }
    void invalidate() { List<Work> cancel;synchronized(this) { epoch++;cancel=new ArrayList<>(active);active.clear(); }for(Work work:cancel)work.cancel(); }
}
