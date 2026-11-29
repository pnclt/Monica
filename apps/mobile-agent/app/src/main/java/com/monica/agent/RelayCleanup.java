package com.monica.agent;

import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicBoolean;

/** TLS socket close/cancel may block. Keep it off Android's main and service work queues. */
final class RelayCleanup {
    private static final ExecutorService workers=Executors.newCachedThreadPool(work->{
        Thread thread=new Thread(work,"relay-tls-cleanup");thread.setDaemon(true);return thread;
    });
    static void execute(Runnable work) { workers.execute(work); }
    static final class Cancellation implements RelayWorkGate.Work {
        private final AtomicBoolean cancelled=new AtomicBoolean();
        private final Runnable cleanup;
        Cancellation(Runnable cleanup) { this.cleanup=cleanup; }
        boolean cancelled() { return cancelled.get(); }
        @Override public void cancel() { if(cancelled.compareAndSet(false,true))execute(cleanup); }
    }
}
