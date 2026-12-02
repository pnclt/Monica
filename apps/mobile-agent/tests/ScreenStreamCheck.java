package com.monica.agent;
import org.json.*;
import java.nio.*;
import java.util.*;

/** Executable stream bounds/expiry/renewal/plane tests plus real OCR-box composer decisions. */
public final class ScreenStreamCheck {
    interface Checked { void run() throws Exception; }
    static int checks;static void check(boolean value,String message) { checks++;if(!value)throw new AssertionError(message); }
    static void deny(Checked work,String message) throws Exception { boolean rejected=false;try { work.run(); }catch(Exception e) { rejected=true; }check(rejected,message); }
    static JSONObject start(long expires) throws Exception { return new JSONObject().put("type","screen_start").put("protocol","monica.executor.v1").put("stream_id","11111111-1111-4111-8111-111111111111").put("session_id","22222222-2222-4222-8222-222222222222").put("fence",9).put("expires_at_ms",expires).put("max_width",720).put("fps",8).put("quality",65).put("target_package","com.tencent.mm"); }
    static JSONObject line(String text,double confidence,int... bounds) throws Exception { return new JSONObject().put("text",text).put("confidence",confidence).put("bounds",new JSONArray(bounds)); }
    public static void main(String[] args) throws Exception {
        long now=1000000;ScreenStreamPolicy.Request current=new ScreenStreamPolicy.Request(start(now+1000),now);check(current.fps==8&&current.maxWidth==720&&current.quality==65,"Negotiated stream parameters changed");
        check(current.renew(new ScreenStreamPolicy.Request(start(now+2000),now),now),"Live same-session renew rejected");check(!current.renew(new ScreenStreamPolicy.Request(start(now+1500),now),now),"Late renew shortened current expiry");
        check(!current.renew(new ScreenStreamPolicy.Request(start(now+3000),now+2000),now+2000),"Expired stream resurrected");
        JSONObject wrong=start(now+5000).put("fence",10);check(!current.sameScope(new ScreenStreamPolicy.Request(wrong,now)),"New fence considered same stream");
        deny(()->new ScreenStreamPolicy.Request(start(now),now),"Expired start accepted");deny(()->new ScreenStreamPolicy.Request(start(now+1000).put("fps",9),now),"FPS budget bypass");deny(()->new ScreenStreamPolicy.Request(start(now+1000).put("max_width",721),now),"Resolution budget bypass");deny(()->new ScreenStreamPolicy.Request(start(now+1000).put("quality",66),now),"JPEG quality budget bypass");deny(()->new ScreenStreamPolicy.Request(start(now+1000).put("target_package","com.tencent.mm&other=1"),now),"Invalid target accepted");
        check(Arrays.equals(ScreenStreamPolicy.size(1080,2400,720),new int[]{720,1600}),"Portrait source mapping wrong");check(Arrays.equals(ScreenStreamPolicy.size(2400,1080,720),new int[]{720,324}),"Landscape source mapping wrong");
        ByteBuffer plane=ByteBuffer.wrap(new byte[]{1,2,3,4,5,6,7,8,99,99,99,99,9,10,11,12,13,14,15,16});check(Arrays.equals(ScreenStreamPolicy.rgba(plane,2,2,12,4),new byte[]{1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16}),"Row padding leaked or last-row padding required");check(plane.position()==0,"Capture source buffer mutated");deny(()->ScreenStreamPolicy.rgba(ByteBuffer.allocate(2),2,2,12,4),"Truncated plane accepted");
        JSONArray voice=new JSONArray(new int[]{20,2100,80,2160}),emoji=new JSONArray(new int[]{820,2100,880,2160});JSONArray lines=new JSONArray().put(line("消息草稿",.96,150,2107,600,2150)).put(line("发送",.99,934,2105,1030,2150));
        JSONObject composer=WechatComposer.extract(lines,voice,emoji,true);check(composer.getString("text").equals("消息草稿"),"Composer draft not actual OCR text");check(composer.getJSONObject("send_button").getJSONArray("bounds").getInt(0)==934,"Send OCR bounds replaced with invented coordinates");
        check(WechatComposer.extract(lines,voice,emoji,false).isNull("text")&&WechatComposer.extract(lines,voice,emoji,false).getJSONArray("text_lines").length()==0,"Draft leaked without content permission");
        JSONArray duplicate=new JSONArray(lines.toString()).put(line("发送",.98,940,2108,1025,2148));check(WechatComposer.extract(duplicate,voice,emoji,true).isNull("send_button"),"Ambiguous send buttons accepted");
        check(WechatComposer.extract(new JSONArray().put(line("发送",.6,934,2105,1030,2150)),voice,emoji,true).isNull("send_button"),"Low-confidence send accepted");
        check(WechatComposer.extract(new JSONArray().put(line("发送",.99,400,1500,600,1540)),voice,emoji,true).isNull("send_button"),"Message text mistaken for composer send");
        ScreenStreamPolicy.FrameClock clock=new ScreenStreamPolicy.FrameClock();check(clock.ageMs(10000000000L,10012000000L,60012000000L)==12&&"monotonic".equals(clock.source()),"Deep sleep offset mistaken for image age");check(clock.ageMs(10000000000L,11000000000L,61000000000L)<0,"Repeated old buffer timestamp accepted as new");check(clock.ageMs(10001000000L,12000000000L,62000000000L)<0,"Old pixels relabeled fresh");check(clock.ageMs(13000000000L,13003000000L,63003000000L)==3,"Fresh source frame after reader replacement rejected");
        ScreenStreamPolicy.FrameClock boot=new ScreenStreamPolicy.FrameClock();check(boot.ageMs(60000000000L,10005000000L,60005000000L)==5&&"elapsed_realtime".equals(boot.source()),"Explicit producer BOOTTIME fallback failed");
        check(!ScreenStreamPolicy.refreshDue(649,0,0,0,false)&&ScreenStreamPolicy.refreshDue(650,0,0,0,false),"Static compositor refresh cadence wrong");check(!ScreenStreamPolicy.refreshDue(1000,900,0,0,false),"Dynamic real frames caused unnecessary refresh");check(!ScreenStreamPolicy.refreshDue(1000,0,0,0,true),"Surface replaced during active encoding");check(!ScreenStreamPolicy.refreshDue(1000,0,800,0,false),"Reader replacement storm");check(ScreenStreamPolicy.stalled(5000,0,0),"No-real-frame watchdog missing");
        String target="com.tencent.mm",own="com.monica.agent";
        StreamWindowPolicy.Window app=new StreamWindowPolicy.Window(1,target,false,true,false),ime=new StreamWindowPolicy.Window(2,own,true,true,false);
        check(StreamWindowPolicy.assess(target,own,true,Arrays.asList(app,ime))==StreamWindowPolicy.State.SAFE,"Focused target plus active bound own IME rejected");
        check(StreamWindowPolicy.assess(target,own,true,Arrays.asList(app,new StreamWindowPolicy.Window(2,null,true,true,false)))==StreamWindowPolicy.State.SAFE,"Own live IME with temporarily missing root rejected");
        check(StreamWindowPolicy.assess(target,own,false,Arrays.asList(app,ime))==StreamWindowPolicy.State.UNKNOWN,"IME without bound editor authorized");
        check(StreamWindowPolicy.assess(target,own,true,Arrays.asList(app,new StreamWindowPolicy.Window(2,"other.ime",true,true,false)))==StreamWindowPolicy.State.BLOCKED,"Other IME silently allowed");
        check(StreamWindowPolicy.assess(target,own,true,Arrays.asList(new StreamWindowPolicy.Window(1,null,true,true,false),ime))==StreamWindowPolicy.State.UNKNOWN,"Null application root treated safe");
        check(StreamWindowPolicy.assess(target,own,true,Arrays.asList(app,new StreamWindowPolicy.Window(1,"other.app",true,true,false)))==StreamWindowPolicy.State.BLOCKED,"Other application not immediately blocked");
        check(StreamWindowPolicy.assess(target,own,true,Arrays.asList(app,new StreamWindowPolicy.Window(3,"com.android.systemui",true,true,false)))==StreamWindowPolicy.State.BLOCKED,"Notification shade allowed");
        check(StreamWindowPolicy.assess(target,own,true,Arrays.asList(app,new StreamWindowPolicy.Window(3,"com.android.systemui",false,false,true)))==StreamWindowPolicy.State.SAFE,"Passive status bar rejected");
        check(StreamWindowPolicy.assess(target,own,true,Arrays.asList(app,new StreamWindowPolicy.Window(4,own,false,false,false)))==StreamWindowPolicy.State.BLOCKED,"Own accessibility overlay incorrectly whitelisted");
        check(StreamWindowPolicy.assess(target,own,true,Collections.emptyList())==StreamWindowPolicy.State.UNKNOWN,"Empty window snapshot authorized");
        StreamWindowPolicy.Transition hold=new StreamWindowPolicy.Transition();check(hold.pending(100)&&hold.pending(599)&&!hold.pending(600),"Unknown transition grace exceeded 500ms");hold.clear();check(hold.pending(1000),"Resolved transition failed to reset");
        System.out.println("Screen stream/composer checks passed: "+checks+" scope, timing, geometry, RGBA and OCR invariants");
    }
}
