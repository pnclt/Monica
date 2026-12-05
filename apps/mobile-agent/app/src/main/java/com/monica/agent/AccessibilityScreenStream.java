package com.monica.agent;

import android.accessibilityservice.AccessibilityService;
import android.graphics.Bitmap;
import android.os.SystemClock;
import android.view.Display;
import org.json.JSONObject;
import java.io.ByteArrayOutputStream;
import java.util.concurrent.RejectedExecutionException;

/** Default SDK30+ screen stream. No Projection token, extra service, files, or business loop. */
final class AccessibilityScreenStream {
    private final RelayConnectionService bridge;
    private final StreamWindowPolicy.Transition transition=new StreamWindowPolicy.Transition();
    private final ScreenshotPolicy.RetiredStreams retired=new ScreenshotPolicy.RetiredStreams();
    private volatile ScreenStreamPolicy.Request request;
    private volatile long epoch;
    private volatile boolean safe;
    private boolean inFlight;private long generation,seq,lastGood,lastRequested;private String binding;
    private final Runnable tick=this::sample;
    AccessibilityScreenStream(RelayConnectionService bridge) { this.bridge=bridge; }
    boolean active() { return request!=null; }
    static boolean available(RelayConnectionService bridge) { AgentAccessibilityService s=AgentAccessibilityService.instance;return s!=null&&s.controller!=null&&ServiceAccess.enabled(bridge); }
    void start(JSONObject data) {
        String id=data.optString("stream_id","");
        try {
            ScreenStreamPolicy.Request next=new ScreenStreamPolicy.Request(data,bridge.serverNow());String denied=bridge.dispatcher.streamGuard(next);
            if(retired.blocked(next.id,bridge.serverNow())) { report(id,"failed","stream_stopped");return; }
            if(denied!=null&&!("foreground_pending".equals(denied)&&request!=null&&request.sameScope(next))) { report(id,"failed",denied);return; }
            if(request!=null) { if(!request.renew(next,bridge.serverNow())) { report(id,"failed","stream_conflict");return; }report(id,"ready","ok");return; }
            request=next;generation=bridge.generation;binding=bridge.bindingTicket();epoch++;seq=0;safe=true;lastGood=SystemClock.elapsedRealtime();lastRequested=-10000;transition.clear();
            report(id,"ready","ok");RelayConnectionService.permissionsChanged();bridge.main.removeCallbacks(tick);bridge.main.post(tick);
        }catch(Exception e) { report(id,"failed","invalid_request"); }
    }
    void remoteStop(JSONObject data) { String id=data.optString("stream_id","");try { ProductCrypto.uuid(id); }catch(Exception e) { return; }if(request!=null&&id.equals(request.id))stop("requested");else report(id,"stopped","not_running"); }
    void stop(String code) { ScreenStreamPolicy.Request old=request;request=null;safe=false;epoch++;transition.clear();bridge.main.removeCallbacks(tick);if(old!=null) { retired.retire(old.id,old.expires,bridge.serverNow());report(old.id,"stopped",code);RelayConnectionService.permissionsChanged(); } }
    void invalidateFrames() { epoch++;safe=false; }
    void foregroundChanged() { if(request!=null)checkScope(); }
    private boolean checkScope() {
        ScreenStreamPolicy.Request current=request;if(current==null)return false;
        String error=generation!=bridge.generation||RelayConnectionService.instance!=bridge||!bridge.store.bindingValid(binding)?"device_offline":bridge.dispatcher.streamGuard(current);
        if(error==null) { safe=true;transition.clear();return true; }
        if(safe)epoch++;safe=false;
        if("foreground_pending".equals(error)&&transition.pending(SystemClock.elapsedRealtime()))return false;
        stop("foreground_pending".equals(error)?"wrong_foreground":error);return false;
    }
    private boolean live(long ticket,ScreenStreamPolicy.Request expected) { return request==expected&&epoch==ticket&&safe&&generation==bridge.generation&&bridge.store.bindingValid(binding); }
    private void sample() {
        if(request==null)return;bridge.main.postDelayed(tick,100);
        if(!checkScope())return;
        // Commands take precedence. In-flight callbacks are retired by the command epoch.
        if(bridge.dispatcher.commandBusy()) { lastGood=SystemClock.elapsedRealtime();return; }
        if(SystemClock.elapsedRealtime()-lastGood>5000) { stop("capture_stalled");return; }
        if(inFlight||SystemClock.uptimeMillis()-lastRequested<Math.max(ScreenshotPolicy.INTERVAL_MS,1000/request.fps))return;
        final long osTicket=PhoneController.SCREENSHOTS.acquire(SystemClock.uptimeMillis());if(osTicket==0)return;
        final ScreenStreamPolicy.Request current=request;final long ticket=epoch,requested=SystemClock.uptimeMillis();
        AgentAccessibilityService service=AgentAccessibilityService.instance;inFlight=true;lastRequested=requested;
        try { service.takeScreenshot(Display.DEFAULT_DISPLAY,service.getMainExecutor(),new AccessibilityService.TakeScreenshotCallback() {
            @Override public void onSuccess(AccessibilityService.ScreenshotResult result) {
                PhoneController.SCREENSHOTS.settle(osTicket);
                Bitmap hardware=null,copy=null;boolean queued=false;
                try {
                    long age=ScreenshotPolicy.sourceAge(requested,result.getTimestamp(),SystemClock.uptimeMillis());
                    if(!live(ticket,current)||!checkScope()||!live(ticket,current)||bridge.dispatcher.commandBusy()||age<0)return;
                    hardware=Bitmap.wrapHardwareBuffer(result.getHardwareBuffer(),result.getColorSpace());if(hardware==null)throw new IllegalStateException("Empty screenshot");
                    copy=hardware.copy(Bitmap.Config.ARGB_8888,false);if(copy==null)throw new IllegalStateException("Empty bitmap");
                    final Bitmap bitmap=copy;copy=null;final long capturedAt=bridge.serverNow()-age;lastGood=SystemClock.elapsedRealtime();
                    try { service.io.execute(()->encode(bitmap,current,ticket,capturedAt));queued=true; }
                    catch(RejectedExecutionException e) { bitmap.recycle();inFlight=false;stop("capture_failed"); }
                }catch(Exception e) { stop("capture_failed"); }
                finally { if(hardware!=null)hardware.recycle();if(copy!=null)copy.recycle();result.getHardwareBuffer().close();if(!queued)inFlight=false; }
            }
            @Override public void onFailure(int error) { PhoneController.SCREENSHOTS.settle(osTicket);inFlight=false;if(!live(ticket,current))return;if(error==AccessibilityService.ERROR_TAKE_SCREENSHOT_INTERVAL_TIME_SHORT)return;stop("capture_failed"); }
        }); }catch(Exception e) { PhoneController.SCREENSHOTS.settle(osTicket);inFlight=false;stop("capture_failed"); }
    }
    private void encode(Bitmap full,ScreenStreamPolicy.Request current,long ticket,long capturedAt) {
        Bitmap scaled=null;
        try {
            if(!live(ticket,current))return;int sw=full.getWidth(),sh=full.getHeight();int[] size=ScreenStreamPolicy.size(sw,sh,current.maxWidth);scaled=Bitmap.createScaledBitmap(full,size[0],size[1],true);
            ByteArrayOutputStream bytes=new ByteArrayOutputStream();if(!scaled.compress(Bitmap.CompressFormat.JPEG,current.quality,bytes))throw new IllegalStateException("JPEG encode");
            if(bytes.size()>ScreenStreamPolicy.MAX_JSON*3/4-2048)return;
            JSONObject frame=Json.obj("type","screen_frame","protocol",RelayConfig.PROTOCOL,"stream_id",current.id,"seq",++seq,"captured_at_ms",capturedAt,"width",size[0],"height",size[1],"source_width",sw,"source_height",sh,"package",current.target,"format","jpeg","data_b64",java.util.Base64.getEncoder().encodeToString(bytes.toByteArray()));
            if(ProductCrypto.bytes(frame.toString()).length>ScreenStreamPolicy.MAX_JSON)return;
            bridge.main.post(()->{if(live(ticket,current)&&checkScope()&&live(ticket,current)&&!bridge.dispatcher.commandBusy())bridge.sendScreenFrame(frame,()->live(ticket,current));});
        }catch(Exception e) { bridge.main.post(()->{if(live(ticket,current))stop("encoding_failed");}); }
        finally { if(scaled!=null&&scaled!=full)scaled.recycle();full.recycle();bridge.main.post(()->inFlight=false); }
    }
    private void report(String id,String state,String code) { if(id.matches("[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}"))bridge.send(Json.obj("type","screen_status","protocol",RelayConfig.PROTOCOL,"stream_id",id,"status",state,"code",code)); }
}
