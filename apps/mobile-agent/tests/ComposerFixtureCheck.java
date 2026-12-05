package com.monica.agent;
import org.json.*;
import javax.imageio.ImageIO;
import java.awt.image.BufferedImage;
import java.nio.file.*;
import java.security.MessageDigest;

/** Private real PNG + hash-bound native OCR positive; adversarial same-text drafts are synthetic negatives. */
public final class ComposerFixtureCheck {
    static int checks;
    static void check(boolean ok,String message) { checks++;if(!ok)throw new AssertionError(message); }
    static JSONObject perception(Object value) {
        if(value instanceof JSONObject) { JSONObject o=(JSONObject)value;if(o.has("composer")&&o.has("match"))return o;for(String key:o.keySet()) { JSONObject found=perception(o.get(key));if(found!=null)return found; } }
        else if(value instanceof JSONArray)for(Object item:(JSONArray)value) { JSONObject found=perception(item);if(found!=null)return found; }
        return null;
    }
    static boolean binds(Object value,String sha) { if(value instanceof JSONObject) { JSONObject o=(JSONObject)value;if(sha.equals(o.optString("sha256")))return true;for(String key:o.keySet())if(binds(o.get(key),sha))return true; }else if(value instanceof JSONArray)for(Object item:(JSONArray)value)if(binds(item,sha))return true;return false; }
    public static void main(String[] args) throws Exception {
        Path image=Paths.get(args[0]),receipt=Paths.get(args[1]);byte[] png=Files.readAllBytes(image);StringBuilder sha=new StringBuilder();for(byte b:MessageDigest.getInstance("SHA-256").digest(png))sha.append(String.format("%02x",b));
        JSONObject raw=new JSONObject(new String(Files.readAllBytes(receipt),java.nio.charset.StandardCharsets.UTF_8).replace("\ufeff",""));check(binds(raw,sha.toString()),"PNG not bound to actual OCR receipt");JSONObject p=perception(raw);check(p!=null&&p.getBoolean("trustworthy")&&"wechat.chat".equals(p.getString("page")),"Fixture is not native verified chat");
        JSONObject anchors=p.getJSONObject("match").getJSONObject("anchors");if(!anchors.has("voice"))for(String key:anchors.keySet()) { JSONObject a=anchors.optJSONObject(key);if(a!=null&&a.has("voice")&&a.has("emoji")) { anchors=a;break; } }
        JSONArray voice=anchors.getJSONObject("voice").getJSONArray("bounds"),emoji=anchors.getJSONObject("emoji").getJSONArray("bounds"),lines=p.getJSONObject("composer").getJSONArray("text_lines");String original=lines.getJSONObject(0).getString("text");
        BufferedImage bitmap=ImageIO.read(image.toFile());int w=bitmap.getWidth(),h=bitmap.getHeight();byte[] bgr=new byte[w*h*3];for(int y=0;y<h;y++)for(int x=0;x<w;x++) { int rgb=bitmap.getRGB(x,y),n=(y*w+x)*3;bgr[n]=(byte)rgb;bgr[n+1]=(byte)(rgb>>8);bgr[n+2]=(byte)(rgb>>16); }
        JSONObject positive=WechatComposer.extract(lines,voice,emoji,true,anchors,bgr,w,h);check(positive.getString("text").isEmpty()&&positive.has("placeholder"),"Real centered muted placeholder still treated as draft");
        JSONArray withSend=new JSONArray(lines.toString());withSend.put(new JSONObject().put("text","发送").put("confidence",.99).put("bounds",anchors.getJSONObject("add").getJSONArray("bounds")));check(original.equals(WechatComposer.extract(withSend,voice,emoji,true,anchors,bgr,w,h).getString("text")),"Same-text draft with Send was removed");
        byte[] bright=bgr.clone();JSONArray box=lines.getJSONObject(0).getJSONArray("bounds");for(int y=box.getInt(1);y<box.getInt(3);y++)for(int x=box.getInt(0);x<box.getInt(2);x++) { int n=(y*w+x)*3;if((bright[n]&255)>60)bright[n]=bright[n+1]=bright[n+2]=(byte)210; }
        check(original.equals(WechatComposer.extract(lines,voice,emoji,true,anchors,bright,w,h).getString("text")),"Same-text bright draft was removed");
        JSONArray shifted=new JSONArray(lines.toString());JSONArray bounds=shifted.getJSONObject(0).getJSONArray("bounds");int width=bounds.getInt(2)-bounds.getInt(0),left=voice.getInt(2)+20;bounds.put(0,left).put(2,left+width);check(original.equals(WechatComposer.extract(shifted,voice,emoji,true,anchors,bgr,w,h).getString("text")),"Same-text left-aligned draft was removed");
        JSONObject weak=new JSONObject(anchors.toString());weak.getJSONObject("add").put("score",.7);check(original.equals(WechatComposer.extract(lines,voice,emoji,true,weak,bgr,w,h).getString("text")),"Missing add evidence authorized hint removal");
        check(original.equals(WechatComposer.extract(lines,voice,emoji,true,anchors,null,w,h).getString("text")),"OCR text alone removed a draft");check(WechatComposer.extract(lines,voice,emoji,false,anchors,bgr,w,h).isNull("text"),"Hint evidence leaked text without content permission");
        JSONArray extended=new JSONArray(lines.toString());extended.getJSONObject(0).put("text",original+" test");check((original+" test").equals(WechatComposer.extract(extended,voice,emoji,true,anchors,bgr,w,h).getString("text")),"Containing the hint caused global draft deletion");
        System.out.println("Composer fixture checks passed: "+checks+"; real placeholder positive=1; same-text/adversarial negatives=6; no chat text printed. Negatives are constructed, not a claimed real typed-draft capture.");
    }
}
