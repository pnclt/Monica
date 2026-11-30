package com.monica.agent;

import android.app.*;
import android.content.*;
import android.content.pm.ServiceInfo;
import android.os.*;
import org.json.*;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.util.*;
import java.util.concurrent.*;
import okhttp3.*;
import okio.ByteString;

/** User-started outbound TLS transport. It never plans a task or opens an inbound endpoint. */
public final class RelayConnectionService extends Service {
    static volatile RelayConnectionService instance;
    static volatile String status="未连接";
    final Handler main=new Handler(Looper.getMainLooper());
    final ExecutorService io=Executors.newSingleThreadExecutor(),uploads=Executors.newSingleThreadExecutor();
    RelayConfig config;RelayStore store;RelayDispatcher dispatcher;
    private final RelayWorkGate uploadGate=new RelayWorkGate();
    JSONArray tokenPackages=new JSONArray(),tokenCapabilities=new JSONArray();
    private OkHttpClient client;private WebSocket socket;private String token;
    private String binding;
    volatile long generation,serverOffset,tokenExpiry;private volatile long maxSentSeq,serverAtHello,elapsedAtHello;private int connectionAttempt;private volatile int epoch;
    private volatile boolean active;private boolean connecting;private final Runnable tick=this::heartbeat;
    static void eventsAvailable(Context context) { RelayConnectionService s=instance;if(s!=null)try { s.io.execute(()->{if(instance==s)s.sendEvents();}); }catch(RejectedExecutionException ignored) { } }
    static void localStopped(String reason) { RelayConnectionService s=instance;if(s!=null&&s.dispatcher!=null)s.main.post(()->{if(instance!=s)return;s.dispatcher.localStop(reason);if(s.active)s.lost("本地已停止控制，重新连接仅恢复采集");}); }
    static void stopNow(Context context) { RelayConnectionService s=instance;if(s!=null)s.shutdown();context.stopService(new Intent(context,RelayConnectionService.class)); }
    @Override public void onCreate() { super.onCreate();instance=this;store=RelayStore.get(this);dispatcher=new RelayDispatcher(this); }
    @Override public int onStartCommand(Intent intent,int flags,int startId) {
        if(intent!=null&&"stop".equals(intent.getAction())) { shutdown();stopSelf();return START_NOT_STICKY; }
        if(active)return START_NOT_STICKY;active=true;epoch++;foreground("正在连接");io.execute(()->{try { store.recover(); }catch(Exception e) { update("命令账本恢复失败"); }});connect();main.postDelayed(tick,25000);return START_NOT_STICKY;
    }
    @Override public IBinder onBind(Intent intent) { return null; }
    private void foreground(String text) {
        NotificationManager manager=getSystemService(NotificationManager.class);manager.createNotificationChannel(new NotificationChannel("relay_connection","执行器云端连接",NotificationManager.IMPORTANCE_LOW));
        Intent open=new Intent(this,RelaySettingsActivity.class);PendingIntent view=PendingIntent.getActivity(this,21,open,PendingIntent.FLAG_UPDATE_CURRENT|PendingIntent.FLAG_IMMUTABLE);
        PendingIntent stop=PendingIntent.getService(this,22,new Intent(this,RelayConnectionService.class).setAction("stop"),PendingIntent.FLAG_UPDATE_CURRENT|PendingIntent.FLAG_IMMUTABLE);
        Notification n=new Notification.Builder(this,"relay_connection").setSmallIcon(android.R.drawable.stat_notify_sync).setContentTitle("Monica 手机执行器").setContentText(text).setContentIntent(view).setOngoing(true).addAction(new Notification.Action.Builder(null,"停止连接",stop).build()).build();
        if(Build.VERSION.SDK_INT>=34)startForeground(621,n,ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE);else startForeground(621,n);
    }
    void update(String text) { status=text;main.post(()->{if(active)foreground(text);}); }
    private void connect() {
        if(!active||connecting)return;connecting=true;int current=epoch;update("正在认证");
        io.execute(()->{
            OkHttpClient opened=null;
            try {
                RelayConfig loaded=RelayConfig.load(this);String expectedBinding=store.binding();if(loaded==null||expectedBinding==null||!loaded.deviceId.equals(store.meta("paired_device","")))throw new IOException("请先配对设备");OkHttpClient http=loaded.client();
                opened=http;
                JSONObject auth=RelayConfig.post(http,loaded.baseUrl+"/v1/device/token",Json.obj("protocol",RelayConfig.PROTOCOL,"device_id",loaded.deviceId,"device_credential",loaded.credential),null);
                if(!RelayConfig.PROTOCOL.equals(auth.getString("protocol"))||!loaded.deviceId.equals(auth.getString("device_id")))throw new IOException("设备认证身份不一致");
                String access=auth.getString("access_token"),socketAddress=RelayEndpoint.socketUrl(loaded.baseUrl,loaded.allowInsecureHttp);long expires=auth.getLong("expires_at_ms");JSONArray allowed=auth.getJSONArray("allowed_packages"),capabilities=auth.getJSONArray("capabilities");
                main.post(()->{
                    if(!active||epoch!=current||!store.bindingValid(expectedBinding)) { cleanup(http,null);return; }
                    binding=expectedBinding;config=loaded;client=http;token=access;tokenExpiry=expires;tokenPackages=allowed;tokenCapabilities=capabilities;connecting=false;
                    Request request=new Request.Builder().url(socketAddress).header("Authorization","Bearer "+access).build();
                    socket=http.newWebSocket(request,new WebSocketListener() {
                        @Override public void onMessage(WebSocket web,String text) {
                            if(text.length()>1048576) { web.close(1009,"message limit");return; }
                            try { JSONObject data=RelayJson.parse(text);main.post(()->{if(active&&epoch==current&&socket==web)handle(data);}); }catch(Exception e) { web.close(1008,"invalid JSON"); }
                        }
                        @Override public void onMessage(WebSocket web,ByteString bytes) { web.close(1003,"JSON text required"); }
                        @Override public void onFailure(WebSocket web,Throwable error,Response response) { main.post(()->{if(socket==web&&epoch==current)lost("连接中断，等待重连");}); }
                        @Override public void onClosing(WebSocket web,int code,String reason) { web.close(code,reason);main.post(()->{if(socket==web&&epoch==current)lost("服务器关闭连接，等待重新认证");}); }
                        @Override public void onClosed(WebSocket web,int code,String reason) { main.post(()->{if(socket==web&&epoch==current)lost("连接已关闭，等待重连");}); }
                    });
                });
            }catch(Exception error) { cleanup(opened,null);main.post(()->{if(active&&epoch==current) { connecting=false;lost("认证或连接失败，请检查配对、地址与传输配置"); }}); }
        });
    }
    private void handle(JSONObject data) {
        try {
            if(!store.bindingValid(binding))throw new IllegalArgumentException("Pairing binding changed");
            String type=data.getString("type");
            if(!type.equals("ping")&&!type.equals("pong")&&!RelayConfig.PROTOCOL.equals(data.optString("protocol")))throw new IllegalArgumentException("Wrong protocol");
            if("hello".equals(type)) {
                if(!RelayConfig.PROTOCOL.equals(data.getString("protocol"))||!config.deviceId.equals(data.getString("device_id")))throw new IllegalArgumentException("Relay identity mismatch");
                generation=data.getLong("connection_generation");serverAtHello=data.getLong("server_time_ms");elapsedAtHello=SystemClock.elapsedRealtime();serverOffset=serverAtHello-System.currentTimeMillis();connectionAttempt=0;maxSentSeq=0;dispatcher.connected(generation);
                send(Json.obj("type","capabilities","protocol",RelayConfig.PROTOCOL,"commands",new JSONArray(RelayDispatcher.COMMANDS),"permissions",Json.obj("accessibility",ServiceAccess.enabled(this),"notification_access",MonitorController.hasAccess(this),"local_allowed_packages",config.packages),"install_id",store.installId(),"execution_epoch",dispatcher.executionEpoch));update("已连接 · "+(config.baseUrl.startsWith("http:")?"HTTP测试 · ":"")+config.deviceId);io.execute(this::sendEvents);
            } else if("ping".equals(type))send(Json.obj("type","pong","nonce",data.opt("nonce"),"device_time_ms",System.currentTimeMillis()));
            else if("pong".equals(type)) { }
            else if("events_ack".equals(type)) {
                if(!RelayConfig.PROTOCOL.equals(data.optString("protocol"))||!store.installId().equals(data.optString("install_id")))throw new IllegalArgumentException("Invalid event ACK");long ack=data.getLong("acked_seq");if(ack>maxSentSeq)throw new IllegalArgumentException("ACK beyond sent batch");String expectedBinding=binding;io.execute(()->{try { store.ack(expectedBinding,ack);sendEvents(); }catch(Exception e) { update("事件确认失败"); }});
            } else if("lease_revoked".equals(type))dispatcher.revoke(data.getString("session_id"),data.getLong("fence"),data.optString("reason","租约撤销"));
            else if("lease_updated".equals(type))dispatcher.leaseUpdated(data.getJSONObject("lease"));
            else if("cancel".equals(type))dispatcher.cancel(data.getString("command_id"));
            else if("command".equals(type)) {
                if(!RelayConfig.PROTOCOL.equals(data.optString("protocol"))||data.getLong("connection_generation")!=generation)throw new IllegalArgumentException("Stale connection command");dispatcher.receive(data);
            } else throw new IllegalArgumentException("Unsupported relay message");
        }catch(Exception error) { lost("协议校验失败，连接已撤销"); }
    }
    private void sendEvents() {
        if(!active||generation<=0||socket==null||!store.bindingValid(binding))return;
        try { JSONArray batch=store.batch();if(batch.length()==0)return;maxSentSeq=batch.getJSONObject(batch.length()-1).getLong("local_seq");send(Json.obj("type","events","protocol",RelayConfig.PROTOCOL,"install_id",store.installId(),"events",batch)); }
        catch(Exception error) { update("通知上行失败；本地队列保留"); }
    }
    void send(JSONObject data) { WebSocket web=socket;if(active&&web!=null)web.send(data.toString()); }
    String bindingTicket() { return binding; }
    long serverNow() { return serverAtHello>0?serverAtHello+(SystemClock.elapsedRealtime()-elapsedAtHello):System.currentTimeMillis()+serverOffset; }
    void persistReceipt(JSONObject data) {
        String expectedBinding=binding;io.execute(()->{try { synchronized(store) { if(!store.bindingValid(expectedBinding))return;store.save(data); }JSONObject saved=store.receipt(data.getString("command_id"));if(saved!=null) { saved.put("connection_generation",generation);send(saved); } }catch(Exception error) { main.post(()->lost("执行账本写入失败，停止控制")); }});
    }
    void upload(PhoneController.Frame frame,PhoneController.Result<JSONObject> callback) {
        final RelayConfig cfg=config;final String access=token;final OkHttpClient http=client;final int current=epoch;final long ticket=uploadGate.ticket();
        uploads.execute(()->{
            if(!active||epoch!=current||!uploadGate.current(ticket)||!store.bindingValid(binding))return;
            RelayWorkGate.Work cancel=null;
            try {
                Request request=new Request.Builder().url(cfg.baseUrl+"/v1/device/artifacts").header("Authorization","Bearer "+access).header("X-Frame-Id",frame.id).header("X-Frame-Sha256",frame.sha256).header("X-Artifact-Package",frame.packageName).post(RequestBody.create(frame.file,MediaType.get("image/png"))).build();
                Call call=http.newCall(request);RelayCleanup.Cancellation cancellation=new RelayCleanup.Cancellation(call::cancel);cancel=cancellation;if(!uploadGate.register(ticket,cancel)||cancellation.cancelled()||!active||epoch!=current||!uploadGate.current(ticket))return;
                JSONObject result;try(Response response=call.execute()) { if(!response.isSuccessful()||response.body()==null)throw new IOException("Artifact upload HTTP "+response.code());result=RelayJson.parse(response.body().string()); }
                if(!frame.sha256.equals(result.getString("sha256")))throw new IOException("Artifact hash mismatch");main.post(()->{if(active&&epoch==current)callback.success(result);});
            }catch(Exception error) { main.post(()->{if(active&&epoch==current)callback.failure("截图上传失败；未自动重试");}); }
            finally { if(cancel!=null)uploadGate.done(cancel); }
        });
    }
    private void heartbeat() {
        if(!active)return;if(serverNow()>=tokenExpiry&&tokenExpiry>0)lost("认证到期，重新连接");else { send(Json.obj("type","ping","nonce",UUID.randomUUID().toString()));io.execute(this::sendEvents); }
        main.postDelayed(tick,25000);
    }
    private void lost(String text) {
        if(!active)return;epoch++;uploadGate.invalidate();generation=0;connecting=false;WebSocket old=socket;OkHttpClient oldClient=client;socket=null;client=null;token=null;dispatcher.disconnected(text);cleanup(oldClient,old);update(text);
        long delay=Math.min(60000,1000L*(1L<<Math.min(6,connectionAttempt++)))+new Random().nextInt(500);main.postDelayed(this::connect,delay);
    }
    private void shutdown() {
        active=false;epoch++;uploadGate.invalidate();generation=0;connecting=false;main.removeCallbacks(tick);WebSocket old=socket;OkHttpClient oldClient=client;socket=null;client=null;if(dispatcher!=null)dispatcher.disconnected("用户停止连接");token=null;cleanup(oldClient,old);status="已停止连接";stopForeground(STOP_FOREGROUND_REMOVE);
    }
    private static void cleanup(OkHttpClient oldClient,WebSocket oldSocket) {
        if(oldClient==null&&oldSocket==null)return;
        RelayCleanup.execute(()->{
            // Only captured retired resources: a delayed cleanup must never touch a new connection.
            try { if(oldSocket!=null)oldSocket.cancel(); }finally {
                if(oldClient!=null)try { oldClient.dispatcher().cancelAll(); }finally {
                    try { oldClient.connectionPool().evictAll(); }finally { oldClient.dispatcher().executorService().shutdown(); }
                }
            }
        });
    }
    @Override public void onDestroy() { shutdown();if(instance==this)instance=null;io.shutdown();uploads.shutdownNow();super.onDestroy(); }
}
