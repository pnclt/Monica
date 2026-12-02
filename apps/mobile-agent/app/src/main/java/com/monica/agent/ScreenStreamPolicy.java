package com.monica.agent;
import org.json.*;
import java.nio.ByteBuffer;

/** Strict stream scope, epoch tickets and geometry; contains no Android capture or UI action. */
final class ScreenStreamPolicy {
    static final int MAX_JSON=900*1024;
    static final long IDLE_REFRESH_MS=650,STALLED_MS=5000;
    static boolean refreshDue(long now,long lastImage,long lastRefresh,long started,boolean encoding) { return !encoding&&now-Math.max(lastImage,started)>=IDLE_REFRESH_MS&&now-lastRefresh>=IDLE_REFRESH_MS; }
    static boolean stalled(long now,long lastImage,long started) { return now-Math.max(lastImage,started)>=STALLED_MS; }
    /** Image producers may use MONOTONIC or BOOTTIME. Select once, never re-anchor old frames to "now". */
    static final class FrameClock {
        private int clock;private long lastImage;
        synchronized String source() { return clock==1?"monotonic":clock==2?"elapsed_realtime":"unselected"; }
        synchronized long ageMs(long imageNs,long monotonicNs,long elapsedNs) {
            if(imageNs<=0||imageNs<=lastImage)return -1;long mono=monotonicNs-imageNs,boot=elapsedNs-imageNs;
            if(clock==0) { if(plausible(mono))clock=1;else if(plausible(boot))clock=2;else return -1; }
            long age=clock==1?mono:boot;if(!plausible(age))return -1;lastImage=imageNs;return Math.max(0,age)/1000000L;
        }
        private static boolean plausible(long age) { return age>=-20000000L&&age<=1500000000L; }
    }
    static final class Request {
        final String id,session,target;final long fence;volatile long expires;
        final int maxWidth,fps,quality;
        Request(JSONObject data,long now) throws Exception {
            RelayJson.keys(data,"type","protocol","stream_id","session_id","fence","expires_at_ms","max_width","fps","quality","target_package");
            if(!"screen_start".equals(data.getString("type"))||!"monica.executor.v1".equals(data.getString("protocol")))throw new SecurityException("Invalid stream protocol");
            id=data.getString("stream_id");session=data.getString("session_id");ProductCrypto.uuid(id);ProductCrypto.uuid(session);fence=RelayJson.integer(data,"fence",1,Long.MAX_VALUE);expires=RelayJson.integer(data,"expires_at_ms",1,Long.MAX_VALUE);
            maxWidth=(int)RelayJson.integer(data,"max_width",1,720);fps=(int)RelayJson.integer(data,"fps",1,8);quality=(int)RelayJson.integer(data,"quality",1,65);target=data.getString("target_package");
            if(!target.matches("[A-Za-z_][A-Za-z0-9_]*(\\.[A-Za-z_][A-Za-z0-9_]*)+")||expires<=now||expires-now>120000)throw new SecurityException("Invalid stream target/expiry");
        }
        boolean sameScope(Request next) { return id.equals(next.id)&&session.equals(next.session)&&fence==next.fence&&target.equals(next.target)&&maxWidth==next.maxWidth&&fps==next.fps&&quality==next.quality; }
        boolean renew(Request next,long now) { if(!sameScope(next)||expires<=now||next.expires<expires)return false;expires=next.expires;return true; }
    }
    static int[] size(int sourceWidth,int sourceHeight,int maxWidth) {
        if(sourceWidth<=0||sourceHeight<=0||sourceWidth>20000||sourceHeight>20000||maxWidth<=0||maxWidth>720)throw new IllegalArgumentException("Invalid display geometry");
        double ratio=Math.min(1,maxWidth/(double)sourceWidth);return new int[]{Math.max(1,(int)Math.round(sourceWidth*ratio)),Math.max(1,(int)Math.round(sourceHeight*ratio))};
    }
    static byte[] rgba(ByteBuffer source,int width,int height,int stride,int pixelStride) {
        if(width<1||height<1||width>720||height>20000||pixelStride!=4||stride<width*4)throw new IllegalArgumentException("Invalid capture plane");ByteBuffer b=source.duplicate();int base=b.position();long needed=(long)(height-1)*stride+width*4;if(needed>b.remaining())throw new IllegalArgumentException("Truncated capture plane");byte[] pixels=new byte[width*height*4];for(int y=0;y<height;y++) { b.position(base+y*stride);b.get(pixels,y*width*4,width*4); }return pixels;
    }
}
