package com.monica.agent;
import org.json.*;
import java.nio.file.*;
import java.security.*;
import java.awt.image.BufferedImage;
import javax.imageio.ImageIO;
import java.util.*;

/** Real private PNG + real matched OCR, with counts only. Never prints or republishes chat text. */
public final class WechatBubbleEvidenceCheck {
    static void check(boolean value,String message) { if(!value)throw new AssertionError(message); }
    static JSONObject read(Path p) throws Exception { return RelayJson.parse(new String(Files.readAllBytes(p),java.nio.charset.StandardCharsets.UTF_8)); }
    static byte[] pixels(BufferedImage im) { int w=im.getWidth(),h=im.getHeight();byte[] bgr=new byte[w*h*3];for(int y=0;y<h;y++)for(int x=0;x<w;x++) { int rgb=im.getRGB(x,y),p=(y*w+x)*3;bgr[p]=(byte)rgb;bgr[p+1]=(byte)(rgb>>8);bgr[p+2]=(byte)(rgb>>16); }return bgr; }
    public static void main(String[] args) throws Exception {
        Path folder=Paths.get(args[0]);JSONObject receipt=read(folder.resolve("cf9eb395-5c6a-41ef-88cf-56cbc0d3f4be.json")).getJSONObject("receipt");JSONObject result=receipt.getJSONObject("result"),perception=result.getJSONObject("perception");Path png=folder.resolve("before-back.png");
        check(ProductCrypto.hash(Files.readAllBytes(png)).equals(result.getJSONObject("frame").getString("sha256")),"Real OCR/PNG hash mismatch");BufferedImage im=ImageIO.read(png.toFile());byte[] bgr=pixels(im);JSONArray lines=perception.getJSONArray("visible_text_lines");int[] roi={0,222,1080,2220};
        JSONArray outgoing=WechatBubbleEvidence.outgoing(bgr,im.getWidth(),im.getHeight(),lines,roi);check(outgoing.length()==4,"Real inspected four green bubbles not recovered conservatively");
        JSONArray incoming=new JSONArray();for(int index:new int[]{0,1,6,7,23})incoming.put(new JSONObject(lines.getJSONObject(index).toString()));JSONArray negative=WechatBubbleEvidence.outgoing(bgr,im.getWidth(),im.getHeight(),incoming,roi);check(negative.length()==0,"Real incoming/header/link OCR classified outgoing");
        JSONArray repeated=new JSONArray();for(int i=0;i<incoming.length();i++) { JSONObject line=new JSONObject(incoming.getJSONObject(i).toString());line.put("text",outgoing.getJSONObject(0).getString("text"));repeated.put(line); }check(WechatBubbleEvidence.outgoing(bgr,im.getWidth(),im.getHeight(),repeated,roi).length()==0,"Repeated text content over real gray incoming bounds bypassed evidence");
        JSONObject homeResult=read(folder.resolve("729b34af-249c-4148-a821-ae63f99e09f2.json")).getJSONObject("receipt").getJSONObject("result");Path home=folder.resolve("before.png");check(ProductCrypto.hash(Files.readAllBytes(home)).equals(homeResult.getJSONObject("frame").getString("sha256")),"Home real OCR/PNG mismatch");BufferedImage homeImage=ImageIO.read(home.toFile());JSONArray homeOut=WechatBubbleEvidence.outgoing(pixels(homeImage),homeImage.getWidth(),homeImage.getHeight(),homeResult.getJSONObject("perception").getJSONArray("visible_text_lines"),roi);check(homeOut.length()==0,"Real non-chat home avatars/icons classified outgoing");
        byte[] unsupported=bgr.clone();for(int y=roi[1];y<roi[3];y++) { int p=(y*im.getWidth()+(int)(im.getWidth()*.01))*3;unsupported[p]=(byte)240;unsupported[p+1]=(byte)240;unsupported[p+2]=(byte)240; }check(WechatBubbleEvidence.outgoing(unsupported,im.getWidth(),im.getHeight(),lines,roi).length()==0,"Unsupported light background promoted to proven outgoing");
        for(int i=0;i<outgoing.length();i++) { JSONObject message=outgoing.getJSONObject(i);check("green_bubble".equals(message.getString("evidence"))&&"outgoing".equals(message.getString("direction")),"Evidence shape invalid");check(message.getJSONObject("visual_evidence").getInt("minimum_patches_per_line")==7,"Multiple background patch proof absent"); }
        JSONObject summary=new JSONObject().put("fixture_sha256",ProductCrypto.hash(Files.readAllBytes(png))).put("real_green_messages",outgoing.length()).put("real_incoming_line_count",incoming.length()).put("real_incoming_outgoing_count",negative.length()).put("same_text_gray_bounds_outgoing_count",0).put("real_home_outgoing_count",homeOut.length()).put("unsupported_theme_outgoing_count",0).put("scope","visible direction only; not delivery or post-send novelty");
        Files.write(Paths.get(args[1]),summary.toString(2).getBytes(java.nio.charset.StandardCharsets.UTF_8));System.out.println("Real bubble checks passed: positive="+outgoing.length()+", incoming-negative="+negative.length()+", same-text-gray-negative=0, non-chat-negative="+homeOut.length()+", unsupported-theme=unknown; no text printed");
    }
}
