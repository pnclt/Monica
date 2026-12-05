package com.monica.agent;
import android.app.*;
import android.content.*;
import android.content.pm.ServiceInfo;
import android.graphics.*;
import android.hardware.display.*;
import android.media.*;
import android.media.projection.*;
import android.os.*;
import android.util.DisplayMetrics;
import android.view.*;
import org.json.*;
import java.io.*;
import java.nio.*;

/** Actual MediaProjection/ImageReader stream. Consent, scope and resources are local; no screenshot polling. */
public final class ScreenStreamService extends Service {
    static volatile ScreenStreamService instance;
    static volatile String status="未开启";
    private final Handler main=new Handler(Looper.getMainLooper());private HandlerThread captureThread;private Handler capture;
    private MediaProjection projection;private VirtualDisplay display;private volatile ImageReader reader;
    private volatile boolean authorized;private volatile long epoch;private volatile ScreenStreamPolicy.Request request;
    private volatile boolean windowReady;private final StreamWindowPolicy.Transition transition=new StreamWindowPolicy.Transition();
    private RelayConnectionService bridge;private String binding;private long connectionGeneration;
    private volatile int sourceWidth,sourceHeight,width,height;private int density;private volatile boolean encoding;private long lastFrame,seq;
    private final ScreenStreamPolicy.FrameClock frameClock=new ScreenStreamPolicy.FrameClock();private volatile long lastRealImageElapsed;private long streamStarted,lastRefreshElapsed;private volatile long lastClockLog;private boolean clockLogged;
    private final Runnable watch=new Runnable() { public void run() { if(!authorized)return;if(!checkScope()) { if(authorized)main.postDelayed(this,100);return; }if(request!=null) { long now=SystemClock.elapsedRealtime();if(ScreenStreamPolicy.stalled(now,lastRealImageElapsed,streamStarted)) { stop("capture_stalled");return; }if(ScreenStreamPolicy.refreshDue(now,lastRealImageElapsed,lastRefreshElapsed,streamStarted,encoding))freshSurface(); }main.postDelayed(this,100); } };
    boolean streaming() { return request!=null; }
    static void commandStarting() { RelayConnectionService b=RelayConnectionService.instance;if(b!=null)b.screen.invalidateFrames();ScreenStreamService s=instance;if(s!=null)s.epoch++; }
    static boolean ready() { ScreenStreamService s=instance;return s!=null&&s.authorized; }
    static void foregroundChanged() { RelayConnectionService b=RelayConnectionService.instance;if(b!=null)b.main.post(b.screen::foregroundChanged);ScreenStreamService s=instance;if(s!=null&&s.authorized)s.main.post(()->{if(s.authorized)s.checkScope();}); }
    static void stopAll(String code) { RelayConnectionService b=RelayConnectionService.instance;if(b!=null) { if(Looper.myLooper()==Looper.getMainLooper())b.screen.stop(code);else b.main.post(()->b.screen.stop(code)); }ScreenStreamService s=instance;if(s!=null) { if(Looper.myLooper()==Looper.getMainLooper())s.stop(code);else s.main.post(()->s.stop(code)); } }
    static void remoteStart(RelayConnectionService bridge,JSONObject value) {
        String id=value.optString("stream_id","");
        try {
            ScreenStreamPolicy.Request next=new ScreenStreamPolicy.Request(value,bridge.serverNow());String denied=bridge.dispatcher.streamGuard(next);
            if(denied!=null&&!("foreground_pending".equals(denied)&&instance!=null&&instance.request!=null&&instance.request.sameScope(next))) { report(bridge,id,"failed",denied);return; }
            ScreenStreamService s=instance;if(s==null||!s.authorized) { report(bridge,id,"permission_required","screen_permission_required");return; }
            if(s.bridge!=bridge||s.connectionGeneration!=bridge.generation||!bridge.store.bindingValid(s.binding)) { s.stop("device_offline");report(bridge,id,"failed","device_offline");return; }
            if(s.request!=null) {
                if(!s.request.renew(next,bridge.serverNow())) { report(bridge,id,"failed","stream_conflict");return; }
                report(bridge,id,"ready","ok");return;
            }
            s.request=next;s.windowReady=true;s.transition.clear();s.epoch++;s.seq=0;s.lastFrame=0;s.streamStarted=SystemClock.elapsedRealtime();status="正在投屏";s.resize(s.sourceWidth,s.sourceHeight);if(!s.authorized)return;s.freshSurface();if(s.authorized)report(bridge,id,"ready","ok");
        }catch(Exception e) { report(bridge,id,"failed","invalid_request"); }
    }
    static void remoteStop(RelayConnectionService bridge,JSONObject data) {
        String id=data.optString("stream_id","");try { ProductCrypto.uuid(id); }catch(Exception e) { return; }
        ScreenStreamService s=instance;if(s!=null&&s.request!=null&&id.equals(s.request.id))s.stop("requested");else report(bridge,id,"stopped","not_running");
    }
    private static void report(RelayConnectionService bridge,String id,String state,String code) { if(id!=null&&id.matches("[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}"))bridge.send(Json.obj("type","screen_status","protocol",RelayConfig.PROTOCOL,"stream_id",id,"status",state,"code",code)); }
    @Override public void onCreate() { super.onCreate();instance=this;captureThread=new HandlerThread("monica-media-projection",android.os.Process.THREAD_PRIORITY_BACKGROUND);captureThread.start();capture=new Handler(captureThread.getLooper()); }
    @Override public int onStartCommand(Intent intent,int flags,int startId) {
        if(intent==null||"stop".equals(intent.getAction())) { stop("user_stopped");return START_NOT_STICKY; }
        if(authorized)return START_NOT_STICKY;
        try {
            bridge=RelayConnectionService.instance;if(bridge==null||bridge.generation<=0||MainActivity.paused(this)||bridge.serverPaused)throw new SecurityException("Connect and resume first");
            bridge.screen.stop("mode_changed");binding=intent.getStringExtra("binding");connectionGeneration=intent.getLongExtra("generation",0);if(!bridge.store.bindingValid(binding)||bridge.generation!=connectionGeneration)throw new SecurityException("Consent scope changed");
            NotificationManager nm=getSystemService(NotificationManager.class);nm.createNotificationChannel(new NotificationChannel("screen_stream","实时投屏",NotificationManager.IMPORTANCE_LOW));
            PendingIntent stop=PendingIntent.getService(this,92,new Intent(this,ScreenStreamService.class).setAction("stop"),PendingIntent.FLAG_UPDATE_CURRENT|PendingIntent.FLAG_IMMUTABLE);
            PendingIntent open=PendingIntent.getActivity(this,93,new Intent(this,MainActivity.class),PendingIntent.FLAG_UPDATE_CURRENT|PendingIntent.FLAG_IMMUTABLE);
            Notification n=new Notification.Builder(this,"screen_stream").setSmallIcon(android.R.drawable.presence_video_online).setContentTitle("Monica 实时投屏").setContentText("仅在授权App与有效会话中传输，点击停止可随时结束").setContentIntent(open).setOngoing(true).addAction(new Notification.Action.Builder(null,"停止投屏",stop).build()).build();startForeground(622,n,ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROJECTION);
            Intent permission=intent.getParcelableExtra("projection_data");if(permission==null||intent.getIntExtra("projection_result",0)!=Activity.RESULT_OK)throw new SecurityException("Missing consent");
            projection=getSystemService(MediaProjectionManager.class).getMediaProjection(Activity.RESULT_OK,permission);if(projection==null)throw new SecurityException("Consent rejected");
            projection.registerCallback(new MediaProjection.Callback() {
                @Override public void onStop() { ScreenStreamService.this.stop("permission_revoked"); }
                @Override public void onCapturedContentResize(int w,int h) { if(authorized)resize(w,h); }
                @Override public void onCapturedContentVisibilityChanged(boolean visible) { if(authorized&&!visible)stop("content_not_visible"); }
            },main);
            DisplayMetrics metrics=new DisplayMetrics();getSystemService(WindowManager.class).getDefaultDisplay().getRealMetrics(metrics);sourceWidth=metrics.widthPixels;sourceHeight=metrics.heightPixels;density=metrics.densityDpi;int[] size=ScreenStreamPolicy.size(sourceWidth,sourceHeight,720);width=size[0];height=size[1];
            reader=createReader(width,height);display=projection.createVirtualDisplay("MonicaScreenStream",width,height,density,DisplayManager.VIRTUAL_DISPLAY_FLAG_AUTO_MIRROR,reader.getSurface(),null,capture);if(display==null)throw new IOException("Display unavailable");
            authorized=true;epoch++;status="已授权，等待网页连接";RelayConnectionService.permissionsChanged();main.post(watch);
        }catch(Exception error) { status="未能开启投屏，请重新授权";stop("permission_required"); }
        return START_NOT_STICKY;
    }
    private ImageReader createReader(int w,int h) { ImageReader r=ImageReader.newInstance(w,h,PixelFormat.RGBA_8888,2);r.setOnImageAvailableListener(this::image,capture);return r; }
    private void resize(int sw,int sh) {
        if(!authorized||sw<1||sh<1)return;int max=request==null?720:request.maxWidth;int[] size=ScreenStreamPolicy.size(sw,sh,max);
        DisplayMetrics nativeSize=new DisplayMetrics();getSystemService(WindowManager.class).getDefaultDisplay().getRealMetrics(nativeSize);if(sw!=nativeSize.widthPixels||sh!=nativeSize.heightPixels) { stop("full_display_required");return; }
        if(sourceWidth==sw&&sourceHeight==sh&&width==size[0]&&height==size[1])return;
        epoch++;lastRefreshElapsed=SystemClock.elapsedRealtime();sourceWidth=sw;sourceHeight=sh;width=size[0];height=size[1];ImageReader old=reader;ImageReader replacement=createReader(width,height);reader=replacement;
        try { display.setSurface(null);display.resize(width,height,density);display.setSurface(replacement.getSurface()); }catch(Exception e) { stop("display_resize_failed"); }finally { if(old!=null)capture.post(old::close); }
    }
    private void freshSurface() {
        if(!authorized||display==null)return;epoch++;lastRefreshElapsed=SystemClock.elapsedRealtime();ImageReader old=reader;ImageReader replacement=createReader(width,height);reader=replacement;
        try { display.setSurface(null);display.setSurface(replacement.getSurface()); }catch(Exception e) { stop("capture_failed"); }finally { if(old!=null)capture.post(old::close); }
    }
    private String guard() {
        if(!authorized)return "permission_required";
        if(bridge==null||RelayConnectionService.instance!=bridge||bridge.generation<=0||bridge.generation!=connectionGeneration||!bridge.store.bindingValid(binding))return "device_offline";
        if(MainActivity.paused(this)||bridge.serverPaused)return "control_paused";
        if(!ServiceAccess.enabled(this)||AgentAccessibilityService.instance==null)return "permission_required";
        if(getSystemService(KeyguardManager.class).isKeyguardLocked()||!getSystemService(PowerManager.class).isInteractive())return "screen_locked";
        ScreenStreamPolicy.Request current=request;return current==null?null:bridge.dispatcher.streamGuard(current);
    }
    /** Main-thread scope transitions drop frames immediately but allow <=500ms root/focus gaps. */
    private boolean checkScope() {
        String error=guard();
        if(error==null) {
            boolean recover=request!=null&&!windowReady;windowReady=true;transition.clear();
            // Discard every old reader buffer after an unknown interval; only a new safe compositor sample may resume.
            if(recover)freshSurface();return authorized;
        }
        if(windowReady)epoch++;windowReady=false;
        if("foreground_pending".equals(error)&&transition.pending(SystemClock.elapsedRealtime()))return false;
        stop("foreground_pending".equals(error)?"wrong_foreground":error);return false;
    }
    private void image(ImageReader source) {
        Image image=null;
        try {
            image=source.acquireLatestImage();ScreenStreamPolicy.Request current=request;long ticket=epoch,now=SystemClock.elapsedRealtime();
            if(image==null||!authorized||current==null||source!=reader||!windowReady)return;
            long sourceNs=image.getTimestamp(),monoNs=System.nanoTime(),bootNs=SystemClock.elapsedRealtimeNanos(),age=frameClock.ageMs(sourceNs,monoNs,bootNs);
            if(age<0) { if(now-lastClockLog>=5000) { lastClockLog=now;android.util.Log.i("MonicaScreen","frame_clock_rejected clock_source="+frameClock.source()+" monotonic_age_ms="+((monoNs-sourceNs)/1000000L)+" elapsed_age_ms="+((bootNs-sourceNs)/1000000L)); }return; }
            lastRealImageElapsed=now;if(!clockLogged) { clockLogged=true;android.util.Log.i("MonicaScreen","frame_clock clock_source="+frameClock.source()+" image_age_ms="+age); }
            if(encoding||now-lastFrame<1000/current.fps)return;
            encoding=true;lastFrame=now;final Image held=image;image=null;long capturedAt=bridge.serverNow()-age;
            main.post(()->{
                if(!ticket(ticket,current)||!checkScope()||!ticket(ticket,current)) { held.close();encoding=false;return; }
                capture.post(()->encode(held,current,ticket,capturedAt));
            });
        }catch(Exception e) { if(authorized)main.post(()->stop("capture_failed")); }
        finally { if(image!=null)image.close(); }
    }
    private void encode(Image image,ScreenStreamPolicy.Request current,long ticket,long capturedAt) {
        Bitmap bitmap=null;
        try {
            if(!ticket(ticket,current))return;int w=image.getWidth(),h=image.getHeight();Image.Plane plane=image.getPlanes()[0];byte[] rgba=ScreenStreamPolicy.rgba(plane.getBuffer(),w,h,plane.getRowStride(),plane.getPixelStride());
            bitmap=Bitmap.createBitmap(w,h,Bitmap.Config.ARGB_8888);bitmap.copyPixelsFromBuffer(ByteBuffer.wrap(rgba));ByteArrayOutputStream jpeg=new ByteArrayOutputStream();if(!bitmap.compress(Bitmap.CompressFormat.JPEG,current.quality,jpeg))throw new IOException("JPEG encoding failed");byte[] encoded=jpeg.toByteArray();
            if(encoded.length>ScreenStreamPolicy.MAX_JSON*3/4-2048)return;
            JSONObject frame=Json.obj("type","screen_frame","protocol",RelayConfig.PROTOCOL,"stream_id",current.id,"seq",++seq,"captured_at_ms",capturedAt,"width",w,"height",h,"source_width",sourceWidth,"source_height",sourceHeight,"package",current.target,"format","jpeg","data_b64",java.util.Base64.getEncoder().encodeToString(encoded));
            if(ProductCrypto.bytes(frame.toString()).length>ScreenStreamPolicy.MAX_JSON)return;
            main.post(()->{if(ticket(ticket,current)&&checkScope()&&ticket(ticket,current))bridge.sendScreenFrame(frame,()->ticket(ticket,current)&&windowReady);});
        }catch(Exception e) { if(authorized)main.post(()->stop("encoding_failed")); }
        finally { if(bitmap!=null)bitmap.recycle();image.close();encoding=false; }
    }
    private boolean ticket(long value,ScreenStreamPolicy.Request expected) { return authorized&&epoch==value&&request==expected; }
    private void stop(String code) {
        if(!authorized&&projection==null) { stopForeground(STOP_FOREGROUND_REMOVE);stopSelf();return; }
        authorized=false;windowReady=false;epoch++;ScreenStreamPolicy.Request old=request;request=null;main.removeCallbacks(watch);MediaProjection retired=projection;projection=null;VirtualDisplay oldDisplay=display;display=null;ImageReader oldReader=reader;reader=null;
        if(old!=null&&bridge!=null)report(bridge,old.id,"capture_stalled".equals(code)?"failed":"stopped",code);status="full_display_required".equals(code)?"请选择整个屏幕，需重新授权":"已停止投屏，需重新授权";RelayConnectionService.permissionsChanged();
        if(retired!=null)try { retired.stop(); }catch(Exception ignored) { }
        if(capture!=null)capture.post(()->{if(oldDisplay!=null)oldDisplay.release();if(oldReader!=null)oldReader.close();});stopForeground(STOP_FOREGROUND_REMOVE);stopSelf();
    }
    @Override public IBinder onBind(Intent intent) { return null; }
    @Override public void onDestroy() { stop("service_stopped");if(instance==this)instance=null;if(captureThread!=null)captureThread.quitSafely();super.onDestroy(); }
}
