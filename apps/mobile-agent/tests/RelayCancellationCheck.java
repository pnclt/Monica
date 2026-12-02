package com.monica.agent;

import java.util.concurrent.*;
import java.util.concurrent.atomic.*;

/** Deterministic real-thread checks for work posted before stop and stale physical callbacks. */
public final class RelayCancellationCheck {
    private static void check(boolean value,String message) { if(!value)throw new AssertionError(message); }
    public static void main(String[] args) throws Exception {
        ExecutorService queue=Executors.newSingleThreadExecutor();
        try {
            RelayWorkGate gate=new RelayWorkGate();AtomicInteger submissions=new AtomicInteger();CountDownLatch block=new CountDownLatch(1);long ticket=gate.ticket();
            queue.submit(()->{try { block.await(); }catch(InterruptedException e) { Thread.currentThread().interrupt(); }});
            Future<?> lateReserve=queue.submit(()->{if(gate.current(ticket))submissions.incrementAndGet();});
            gate.invalidate();block.countDown();lateReserve.get(2,TimeUnit.SECONDS);check(submissions.get()==0,"First-lease reserve callback continued after stop");

            RelayWorkGate uploads=new RelayWorkGate();AtomicBoolean cancelled=new AtomicBoolean();long uploadTicket=uploads.ticket();RelayWorkGate.Work call=()->cancelled.set(true);
            check(uploads.register(uploadTicket,call),"Upload registration failed");uploads.invalidate();
            if(!cancelled.get())submissions.incrementAndGet();check(cancelled.get()&&submissions.get()==0,"Registered request escaped cancellation before execute");
            check(!uploads.register(uploadTicket,()->{ }),"Queued upload started after stop");
            long fresh=uploads.ticket();check(uploads.register(fresh,()->{ }),"Fresh explicitly started generation is unusable");

            Thread owner=Thread.currentThread();CountDownLatch cleanupStarted=new CountDownLatch(1),releaseCleanup=new CountDownLatch(1),cleanupDone=new CountDownLatch(1);AtomicReference<Thread> cleanupThread=new AtomicReference<>();AtomicInteger oldClosed=new AtomicInteger(),newClosed=new AtomicInteger();
            RelayCleanup.Cancellation tls=new RelayCleanup.Cancellation(()->{cleanupThread.set(Thread.currentThread());cleanupStarted.countDown();try { releaseCleanup.await();oldClosed.incrementAndGet(); }catch(InterruptedException e) { Thread.currentThread().interrupt(); }finally { cleanupDone.countDown(); }});
            RelayWorkGate tlsGate=new RelayWorkGate();long tlsTicket=tlsGate.ticket();check(tlsGate.register(tlsTicket,tls),"TLS work registration failed");tlsGate.invalidate();
            check(tls.cancelled()&&!tlsGate.current(tlsTicket),"Logical TLS cancellation was not immediate");check(cleanupStarted.await(2,TimeUnit.SECONDS)&&cleanupThread.get()!=owner,"TLS cleanup ran on caller/main thread");
            check(oldClosed.get()==0,"Blocking TLS close blocked or escaped asynchronous handoff");long newTicket=tlsGate.ticket();check(tlsGate.current(newTicket),"Cleanup prevented a fresh generation");releaseCleanup.countDown();check(cleanupDone.await(2,TimeUnit.SECONDS)&&oldClosed.get()==1&&newClosed.get()==0,"Retired resource cleanup touched fresh connection");

            NativeOperationGate physical=new NativeOperationGate();long old=physical.begin();
            // Logical stop does not settle a physical Android operation.
            check(physical.busy(),"Physical gesture disappeared on logical stop");boolean blocked=false;try { physical.begin(); }catch(IllegalStateException expected) { blocked=true; }check(blocked,"New owner overlapped old Android gesture");
            physical.settle(old);check(!physical.busy(),"Old callback failed to settle after generation change");long next=physical.begin();physical.settle(old);check(physical.busy(),"Duplicate stale callback cleared a newer operation");physical.settle(next);check(!physical.busy(),"Physical gate did not recover");
            AtomicReference<String> binding=new AtomicReference<>("old-account-binding");AtomicInteger published=new AtomicInteger();CountDownLatch ioBlocked=new CountDownLatch(1);String captured=binding.get();
            queue.submit(()->{try { ioBlocked.await(); }catch(InterruptedException e) { Thread.currentThread().interrupt(); }});
            Future<?> oldNotification=queue.submit(()->{if(RelayBindingPolicy.publish(captured,binding.get()))published.incrementAndGet();});
            binding.set(null);binding.set("new-account-binding");ioBlocked.countDown();oldNotification.get(2,TimeUnit.SECONDS);check(published.get()==0,"Old notification crossed a cleared/replaced binding");
            check(!RelayBindingPolicy.publish(null,binding.get()),"Unpaired event was uploaded later");
            check(!RelayBindingPolicy.activate("old-claim","new-claim",false),"Late pairing claim revived old identity");
            check(!RelayBindingPolicy.activate("new-claim","new-claim",true),"Pairing replaced an active binding");
            check(RelayBindingPolicy.activate("new-claim","new-claim",false),"Fresh explicit pairing was rejected");
            check(!ConnectionIntentPolicy.restore(false,"current","current",true),"Explicit stop was auto-restored");check(!ConnectionIntentPolicy.restore(true,"old","new",true),"Previous binding's connection intent inherited");check(!ConnectionIntentPolicy.restore(true,"current","current",false),"Missing configuration auto-restored");check(!ConnectionIntentPolicy.restore(true,null,"current",true),"Legacy absent intent treated as consent");check(ConnectionIntentPolicy.restore(true,"current","current",true),"Explicit enabled binding failed to restore");
            System.out.println("Relay cancellation/handover/binding/TLS-cleanup/connection-intent checks passed: 24 invariants with deterministic executor/latch scheduling");
        }finally { queue.shutdownNow(); }
    }
}
