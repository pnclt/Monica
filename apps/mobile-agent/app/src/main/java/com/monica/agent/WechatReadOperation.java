package com.monica.agent;

import org.json.*;
import java.text.Normalizer;
import java.util.function.BooleanSupplier;

/** Read-only, bounded navigation recipe. Every target is recomputed from a fresh on-phone observation. */
final class WechatReadOperation {
    private final AgentAccessibilityService service;
    private final BooleanSupplier live;
    private final String chat;
    private final boolean returnHome;
    private final PhoneController.Result<JSONObject> callback;
    private JSONObject reading;
    WechatReadOperation(AgentAccessibilityService service,String chat,boolean returnHome,BooleanSupplier live,PhoneController.Result<JSONObject> callback) {
        this.service=service;this.chat=chat;this.returnHome=returnHome;this.live=live;this.callback=callback;
    }
    static String normalized(String s) { return Normalizer.normalize(s,Normalizer.Form.NFKC).replaceAll("\\s+",""); }
    private void fail(String error) { if(live.getAsBoolean())callback.failure(error); }
    private interface Inspected { void run(PhoneController.Frame frame,JSONObject state) throws Exception; }
    void start() { inspect("read_chat_start",true,(frame,state)->{
        String page=state.optString("page");
        if("wechat.chat".equals(page)) { readChat(frame,state);return; }
        if(!"wechat.home".equals(page)||!state.optBoolean("trustworthy")) { fail("本地工具未确认微信首页／聊天页，转原图决策");return; }
        JSONArray lines=state.optJSONArray("visible_text_lines");JSONObject found=null;int count=0;
        if(lines!=null)for(int i=0;i<lines.length();i++) { JSONObject line=lines.getJSONObject(i);
            if(normalized(chat).equals(normalized(line.getString("text")))&&line.getDouble("confidence")>=.8) { found=line;count++; }
        }
        if(count!=1) { fail("目标会话在可见OCR结果中不唯一或未找到，不猜测位置");return; }
        JSONArray bounds=found.getJSONArray("bounds");float x=(float)((bounds.getDouble(0)+bounds.getDouble(2))/2),y=(float)((bounds.getDouble(1)+bounds.getDouble(3))/2);
        service.controller.emit("local_target_resolved",Json.obj("chat_name",chat,"frame_id",frame.id,"bounds",bounds,"source","exact_ocr_match"));
        service.panel.hide();service.handler.postDelayed(()->{
            if(!live.getAsBoolean())return;
            service.controller.tap(frame,x,y,new PhoneController.Result<JSONObject>() {
                public void success(JSONObject value) { service.handler.postDelayed(()->inspect("read_chat_opened",true,WechatReadOperation.this::readChat),500); }
                public void failure(String error) { fail(error); }
            });
        },250);
    }); }
    private void readChat(PhoneController.Frame frame,JSONObject state) throws Exception {
        if(!"wechat.chat".equals(state.optString("page"))||!state.optBoolean("trustworthy")||!normalized(chat).equals(normalized(state.optString("chat_title")))) {
            fail("未确认目标聊天标题，不读取其他会话后继续假定成功");return;
        }
        reading=Json.obj("chat_name",state.getString("chat_title"),"visible_text_lines",state.getJSONArray("visible_text_lines"),"source","on_phone_ocr",
            "frame_id",frame.id,"returned_home",false,"text_accuracy_independently_verified",false,"reading_scope","visible_text_only");
        service.controller.emit("chat_read_observed",new JSONObject(reading.toString()));
        if(!returnHome) { callback.success(reading);return; }
        returnBack(frame,2);
    }
    private void returnBack(PhoneController.Frame frame,int remaining) {
        service.panel.hide();service.handler.postDelayed(()->{
            if(!live.getAsBoolean())return;
            service.controller.back(frame,new PhoneController.Result<JSONObject>() {
                public void success(JSONObject value) { service.handler.postDelayed(()->inspect("read_chat_returned",false,(f,s)->{
                    if(!"wechat.home".equals(s.optString("page"))) {
                        if(remaining>1&&"wechat.chat".equals(s.optString("page"))&&s.optBoolean("trustworthy")&&normalized(chat).equals(normalized(s.optString("chat_title")))) {
                            returnBack(f,remaining-1);return;
                        }
                        fail("返回后的页面未确认是微信首页");return;
                    }
                    reading.put("returned_home",true);reading.put("navigation_postconditions_verified",true);reading.put("home_frame_id",f.id);
                    service.controller.emit("local_read_workflow_verified",reading);callback.success(reading);
                }),500); }
                public void failure(String error) { fail(error); }
            });
        },250);
    }
    private void inspect(String label,boolean content,Inspected next) {
        if(!live.getAsBoolean())return;service.panel.hide();
        service.handler.postDelayed(()->{
            if(!live.getAsBoolean())return;
            service.controller.capture(label,new PhoneController.Result<PhoneController.Frame>() {
                public void success(PhoneController.Frame frame) {
                    if(!live.getAsBoolean())return;service.panel.showTask("本地识别",()->service.runtime.stop("用户停止任务"));
                    service.vision.analyze(frame,content,chat,new PhoneController.Result<JSONObject>() {
                        public void success(JSONObject state) {
                            if(!live.getAsBoolean())return;
                            service.controller.emit("perception",Json.obj("label",label,"state",state));
                            try { next.run(frame,state); }catch(Exception error) { fail(error.getMessage()); }
                        }
                        public void failure(String error) { fail(error); }
                    });
                }
                public void failure(String error) { fail(error); }
            });
        },250);
    }
}
