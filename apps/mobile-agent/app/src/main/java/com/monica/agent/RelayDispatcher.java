package com.monica.agent;

import android.content.Intent;
import android.os.SystemClock;
import org.json.*;
import java.io.File;
import java.util.*;

/** Deterministic one-command adapter. No agent loop, model, background goal or stale-action retry. */
final class RelayDispatcher {
    static final String[] COMMANDS={"app.open","capture","observe","tap","swipe","back","input_text","notification.open","app.background"};
    private final RelayConnectionService bridge;
    private final RelayWorkGate acceptanceGate=new RelayWorkGate();
    private final ArrayDeque<JSONObject> queue=new ArrayDeque<>();
    private final LinkedHashMap<String,Source> sources=new LinkedHashMap<String,Source>() { protected boolean removeEldestEntry(Map.Entry<String,Source> e) { return size()>24; } };
    private JSONObject active,lease;private String session;private long fence,generation,deadline,leaseExpiry;private int controllerToken;private boolean submitted;
    long executionEpoch;
    private AgentAccessibilityService service;private RunRecord run;
    private static final class Source { final File file;final JSONObject frame;final long epoch;Source(File file,JSONObject frame,long epoch) { this.file=file;this.frame=frame;this.epoch=epoch; } }
    RelayDispatcher(RelayConnectionService bridge) { this.bridge=bridge;executionEpoch=bridge.store.nextEpoch(); }
    void connected(long value) { disconnected("新连接代次");generation=value;executionEpoch=bridge.store.nextEpoch(); }
    void disconnected(String reason) {
        ScreenStreamService.stopAll("device_offline");
        acceptanceGate.invalidate();
        if(active!=null)finish("unknown",new JSONObject(),"effect_unknown",reason);while(!queue.isEmpty()) { JSONObject item=queue.remove();emit(item,"cancelled",new JSONObject(),"device_offline",reason); }
        resetController();session=null;lease=null;generation=0;sources.clear();executionEpoch=bridge.store.nextEpoch();
    }
    void localStop(String reason) {
        ScreenStreamService.stopAll("policy_changed");
        acceptanceGate.invalidate();
        if(session!=null)EventLog.lifecycle(bridge,"executor_control_stopped");
        if(session!=null)bridge.store.revoke(session,fence);if(active!=null)finish(submitted?"unknown":"cancelled",new JSONObject(),submitted?"effect_unknown":"cancelled",reason);
        while(!queue.isEmpty())emit(queue.remove(),"cancelled",new JSONObject(),"policy_changed",reason);resetController();session=null;lease=null;sources.clear();executionEpoch=bridge.store.nextEpoch();
    }
    void revoke(String id,long value,String reason) {
        bridge.store.revoke(id,value);
        if(id.equals(session)&&value>=fence)localStop(reason);
        Iterator<JSONObject> iterator=queue.iterator();while(iterator.hasNext()) { JSONObject item=iterator.next();if(id.equals(item.optJSONObject("command").optString("session_id"))) { iterator.remove();emit(item,"cancelled",new JSONObject(),"policy_changed",reason); } }
    }
    String streamGuard(ScreenStreamPolicy.Request request) {
        try {
            long time=now();if(generation==0||bridge.generation!=generation)return "device_offline";
            if(MainActivity.paused(bridge)||bridge.serverPaused)return "control_paused";
            if(session==null||lease==null||!session.equals(request.session)||fence!=request.fence||bridge.store.revoked(session))return "stale_fence";
            if(time>=leaseExpiry||time>=request.expires||request.expires>leaseExpiry)return "expired";
            if(!request.target.equals(lease.getString("target_package"))||!bridge.config.permits(request.target)||!contains(identityAllowed(),request.target)||!contains(lease.getJSONArray("allowed_packages"),request.target)||!contains(lease.getJSONArray("capabilities"),"screen.read")||!contains(bridge.identityCapabilities,"screen.read"))return "forbidden";
            AgentAccessibilityService current=AgentAccessibilityService.instance;if(current==null||current!=service||current.controller==null||!ServiceAccess.enabled(bridge)||current.controller.sessionToken()!=controllerToken||!current.controller.isArmed())return "permission_required";
            if(bridge.getSystemService(android.app.KeyguardManager.class).isKeyguardLocked()||!bridge.getSystemService(android.os.PowerManager.class).isInteractive())return "screen_locked";
            StreamWindowPolicy.State window=current.controller.streamWindowState(request.target);if(window==StreamWindowPolicy.State.BLOCKED)return "wrong_foreground";if(window!=StreamWindowPolicy.State.SAFE)return "foreground_pending";
            return null;
        }catch(Exception e) { return "permission_required"; }
    }
    private JSONArray identityAllowed() { return bridge.identityPackages; }
    void leaseUpdated(JSONObject updated) throws Exception {
        if(session==null||!session.equals(updated.getString("session_id"))||updated.getLong("fence")!=fence||bridge.store.revoked(session))return;
        if(now()>=leaseExpiry) { localStop("租约已到期，不能通过迟到续约恢复");return; }
        long expiry=updated.getLong("expires_at_ms");if(expiry>leaseExpiry) { leaseExpiry=expiry;lease=updated;if(active!=null)deadline=Math.min(command(active).getLong("expires_at_ms"),leaseExpiry); }
    }
    void cancel(String id) {
        bridge.store.cancel(id);
        if(active!=null&&id.equals(command(active).optString("command_id"))) { localStop("云端请求取消；已提交的动作需核对");return; }
        Iterator<JSONObject> i=queue.iterator();while(i.hasNext()) { JSONObject item=i.next();if(id.equals(command(item).optString("command_id"))) { i.remove();emit(item,"cancelled",new JSONObject(),"cancelled","指令已取消"); } }
    }
    private static JSONObject command(JSONObject envelope) { return envelope.optJSONObject("command"); }
    void receive(JSONObject envelope) throws Exception {
        JSONObject command=envelope.getJSONObject("command");validate(command);
        if(queue.size()>=32)throw new IllegalArgumentException("Command queue full");
        JSONObject initial=receipt(envelope,"accepted",new JSONObject(),null,null);
        final long receivedTicket=acceptanceGate.ticket(),receivedGeneration=generation;
        final String receivedBinding=bridge.bindingTicket();
        bridge.io.execute(()->{
            try {
                JSONObject old=bridge.store.reserve(receivedBinding,command,initial);
                bridge.main.post(()->{
                    if(old!=null) { if(!old.optBoolean("pending")) { try { old.put("connection_generation",bridge.generation); }catch(Exception ignored) { }bridge.send(old); }return; }
                    if(!acceptanceGate.current(receivedTicket)||generation!=receivedGeneration||generation!=bridge.generation||generation==0||bridge.store.cancelled(command.optString("command_id"))) { emit(envelope,"cancelled",new JSONObject(),"policy_changed","接收后会话已停止或指令已取消，未执行");return; }
                    bridge.send(initial);queue.add(envelope);next();
                });
            }catch(Exception e) { bridge.main.post(()->{try { bridge.send(receipt(envelope,"failed",new JSONObject(),"command_conflict","指令ID重复且内容不同")); }catch(Exception ignored) { }}); }
        });
    }
    private void validate(JSONObject c) throws Exception {
        RelayJson.keys(c,"protocol","command_id","device_id","session_id","issued_at_ms","expires_at_ms","name","parameters","preconditions");
        if(!RelayConfig.PROTOCOL.equals(c.getString("protocol"))||!bridge.config.deviceId.equals(c.getString("device_id")))throw new IllegalArgumentException("Command identity mismatch");
        for(String key:new String[]{"command_id","session_id"})if(!c.getString(key).matches("[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}"))throw new IllegalArgumentException("Invalid ID");
        long issued=RelayJson.integer(c,"issued_at_ms",0,Long.MAX_VALUE),expires=RelayJson.integer(c,"expires_at_ms",0,Long.MAX_VALUE);if(expires<=issued||expires-issued>120000)throw new IllegalArgumentException("Invalid TTL");
        String name=c.getString("name");JSONObject p=c.getJSONObject("parameters"),pre=c.getJSONObject("preconditions");
        switch(name) {
            case "capture":case "back":case "app.background":RelayJson.keys(p);break;
            case "observe":RelayJson.keys(p,"include_content");if(!(p.get("include_content") instanceof Boolean))throw new IllegalArgumentException("include_content must be boolean");break;
            case "app.open":RelayJson.keys(p,"package");if(!p.getString("package").matches("[A-Za-z_][A-Za-z0-9_]*(\\.[A-Za-z_][A-Za-z0-9_]*)+"))throw new IllegalArgumentException("Invalid package");break;
            case "notification.open":RelayJson.keys(p,"notification_key");if(!(p.get("notification_key") instanceof String)||p.getString("notification_key").isEmpty()||p.getString("notification_key").length()>4096)throw new IllegalArgumentException("Notification key invalid");break;
            case "tap":RelayJson.keys(p,"x","y");point(p,"x");point(p,"y");break;
            case "swipe":RelayJson.keys(p,"x","y","end_x","end_y","duration_ms");for(String key:new String[]{"x","y","end_x","end_y"})point(p,key);RelayJson.integer(p,"duration_ms",100,1500);break;
            case "input_text":RelayJson.keys(p,"text","expected_previous_text");if(!(p.get("text") instanceof String)||(!p.isNull("expected_previous_text")&&!(p.get("expected_previous_text") instanceof String)))throw new IllegalArgumentException("Text must be string");int n=p.getString("text").length();if(n<1||n>2000||(!p.isNull("expected_previous_text")&&p.getString("expected_previous_text").length()>8000))throw new IllegalArgumentException("Invalid text length");break;
            default:throw new IllegalArgumentException("Unsupported command");
        }
        if(Arrays.asList("tap","swipe","back","input_text","app.background").contains(name))RelayJson.keys(pre,"frame_id","frame_sha256","foreground_package","execution_epoch");
        else if(pre.length()>0)RelayJson.keys(pre,"frame_id","frame_sha256","foreground_package","execution_epoch");
    }
    private static float point(JSONObject object,String key) throws Exception { Object raw=object.get(key);if(!(raw instanceof Number))throw new IllegalArgumentException("Coordinate must be numeric");double d=((Number)raw).doubleValue();if(!Double.isFinite(d)||d<0||d>=1)throw new IllegalArgumentException("Coordinate outside frame");return (float)d; }
    private void next() {
        if(active!=null||queue.isEmpty())return;
        if(PhoneController.nativeOperationPending()) {
            JSONObject waiting=queue.peek();try { if(command(waiting).getLong("expires_at_ms")<=now()||waiting.getJSONObject("lease").getLong("expires_at_ms")<=now()) { queue.remove();emit(waiting,"expired",new JSONObject(),"expired","等待旧原语结算期间指令过期"); } }catch(Exception e) { queue.remove();emit(waiting,"failed",new JSONObject(),"invalid_command","无效等待指令"); }
            bridge.main.postDelayed(this::next,75);return;
        }
        if(session!=null&&leaseExpiry>0&&now()>=leaseExpiry) { bridge.store.revoke(session,fence);resetController();session=null;lease=null;sources.clear();executionEpoch=bridge.store.nextEpoch(); }
        active=queue.remove();ScreenStreamService.commandStarting();submitted=false;JSONObject c=command(active);
        try {
            if(MainActivity.paused(bridge)||bridge.serverPaused)throw new Guard("policy_changed",bridge.serverPaused?"工作台已暂停远程控制":"手机已暂停远程控制");
            if(bridge.store.cancelled(c.getString("command_id")))throw new Guard("cancelled","指令已取消");
            if(generation==0||active.getLong("connection_generation")!=generation)throw new Guard("device_offline","指令不属于当前连接");
            JSONObject incoming=active.getJSONObject("lease");String id=incoming.getString("session_id");long nextFence=incoming.getLong("fence");
            if(!id.equals(c.getString("session_id"))||bridge.store.revoked(id))throw new Guard("stale_fence","会话已撤销");
            long now=now();deadline=Math.min(c.getLong("expires_at_ms"),incoming.getLong("expires_at_ms"));if(deadline<=now)throw new Guard("expired","指令或租约已过期");if(c.getLong("issued_at_ms")>now+30000)throw new Guard("clock_skew","指令时钟不一致");
            String target=incoming.getString("target_package");if(!bridge.config.permits(target)||!contains(incoming.getJSONArray("allowed_packages"),target)||!contains(bridge.identityPackages,target))throw new Guard("forbidden","手机本地App范围拒绝此请求");
            String name=c.getString("name"),required=Arrays.asList("capture","observe").contains(name)?"screen.read":"ui.control";
            if(!contains(incoming.getJSONArray("capabilities"),required)||!contains(bridge.identityCapabilities,required))throw new Guard("forbidden","租约不具备所需能力");
            service=AgentAccessibilityService.instance;if(service==null||!ServiceAccess.enabled(bridge))throw new Guard("permission_required","无障碍服务未连接");
            if(bridge.getSystemService(android.app.KeyguardManager.class).isKeyguardLocked()||!bridge.getSystemService(android.os.PowerManager.class).isInteractive())throw new Guard("screen_locked","手机已锁屏或息屏");
            if(session==null||!id.equals(session)||nextFence!=fence) {
                if(nextFence<=bridge.store.maxFence())throw new Guard("stale_fence","旧持有者指令已失效");
                resetController();session=id;fence=nextFence;bridge.store.maxFence(fence);executionEpoch=bridge.store.nextEpoch();sources.clear();run=new RunRecord(bridge,"remote_executor");run.set("relay_device_id",bridge.config.deviceId);run.set("session_id",session);run.set("fence",fence);run.set("uses_model_network",false);bridge.getSharedPreferences("agent",0).edit().putString("last_run",run.id).apply();
                service.panel.hide();service.controller.arm(target,run);controllerToken=service.controller.sessionToken();
            } else if(service.controller.sessionToken()!=controllerToken||!service.controller.isArmed())throw new Guard("policy_changed","本地控制已被停止");
            lease=incoming;leaseExpiry=incoming.getLong("expires_at_ms");int token=service.controller.sessionToken();String commandId=c.getString("command_id");
            Runnable timeout=new Runnable() { public void run() { if(active==null||!commandId.equals(command(active).optString("command_id")))return;long left=deadline-now();if(left<=0)localStop("指令时限已到；不执行后续动作");else bridge.main.postDelayed(this,left); } };bridge.main.postDelayed(timeout,Math.max(1,deadline-now()));
            if("app.open".equals(name)||"notification.open".equals(name))open(c,target);else if("capture".equals(name)||"observe".equals(name))capture(c);else act(c);
        }catch(Guard e) { finish(e.code.equals("expired")?"expired":e.code.equals("cancelled")?"cancelled":"failed",new JSONObject(),e.code,e.getMessage()); }catch(Exception e) { finish("failed",new JSONObject(),"invalid_command","执行参数或状态无效"); }
    }
    private boolean live(String id) { return !MainActivity.paused(bridge)&&!bridge.serverPaused&&active!=null&&id.equals(command(active).optString("command_id"))&&generation==bridge.generation&&generation>0&&now()<deadline&&lease!=null&&now()<leaseExpiry&&service!=null&&service.controller.sessionToken()==controllerToken&&!bridge.store.revoked(session)&&!bridge.store.cancelled(id); }
    boolean commandBusy() { return active!=null||!queue.isEmpty(); }
    private long now() { return bridge.serverNow(); }
    private static boolean contains(JSONArray a,String v) { for(int i=0;i<a.length();i++)if(v.equals(a.optString(i)))return true;return false; }
    private void open(JSONObject c,String target) throws Exception {
        String id=c.getString("command_id");JSONObject p=c.getJSONObject("parameters");
        if(c.getString("name").equals("app.open")) {
            if(!target.equals(p.getString("package")))throw new Guard("forbidden","打开App必须符合租约范围");Intent launch=bridge.getPackageManager().getLaunchIntentForPackage(target);if(launch==null)throw new Guard("unsupported","没有可启动入口");launch.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);prepare();service.startActivity(launch);
        }else { if(!"com.tencent.mm".equals(target))throw new Guard("unsupported","此通知入口仅支持微信");prepare();NotificationCaptureService.openNotification(p.getString("notification_key")); }
        emit(active,"dispatched",Json.obj("submitted",true,"effect_verified",false),null,null);
        long limit=SystemClock.elapsedRealtime()+3500;
        Runnable check=new Runnable() { public void run() { if(!live(id))return;String actual=service.controller.activePackage();if(target.equals(actual))finish("executed",Json.obj("foreground_package",actual,"effect_verified",true),null,null);else if(SystemClock.elapsedRealtime()>limit)finish("unknown",Json.obj("foreground_package",actual,"submitted",true),"wrong_foreground","启动已提交，但前台核验失败");else bridge.main.postDelayed(this,150); } };bridge.main.postDelayed(check,250);
    }
    private void capture(JSONObject c) throws Exception {
        final String id=c.getString("command_id");service.panel.hide();
        service.controller.capture("remote_"+c.getString("name"),new PhoneController.Result<PhoneController.Frame>() {
            public void success(PhoneController.Frame frame) {
                if(!live(id))return;
                JSONObject meta=Json.obj("frame_id",frame.id,"sha256",frame.sha256,"width",frame.bitmap.getWidth(),"height",frame.bitmap.getHeight(),"package",frame.packageName,"captured_at_ms",System.currentTimeMillis()-(SystemClock.elapsedRealtime()-frame.capturedElapsed));
                sources.put(frame.id,new Source(frame.file,meta,executionEpoch));
                bridge.upload(frame,new PhoneController.Result<JSONObject>() {
                    public void success(JSONObject artifact) {
                        if(!live(id))return;try { meta.put("artifact_id",artifact.getString("artifact_id"));JSONObject result=Json.obj("frame",meta,"execution_epoch",executionEpoch);
                            if(c.getString("name").equals("observe"))service.vision.analyze(frame,c.getJSONObject("parameters").getBoolean("include_content"),new PhoneController.Result<JSONObject>() {
                                public void success(JSONObject value) { if(live(id)) { try { result.put("perception",value); }catch(Exception ignored) { }finish("executed",result,null,null); } }
                                public void failure(String error) { if(live(id)) { try { result.put("perception",Json.obj("page","unknown","trustworthy",false,"reason","local_vision_failed")); }catch(Exception ignored) { }finish("executed",result,null,null); } }
                            });else finish("executed",result,null,null);
                        }catch(Exception e) { finish("failed",new JSONObject(),"invalid_artifact","图片回执错误"); }
                    }
                    public void failure(String error) { if(live(id))finish("failed",new JSONObject(),"artifact_upload_failed",error); }
                });
            }
            public void failure(String error) { if(live(id))finish("failed",new JSONObject(),classify(error),error); }
        });
    }
    private void act(JSONObject c) throws Exception {
        final String id=c.getString("command_id"),name=c.getString("name");final JSONObject p=c.getJSONObject("parameters"),pre=c.getJSONObject("preconditions");Source source=sources.get(pre.getString("frame_id"));
        if(source==null||source.epoch!=executionEpoch||pre.getLong("execution_epoch")!=executionEpoch||!source.frame.getString("sha256").equals(pre.getString("frame_sha256"))||!lease.getString("target_package").equals(pre.getString("foreground_package")))throw new Guard("frame_stale","需要当前租约的新观察");
        JSONObject action=Json.obj("kind",name.equals("input_text")?"input":name,"frame_id",pre.getString("frame_id"));for(Iterator<String> i=p.keys();i.hasNext();) { String key=i.next();if(!key.equals("expected_previous_text"))action.put(key,p.get(key)); }
        AgentContracts.Action checked=new AgentContracts.Action(action,pre.getString("frame_id"));service.panel.hide();
        service.controller.capture("remote_pre_action",new PhoneController.Result<PhoneController.Frame>() {
            public void success(PhoneController.Frame fresh) {
                if(!live(id))return;
                try {
                    JSONObject continuity=FrameComparison.compare(source.file,fresh,checked);run.event("frame_continuity",continuity);if(!continuity.getBoolean("same_enough")) { finish("failed",continuity,"page_changed","页面变化，旧动作未执行");return; }
                    prepare();service.controller.onDispatched=()->{if(live(id))emit(active,"dispatched",Json.obj("submitted",true,"effect_verified",false),null,null);};
                    PhoneController.Result<JSONObject> callback=new PhoneController.Result<JSONObject>() { public void success(JSONObject result) { if(live(id))finish("executed",result,null,null); }public void failure(String error) { if(live(id))finish("app.background".equals(name)&&submitted?"unknown":"failed",new JSONObject(),"app.background".equals(name)&&submitted?"effect_unknown":classify(error),error); } };
                    switch(name) {
                        case "tap":service.controller.tap(fresh,point(p,"x")*fresh.bitmap.getWidth(),point(p,"y")*fresh.bitmap.getHeight(),callback);break;
                        case "swipe":service.controller.swipe(fresh,point(p,"x")*fresh.bitmap.getWidth(),point(p,"y")*fresh.bitmap.getHeight(),point(p,"end_x")*fresh.bitmap.getWidth(),point(p,"end_y")*fresh.bitmap.getHeight(),p.getLong("duration_ms"),callback);break;
                        case "back":service.controller.back(fresh,callback);break;
                        case "app.background":ScreenStreamService.stopAll("app_backgrounded");service.controller.background(fresh,callback);break;
                        case "input_text":AgentInputMethodService.commit(service.controller,p.getString("text"),p.isNull("expected_previous_text")?null:p.getString("expected_previous_text"),callback);break;
                    }
                }catch(Exception e) { finish("failed",new JSONObject(),"invalid_command","动作校验失败，未重试"); }
            }
            public void failure(String error) { if(live(id))finish("failed",new JSONObject(),classify(error),error); }
        });
    }
    private String classify(String message) { if(message.contains("锁屏")||message.contains("息屏"))return "screen_locked";if(message.contains("前台")||message.contains("焦点"))return "wrong_foreground";if(message.contains("草稿"))return "existing_draft";if(message.contains("服务")||message.contains("键盘"))return "permission_required";return "effect_unknown"; }
    private JSONObject receipt(JSONObject e,String state,JSONObject result,String code,String message) throws Exception { JSONObject c=command(e),l=e.getJSONObject("lease");return Json.obj("type","receipt","protocol",RelayConfig.PROTOCOL,"connection_generation",e.getLong("connection_generation"),"command_id",c.getString("command_id"),"session_id",c.getString("session_id"),"fence",l.getLong("fence"),"receipt_seq",1,"execution_status",state,"result",result,"error",code==null?JSONObject.NULL:Json.obj("code",code,"message",message,"retryable",false),"device_time_ms",System.currentTimeMillis()); }
    private void emit(JSONObject e,String state,JSONObject result,String code,String message) { try { if("dispatched".equals(state)&&active==e)submitted=true;bridge.persistReceipt(receipt(e,state,result,code,message)); }catch(Exception ignored) { bridge.update("命令回执构造失败"); } }
    private void prepare() throws Exception { JSONObject prepared=receipt(active,"prepared",new JSONObject(),null,null);bridge.store.save(prepared);bridge.send(bridge.store.receipt(prepared.getString("command_id"))); }
    private void finish(String state,JSONObject result,String code,String message) {
        if(active==null)return;JSONObject ended=active;active=null;if(service!=null)service.controller.onDispatched=null;emit(ended,state,result,code,message);bridge.main.post(this::next);
    }
    private void resetController() { if(service!=null) { service.controller.onDispatched=null;service.controller.stop();service.panel.hide(); }if(run!=null)run.finishStatus("closed_unverified","远程控制会话已结束");run=null; }
    private static final class Guard extends Exception { final String code;Guard(String code,String message) { super(message);this.code=code; } }
}
