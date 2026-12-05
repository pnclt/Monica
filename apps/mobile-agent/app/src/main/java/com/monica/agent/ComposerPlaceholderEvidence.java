package com.monica.agent;
import org.json.*;

/** Positive evidence for a known empty-field hint, never a global text-removal rule. */
final class ComposerPlaceholderEvidence {
    static boolean knownHint(String text) { return "可按住转文字".equals(text.replaceAll("\\s+","")); }
    static JSONObject inspect(JSONObject composer,JSONArray voice,JSONArray emoji,JSONObject anchors,byte[] bgr,int w,int h) throws Exception {
        JSONArray lines=composer.getJSONArray("text_lines");
        if(!composer.isNull("send_button")||lines.length()!=1||!knownHint(lines.getJSONObject(0).getString("text"))||bgr==null||bgr.length!=(long)w*h*3||anchors==null)return null;
        JSONObject add=anchors.optJSONObject("add");if(add==null||add.optDouble("score",0)<.92||!add.has("bounds"))return null;
        JSONArray a=add.getJSONArray("bounds"),b=lines.getJSONObject(0).getJSONArray("bounds");
        double left=voice.getDouble(2),right=emoji.getDouble(0),span=right-left,row=(voice.getDouble(1)+voice.getDouble(3))/2,iconH=voice.getDouble(3)-voice.getDouble(1);
        double cx=(b.getDouble(0)+b.getDouble(2))/2,cy=(b.getDouble(1)+b.getDouble(3))/2,bw=b.getDouble(2)-b.getDouble(0);
        if(span<=0||iconH<=0||a.getDouble(0)<=emoji.getDouble(2)||Math.abs((a.getDouble(1)+a.getDouble(3))/2-row)>iconH*.3||Math.abs((emoji.getDouble(1)+emoji.getDouble(3))/2-row)>iconH*.3)return null;
        if(b.getDouble(0)<=left||b.getDouble(2)>=right||Math.abs(cx-(left+right)/2)>span*.10||Math.abs(cy-row)>iconH*.3||bw<span*.12||bw>span*.65)return null;
        int x0=b.getInt(0),y0=b.getInt(1),x1=b.getInt(2),y1=b.getInt(3);if(x0<0||y0<0||x1>w||y1>h||x1<=x0||y1<=y0)return null;
        int[] hist=new int[256];int count=(x1-x0)*(y1-y0),nonNeutral=0;
        for(int y=y0;y<y1;y++)for(int x=x0;x<x1;x++) { int p=(y*w+x)*3,bb=bgr[p]&255,g=bgr[p+1]&255,r=bgr[p+2]&255,gray=(bb+g+r)/3;hist[gray]++;if(Math.max(bb,Math.max(g,r))-Math.min(bb,Math.min(g,r))>12)nonNeutral++; }
        int background=0;for(int i=1;i<256;i++)if(hist[i]>hist[background])background=i;
        if(background<20||background>65||nonNeutral>count*.01)return null;
        int flat=0,ink=0,bright=0;for(int i=0;i<256;i++) { if(Math.abs(i-background)<=8)flat+=hist[i];if(i>=background+20)ink+=hist[i];if(i>background+85||i>130)bright+=hist[i]; }
        if(flat<count*.50||ink<count*.03||ink>count*.48||bright>count*.002)return null;
        return new JSONObject().put("text",lines.getJSONObject(0).getString("text")).put("bounds",new JSONArray(b.toString())).put("evidence","centered_muted_hint_with_add").put("background_gray",background).put("ink_pixels",ink).put("pixel_count",count);
    }
}
