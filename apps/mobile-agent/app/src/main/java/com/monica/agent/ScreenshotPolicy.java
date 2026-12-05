package com.monica.agent;

/** One OS screenshot at a time, shared by command captures and the default screen stream. */
final class ScreenshotPolicy {
    static final long INTERVAL_MS=600;
    private long pending,lastStarted=-INTERVAL_MS,serial;
    synchronized long acquire(long now) { if(pending!=0||now-lastStarted<INTERVAL_MS)return 0;lastStarted=now;return pending=++serial; }
    synchronized void settle(long ticket) { if(ticket==pending)pending=0; }
    synchronized long delay(long now) { return pending!=0?75:Math.max(0,INTERVAL_MS-(now-lastStarted)); }
    static long sourceAge(long requestedUptime,long capturedUptime,long nowUptime) {
        long age=nowUptime-capturedUptime;
        return capturedUptime<requestedUptime||age<0||age>1500?-1:age;
    }
    static final class RetiredStreams {
        private final java.util.Map<String,Long> until=new java.util.HashMap<>();
        private void prune(long now) { until.entrySet().removeIf(e->e.getValue()<=now); }
        boolean blocked(String id,long now) { prune(now);return until.containsKey(id)||until.size()>=128; }
        void retire(String id,long expires,long now) { prune(now);until.put(id,expires); }
    }
}
