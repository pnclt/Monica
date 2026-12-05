package com.monica.agent;

import org.json.*;
import java.util.*;

/** Versioned phone-side contracts; coordinates refer to the full screenshot, normalized to [0,1). */
final class AgentContracts {
    static final int VERSION=1;
    static JSONObject capabilities(AgentAccessibilityService service) {
        return Json.obj("schema_version",VERSION,"controller","android_accessibility_ime","screenshot",true,
            "actions",new JSONArray(Arrays.asList("tap","swipe","input","back","wait","finish")),
            "coordinate_space","normalized_full_screenshot","input_requires_selected_ime",true,
            "scope","one_user_selected_package","locked_screen",false,"max_steps",12);
    }
    static JSONObject observation(PhoneController.Frame frame,int step) {
        return Json.obj("schema_version",VERSION,"step",step,"frame_id",frame.id,"package",frame.packageName,
            "width",frame.bitmap.getWidth(),"height",frame.bitmap.getHeight(),"captured_elapsed_ms",frame.capturedElapsed,
            "source","AccessibilityService.takeScreenshot","text_extraction","none","coordinate_space","normalized_full_screenshot");
    }
    static JSONObject receipt(String actionId,String kind,String status,JSONObject detail) {
        return Json.obj("schema_version",VERSION,"action_id",actionId,"kind",kind,"execution_status",status,
            "business_effect_verified",false,"detail",detail);
    }
    static final class Action {
        final JSONObject json;
        final String kind;
        Action(JSONObject json,String expectedFrame) throws JSONException {
            this.json=json;kind=json.getString("kind");
            if(!expectedFrame.equals(json.getString("frame_id")))throw new IllegalArgumentException("模型动作引用了其他截图");
            Set<String> keys=new HashSet<>(Arrays.asList("kind","frame_id","reason"));
            switch(kind) {
                case "tap": keys.addAll(Arrays.asList("x","y"));point("x");point("y");break;
                case "swipe":
                    keys.addAll(Arrays.asList("x","y","end_x","end_y","duration_ms"));
                    point("x");point("y");point("end_x");point("end_y");integer("duration_ms",100,1500);break;
                case "input": keys.add("text");String text=json.getString("text");if(text.isEmpty()||text.length()>2000)throw new IllegalArgumentException("模型输入长度须为1至2000字符");break;
                case "wait": keys.add("duration_ms");integer("duration_ms",100,3000);break;
                case "back":case "app.background": break;
                case "wechat_read_chat":
                    keys.addAll(Arrays.asList("chat_name","return_home"));
                    String name=json.getString("chat_name");if(name.trim().isEmpty()||name.length()>80)throw new IllegalArgumentException("会话名称须为1至80字符");
                    if(!(json.get("return_home") instanceof Boolean))throw new IllegalArgumentException("return_home须为布尔值");break;
                case "finish": keys.addAll(Arrays.asList("outcome","message"));
                    if(!Arrays.asList("completed","need_user","cannot_complete").contains(json.getString("outcome")))throw new IllegalArgumentException("未知结束状态");
                    if(json.getString("message").length()>2000)throw new IllegalArgumentException("结束信息过长");break;
                default: throw new IllegalArgumentException("不支持的动作："+kind);
            }
            Iterator<String> iterator=json.keys();while(iterator.hasNext())if(!keys.contains(iterator.next()))throw new IllegalArgumentException("动作包含不支持的字段");
            if(json.has("reason")&&json.getString("reason").length()>1000)throw new IllegalArgumentException("动作说明过长");
        }
        float point(String key) throws JSONException {
            Object raw=json.get(key);if(!(raw instanceof Number))throw new IllegalArgumentException("坐标必须是数字");
            double value=((Number)raw).doubleValue();if(Double.isNaN(value)||Double.isInfinite(value)||value<0||value>=1)throw new IllegalArgumentException("归一化坐标须为[0,1)");return (float)value;
        }
        long integer(String key,int min,int max) throws JSONException {
            Object raw=json.get(key);if(!(raw instanceof Number))throw new IllegalArgumentException("时长必须是整数");
            double d=((Number)raw).doubleValue();long value=((Number)raw).longValue();
            if(d!=value||value<min||value>max)throw new IllegalArgumentException("时长超出限制");return value;
        }
    }
}
