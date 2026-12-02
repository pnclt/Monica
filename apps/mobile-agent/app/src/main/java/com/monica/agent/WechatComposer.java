package com.monica.agent;
import org.json.*;

/** Composer evidence comes only from OCR boxes in the actual voice/emoji row. No click coordinates are invented. */
final class WechatComposer {
    static JSONObject extract(JSONArray lines,JSONArray voice,JSONArray emoji,boolean includeText) throws Exception {
        double row=(voice.getDouble(1)+voice.getDouble(3))/2,half=Math.max(voice.getDouble(3)-voice.getDouble(1),emoji.getDouble(3)-emoji.getDouble(1));
        JSONArray textLines=new JSONArray();JSONObject send=null;int sends=0;StringBuilder text=new StringBuilder();
        for(int i=0;i<lines.length();i++) { JSONObject line=lines.getJSONObject(i);JSONArray b=line.getJSONArray("bounds");double x=(b.getDouble(0)+b.getDouble(2))/2,y=(b.getDouble(1)+b.getDouble(3))/2,confidence=line.getDouble("confidence");String value=line.getString("text").trim();if(confidence<.8||Math.abs(y-row)>half*.85)continue;
            if((value.equals("发送")||value.equalsIgnoreCase("Send"))&&b.getDouble(0)>emoji.getDouble(2)) { send=new JSONObject(line.toString());sends++; }
            else if(includeText&&x>voice.getDouble(2)&&x<emoji.getDouble(0)) { if(text.length()>0)text.append('\n');text.append(value);textLines.put(new JSONObject(line.toString())); }
        }
        return new JSONObject().put("source","ocr").put("text",includeText?text.toString():JSONObject.NULL).put("text_lines",textLines).put("text_scope","visible_composer_row_only").put("send_button",sends==1?send:JSONObject.NULL);
    }
}
