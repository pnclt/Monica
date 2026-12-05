package com.monica.agent;

import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.os.*;
import org.json.*;
import org.opencv.android.Utils;
import org.opencv.core.*;
import org.opencv.imgproc.Imgproc;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.*;
import java.util.concurrent.*;

/** One serialized native vision worker; exact-pixel ROI cache, never cached page classifications. */
final class VisionWorker {
    private final AgentAccessibilityService service;
    private final ExecutorService executor=Executors.newSingleThreadExecutor();
    private AdaptiveMatcher matcher;
    private OcrEngine ocr;
    private File root;
    private final LinkedHashMap<String,String> cache=new LinkedHashMap<String,String>(16,.75f,true) {
        protected boolean removeEldestEntry(Map.Entry<String,String> e) { return size()>8; }
    };
    VisionWorker(AgentAccessibilityService service) { this.service=service; }
    void clearCache() { executor.execute(cache::clear); }
    void rulesJob(java.util.concurrent.Callable<JSONObject> work,PhoneController.Result<JSONObject> callback) {
        executor.execute(()->{try { JSONObject value=work.call();service.handler.post(()->callback.success(value)); }catch(Exception e) { service.handler.post(()->callback.failure(e.toString())); }});
    }
    JSONObject validateCandidate(String id,File dataset,java.util.function.BooleanSupplier live) throws Exception {
        initialize();PageRules store=new PageRules(service);JSONObject doc=store.verified(id),config=PageRules.read(new File(dataset,"dataset.json"));
        JSONArray results=new JSONArray(),cases=config.getJSONArray("cases");Set<String> positives=new HashSet<>(),negatives=new HashSet<>();boolean all=true;
        try(LearnedMatcher learned=new LearnedMatcher(store,id)) {
            for(int i=0;i<cases.length();i++) {
                if(!live.getAsBoolean())throw new IOException("Validation cancelled");JSONObject item=cases.getJSONObject(i);String name=item.getString("image");if(!name.matches("[A-Za-z0-9_.-]+\\.png"))throw new IOException("Invalid sample name");
                File file=new File(dataset,name);String sha=PageRules.hash(PageRules.bytes(file));if(sha.equals(doc.getJSONObject("request").getJSONObject("frame").getString("sha256"))) { results.put(Json.obj("case",item.getString("name"),"excluded","source_frame"));continue; }
                Bitmap bitmap=BitmapFactory.decodeFile(file.getPath());if(bitmap==null)throw new IOException("Invalid sample PNG");Mat rgba=new Mat(),bgr=new Mat();JSONObject match;
                try { Utils.bitmapToMat(bitmap,rgba);Imgproc.cvtColor(rgba,bgr,Imgproc.COLOR_RGBA2BGR);match=learned.classify(bgr); }finally { bitmap.recycle();rgba.release();bgr.release(); }
                boolean positive=item.getString("expected_page").equals(learned.proposal.getString("page_kind")),recognized=!"unknown".equals(match.getString("page")),ok=positive==recognized;all&=ok;
                (positive?positives:negatives).add(sha);results.put(Json.obj("case",item.getString("name"),"sha256",sha,"positive",positive,"passed",ok,"match",match));
            }
        }
        JSONObject checks=store.contractChecks(id);
        JSONObject result=Json.obj("candidate_id",id,"proposal_sha256",doc.getString("proposal_sha256"),"dataset_sha256",PageRules.hash(PageRules.bytes(new File(dataset,"dataset.json"))),"distinct_positive_frames",positives.size(),"distinct_negative_frames",negatives.size(),"contract_checks",checks,"passed",all&&positives.size()>=2&&negatives.size()>=3,"scope","on_phone_frozen_holdout_not_cross_device_certification","cases",results);
        if(!live.getAsBoolean())throw new IOException("Validation cancelled");PageRules.write(new File(store.directory(id),"validation.json"),result);return result;
    }
    void replay(File directory,PhoneController.Result<JSONObject> callback) {
        executor.execute(()->{
            try {
                cache.clear();JSONObject frameChecks=FrameContinuityCheck.run(service.getCacheDir());JSONObject config=new JSONObject(new String(java.nio.file.Files.readAllBytes(new File(directory,"dataset.json").toPath()),StandardCharsets.UTF_8));
                JSONArray cases=config.getJSONArray("cases"),results=new JSONArray();int correct=0;
                for(int i=0;i<cases.length();i++) {
                    JSONObject item=cases.getJSONObject(i);String name=item.getString("image");if(!name.matches("[A-Za-z0-9_.-]+\\.png"))throw new IOException("Invalid replay image name");
                    JSONObject state=analyzeFile(new File(directory,name),"com.tencent.mm",false,null);
                    boolean ok=item.getString("expected_page").equals(state.optString("page"));if(ok)correct++;
                    results.put(Json.obj("case",item.getString("name"),"expected_page",item.getString("expected_page"),"correct",ok,"state",state));
                }
                JSONObject result=Json.obj("source","on_phone_offline_replay","frame_continuity_checks",frameChecks,"correct",correct,"total",cases.length(),"cases",results);
                service.handler.post(()->callback.success(result));
            }catch(Exception e) { service.handler.post(()->callback.failure(e.toString())); }
        });
    }
    void analyze(PhoneController.Frame frame,boolean content,PhoneController.Result<JSONObject> callback) {
        analyze(frame,content,null,callback);
    }
    void analyze(PhoneController.Frame frame,boolean content,String expectedChat,PhoneController.Result<JSONObject> callback) {
        executor.execute(()->{
            try {
                JSONObject result=analyzeFile(frame.file,frame.packageName,content,expectedChat);result.put("frame_id",frame.id);
                service.handler.post(()->callback.success(result));
            } catch(Exception error) { service.handler.post(()->callback.failure("端侧视觉失败："+error.getClass().getSimpleName()+" "+error.getMessage())); }
        });
    }
    private void copyAssets(String path,File target) throws Exception {
        String[] names=service.getAssets().list(path);
        if(names!=null&&names.length>0) { if(!target.exists()&&!target.mkdirs())throw new IOException("Cannot create vision asset directory");for(String name:names)copyAssets(path+"/"+name,new File(target,name)); }
        else if(!target.isFile()) {
            File tmp=new File(target.getAbsolutePath()+".tmp");
            try(InputStream in=service.getAssets().open(path);OutputStream out=new FileOutputStream(tmp)) { byte[] b=new byte[65536];int n;while((n=in.read(b))!=-1)out.write(b,0,n); }
            if(!tmp.renameTo(target))throw new IOException("Cannot commit vision asset");
        }
    }
    private void initialize() throws Exception {
        if(matcher!=null)return;
        System.loadLibrary("opencv_java4");Core.setNumThreads(2);root=new File(service.getFilesDir(),"vision-pinned-v2");copyAssets("vision",root);
        JSONObject profiles=new JSONObject(new String(java.nio.file.Files.readAllBytes(new File(root,"profiles.json").toPath()),StandardCharsets.UTF_8));
        matcher=new AdaptiveMatcher(root,profiles.getJSONArray("profiles"));
    }
    private JSONObject read(Mat image,Rect roi,String label) throws Exception {
        long start=SystemClock.elapsedRealtimeNanos();Mat view=image.submat(roi),copy=view.clone();view.release();
        byte[] pixels=new byte[(int)(copy.total()*copy.channels())];copy.get(0,0,pixels);copy.release();
        MessageDigest digest=MessageDigest.getInstance("SHA-256");byte[] hash=digest.digest(pixels);
        String key=label+":"+roi.toString()+":"+android.util.Base64.encodeToString(hash,android.util.Base64.NO_WRAP);
        String previous=cache.get(key);JSONObject value;
        double init=0;
        if(previous!=null)value=new JSONObject(previous);
        else {
            long before=SystemClock.elapsedRealtimeNanos();if(ocr==null) { ocr=new OcrEngine(root);init=(SystemClock.elapsedRealtimeNanos()-before)/1e6; }
            value=ocr.read(image,roi);cache.put(key,value.toString());
        }
        if(previous!=null) { value.put("cached_source_inference_ms",value.optDouble("total_ms"));value.put("total_ms",0);value.put("detection_ms",0);value.put("recognition_ms",0); }
        value.put("cache_hit",previous!=null);value.put("stage_elapsed_ms",(SystemClock.elapsedRealtimeNanos()-start)/1e6);value.put("model_init_ms",init);value.put("roi",new JSONArray(new int[]{roi.x,roi.y,roi.x+roi.width,roi.y+roi.height}));
        return value;
    }
    private static Rect region(int w,int h,double x0,double y0,double x1,double y1) {
        int left=Math.max(0,Math.min(w-1,(int)Math.round(x0))),top=Math.max(0,Math.min(h-1,(int)Math.round(y0)));
        int right=Math.max(left+1,Math.min(w,(int)Math.round(x1))),bottom=Math.max(top+1,Math.min(h,(int)Math.round(y1)));
        return new Rect(left,top,right-left,bottom-top);
    }
    private Rect learnedRegion(JSONObject match,String purpose,Rect fallback) throws Exception {
        JSONObject regions=match.optJSONObject("regions");if(regions==null||!regions.has(purpose))return fallback;JSONArray b=regions.getJSONArray(purpose);return new Rect(b.getInt(0),b.getInt(1),b.getInt(2)-b.getInt(0),b.getInt(3)-b.getInt(1));
    }
    private JSONObject composerAnchors(JSONObject match) throws Exception {
        JSONObject anchors=match.optJSONObject("anchors");if(anchors==null)return null;if(anchors.has("voice")&&anchors.has("emoji"))return anchors;
        Iterator<String> keys=anchors.keys();while(keys.hasNext()) { JSONObject value=anchors.optJSONObject(keys.next());if(value!=null&&value.has("voice")&&value.has("emoji")&&value.getJSONObject("voice").optDouble("score",1)>=.85&&value.getJSONObject("emoji").optDouble("score",1)>=.85)return value; }return null;
    }
    private JSONObject classify(Mat bgr) throws Exception {
        PageRules store=new PageRules(service);JSONObject active=store.manifest().getJSONObject("active"),selected=null;int matches=0;JSONArray evaluated=new JSONArray();
        Iterator<String> keys=active.keys();String version=service.getPackageManager().getPackageInfo("com.tencent.mm",0).versionName;
        while(keys.hasNext()) {
            String id=active.getString(keys.next());JSONObject doc=store.verified(id),env=doc.getJSONObject("request").getJSONObject("environment");
            if(!version.equals(env.getString("app_version"))||!env.getString("orientation").equals(bgr.rows()>=bgr.cols()?"portrait":"landscape"))continue;
            try(LearnedMatcher learned=new LearnedMatcher(store,id)) { JSONObject result=learned.classify(bgr);evaluated.put(result);if(!"unknown".equals(result.getString("page"))) { selected=result;matches++; } }
        }
        if(matches==1)return selected;
        if(matches>1)return Json.obj("page","unknown","anchors",new JSONObject(),"reason","ambiguous_learned_rules","learned_evaluations",evaluated);
        if(service.getSharedPreferences("rules",0).getBoolean("learned_only",false))return Json.obj("page","unknown","anchors",new JSONObject(),"reason","no_matching_published_rule","learned_evaluations",evaluated,"source","learned_only");
        JSONObject frozen=matcher.classify(bgr);frozen.put("source","frozen_rules");return frozen;
    }
    private JSONObject analyzeFile(File file,String pkg,boolean content,String expectedChat) throws Exception {
        long start=SystemClock.elapsedRealtimeNanos();JSONObject result=Json.obj("schema_version",1,"profile_version",3,"source","opencv_ppocrv4_cpu","page","unknown","trustworthy",false);
        if(!"com.tencent.mm".equals(pkg))return result.put("reason","package_not_supported");
        long before=SystemClock.elapsedRealtimeNanos();initialize();result.put("cv_init_ms",(SystemClock.elapsedRealtimeNanos()-before)/1e6);
        before=SystemClock.elapsedRealtimeNanos();Bitmap bitmap=BitmapFactory.decodeFile(file.getAbsolutePath());if(bitmap==null)throw new IOException("Cannot decode native frame");
        Mat rgba=new Mat(),bgr=new Mat();
        try {
            Utils.bitmapToMat(bitmap,rgba);Imgproc.cvtColor(rgba,bgr,Imgproc.COLOR_RGBA2BGR);rgba.release();bitmap.recycle();
            result.put("decode_convert_ms",(SystemClock.elapsedRealtimeNanos()-before)/1e6);int w=bgr.cols(),h=bgr.rows();
            before=SystemClock.elapsedRealtimeNanos();JSONObject match=classify(bgr);result.put("cv_ms",(SystemClock.elapsedRealtimeNanos()-before)/1e6);
            String page=match.getString("page");result.put("ocr_regions",new JSONArray());JSONObject composer=null,composerRead=null;JSONObject composerIcons=composerAnchors(match);
            if(composerIcons!=null&&("wechat.chat".equals(page)||match.optBoolean("chat_composer_candidate"))&&(content||match.optBoolean("chat_composer_candidate"))) {
                JSONArray voice=composerIcons.getJSONObject("voice").getJSONArray("bounds"),emoji=composerIcons.getJSONObject("emoji").getJSONArray("bounds");
                double top=Math.min(voice.getDouble(1),emoji.getDouble(1))-h*.012,bottom=Math.max(voice.getDouble(3),emoji.getDouble(3))+h*.012;
                composerRead=read(bgr,region(w,h,voice.getDouble(2),top,w,bottom),"chat_composer");JSONArray composerLines=composerRead.getJSONArray("lines");byte[] composerPixels=null;if(content&&WechatComposer.needsPlaceholderEvidence(composerLines)) { composerPixels=new byte[(int)(bgr.total()*bgr.channels())];bgr.get(0,0,composerPixels); }composer=WechatComposer.extract(composerLines,voice,emoji,content,composerIcons,composerPixels,w,h);
                if(match.optBoolean("chat_composer_candidate")&&!composer.isNull("send_button")) { page="wechat.chat";match.put("page",page);match.put("composer_action_source","ocr_send_button"); }
            }
            result.put("page",page);result.put("match",match);
            JSONArray regions=result.getJSONArray("ocr_regions");
            if(composerRead!=null) { if(content)regions.put(composerRead);else { JSONObject redacted=new JSONObject(composerRead.toString());JSONArray labels=new JSONArray();if(composer!=null&&!composer.isNull("send_button"))labels.put(composer.getJSONObject("send_button"));redacted.put("lines",labels);redacted.put("line_count",labels.length());redacted.put("content_redacted",true);regions.put(redacted); } }
            if("wechat.home".equals(page)) {
                if(content) {
                    JSONObject names=read(bgr,learnedRegion(match,"conversation_list",region(w,h,w*.16,h*.108,w*.78,h*.907)),"home_list");regions.put(names);result.put("visible_text_lines",names.getJSONArray("lines"));
                }
                result.put("trustworthy",!content||result.optJSONArray("visible_text_lines").length()>0);
            } else if("wechat.chat".equals(page)) {
                if(composer!=null)result.put("composer",composer);
                JSONObject header=read(bgr,learnedRegion(match,"conversation_title",region(w,h,w*.09,h*.0533,w*.88,h*.1075)),"chat_title");regions.put(header);
                String title="";double confidence=0;JSONArray lines=header.getJSONArray("lines");
                int candidates=0;
                for(int i=0;i<lines.length();i++) {
                    JSONObject line=lines.getJSONObject(i);JSONArray box=line.getJSONArray("bounds");double center=(box.getDouble(0)+box.getDouble(2))/2;
                    // WeChat may show an unread-count badge beside Back; it is not the chat title.
                    if(center>w*.25&&center<w*.75) { candidates++;title=line.getString("text");confidence=line.getDouble("confidence"); }
                }
                if(candidates!=1) { title="";confidence=0; }
                result.put("chat_title",title);result.put("title_confidence",confidence);result.put("trustworthy",!title.isEmpty()&&confidence>=.8);
                if(content&&(expectedChat==null||WechatReadOperation.normalized(expectedChat).equals(WechatReadOperation.normalized(title)))) {
                    double inputY=h*.9;
                    JSONObject all=match.getJSONObject("anchors");Iterator<String> p=all.keys();while(p.hasNext()) {
                        JSONObject anchors=all.getJSONObject(p.next());if(anchors.has("voice")&&anchors.getJSONObject("voice").has("bounds"))inputY=anchors.getJSONObject("voice").getJSONArray("bounds").getDouble(1);
                    }
                    JSONObject messages=read(bgr,learnedRegion(match,"visible_messages",region(w,h,w*.02,h*.108,w*.98,inputY-h*.008)),"chat_visible");regions.put(messages);result.put("visible_text_lines",messages.getJSONArray("lines"));
                    JSONArray roi=messages.getJSONArray("roi");int[] contentBox={roi.getInt(0),roi.getInt(1),roi.getInt(2),Math.min(roi.getInt(3),(int)Math.floor(inputY-h*.008))};byte[] pixels=new byte[(int)(bgr.total()*bgr.channels())];bgr.get(0,0,pixels);result.put("outgoing_messages",WechatBubbleEvidence.outgoing(pixels,w,h,messages.getJSONArray("lines"),contentBox));
                    result.put("reading_scope","visible_horizontal_text_only_not_full_history");
                }
            }
            int hits=0,calls=0;for(int i=0;i<regions.length();i++)if(regions.getJSONObject(i).getBoolean("cache_hit"))hits++;else calls++;
            result.put("ocr_runs",calls);result.put("ocr_cache_hits",hits);result.put("elapsed_ms",(SystemClock.elapsedRealtimeNanos()-start)/1e6);
            Debug.MemoryInfo memory=new Debug.MemoryInfo();Debug.getMemoryInfo(memory);result.put("pss_kb",memory.getTotalPss());return result;
        } finally { if(!bitmap.isRecycled())bitmap.recycle();rgba.release();bgr.release(); }
    }
    void close() {
        executor.execute(()->{try { if(ocr!=null)ocr.close();if(matcher!=null)matcher.close();cache.clear(); }catch(Exception ignored) { }});executor.shutdown();
    }
}
