package com.monica.agent;

import android.content.Context;
import android.graphics.*;
import org.json.*;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.*;

/** Private, immutable candidate packs. Only validated packs can enter the atomic active manifest. */
final class PageRules {
    final File root;
    final Context context;
    PageRules(Context context) { this.context=context;root=new File(context.getFilesDir(),"page-rules-v1");if(!root.isDirectory()&&!root.mkdirs())throw new IllegalStateException("Cannot create rule store"); }
    static byte[] bytes(File file) throws Exception { if(file.length()>32*1024*1024)throw new IOException("File too large");return java.nio.file.Files.readAllBytes(file.toPath()); }
    static JSONObject read(File file) throws Exception { return new JSONObject(new String(bytes(file),StandardCharsets.UTF_8)); }
    static String hash(byte[] bytes) throws Exception { StringBuilder out=new StringBuilder();for(byte b:MessageDigest.getInstance("SHA-256").digest(bytes))out.append(String.format("%02x",b));return out.toString(); }
    static void write(File file,byte[] bytes) throws Exception { File tmp=new File(file.getPath()+".tmp");try(FileOutputStream out=new FileOutputStream(tmp)) { out.write(bytes);out.getFD().sync(); }if(!tmp.renameTo(file))throw new IOException("Cannot atomically commit rule data"); }
    static void write(File file,JSONObject json) throws Exception { write(file,json.toString(2).getBytes(StandardCharsets.UTF_8)); }
    String asset(String name) throws Exception { try(InputStream in=context.getAssets().open("learning/"+name);ByteArrayOutputStream out=new ByteArrayOutputStream()) { byte[] b=new byte[4096];int n;while((n=in.read(b))!=-1)out.write(b,0,n);return new String(out.toByteArray(),StandardCharsets.UTF_8); } }
    static JSONObject identity(PhoneController.Frame frame) { return Json.obj("frame_id",frame.id,"sha256",frame.sha256,"width",frame.bitmap.getWidth(),"height",frame.bitmap.getHeight()); }
    JSONObject request(PhoneController.Frame frame) throws Exception { return Json.obj("request_id",UUID.randomUUID().toString(),"frame",identity(frame),"environment",Json.obj("package",frame.packageName,"app_version",context.getPackageManager().getPackageInfo(frame.packageName,0).versionName,"orientation",frame.bitmap.getHeight()>=frame.bitmap.getWidth()?"portrait":"landscape")); }
    String prompt(JSONObject request) throws Exception { return asset("page-learning-v1.txt")+"\nREQUEST_CONTEXT\n"+request+"\nRESPONSE_SCHEMA\n"+asset("page-proposal-v1.json"); }
    static Rect box(JSONArray a,int w,int h) throws Exception {
        double x=a.getDouble(0),y=a.getDouble(1),r=a.getDouble(2),b=a.getDouble(3);
        if(!(0<=x&&x<r&&r<=1&&0<=y&&y<b&&b<=1))throw new IllegalArgumentException("Invalid ordered crop");
        return new Rect((int)Math.floor(x*w),(int)Math.floor(y*h),(int)Math.ceil(r*w),(int)Math.ceil(b*h));
    }
    void validate(JSONObject proposal,JSONObject request,Bitmap source) throws Exception {
        if(proposal.toString().length()>128*1024)throw new IllegalArgumentException("Proposal too large");new RuleSchema(new JSONObject(asset("page-proposal-v1.json"))).check(proposal);
        JSONObject identity=request.getJSONObject("frame"),echo=proposal.getJSONObject("frame");
        for(String key:new String[]{"frame_id","sha256","width","height"})if(!identity.get(key).equals(echo.get(key)))throw new IllegalArgumentException("Proposal frame mismatch");
        if(!request.getString("request_id").equals(proposal.getString("request_id")))throw new IllegalArgumentException("Proposal request mismatch");
        if(!"com.tencent.mm".equals(request.getJSONObject("environment").getString("package")))throw new IllegalArgumentException("Only WeChat rules supported");
        if(!"candidate".equals(proposal.getString("outcome")))return;
        int w=source.getWidth(),h=source.getHeight();Map<String,Rect> boxes=new HashMap<>();Map<String,String> deps=new HashMap<>();Set<String> roles=new HashSet<>();
        JSONArray anchors=proposal.getJSONArray("anchors"),dynamic=proposal.getJSONArray("dynamic_regions");
        for(int i=0;i<anchors.length();i++) {
            JSONObject a=anchors.getJSONObject(i);String id=a.getString("id");if("viewport".equals(id)||boxes.containsKey(id))throw new IllegalArgumentException("Duplicate anchor");
            Rect crop=box(a.getJSONArray("crop_xyxy_norm"),w,h);double area=crop.width()*(double)crop.height();
            if(Math.min(crop.width(),crop.height())<8||area>w*(double)h*.08)throw new IllegalArgumentException("Invalid icon dimensions");
            for(int j=0;j<dynamic.length();j++) { Rect other=box(dynamic.getJSONObject(j).getJSONArray("box_xyxy_norm"),w,h),overlap=new Rect(crop);if(overlap.intersect(other)&&overlap.width()*(double)overlap.height()>area*.1)throw new IllegalArgumentException("Icon overlaps dynamic content"); }
            boxes.put(id,crop);deps.put(id,a.getJSONObject("search").optString("relative_to",null));if(a.getBoolean("required"))roles.add(a.getString("role"));
            // Blank crops cannot be useful templates, even if the model declares otherwise.
            int[] px=new int[crop.width()*crop.height()];source.getPixels(px,0,crop.width(),crop.left,crop.top,crop.width(),crop.height());double sum=0,sq=0;
            for(int p:px) { double g=(Color.red(p)*.299+Color.green(p)*.587+Color.blue(p)*.114);sum+=g;sq+=g*g; }if(sq/px.length-Math.pow(sum/px.length,2)<16)throw new IllegalArgumentException("Flat template");
        }
        List<String> required="wechat.chat".equals(proposal.getString("page_kind"))?Arrays.asList("back","more","input_mode","emoji","add"):Arrays.asList("search","add","selected_tab");
        if(!roles.containsAll(required))throw new IllegalArgumentException("Missing required page roles");
        for(String id:deps.keySet()) { Set<String> visited=new HashSet<>();String node=id;while(node!=null) { if(!deps.containsKey(node)||!visited.add(node))throw new IllegalArgumentException("Invalid/cyclic dependency");node=deps.get(node); } }
        JSONArray relations=proposal.getJSONArray("relations");if(!LearnedMatcher.relations(relations,boxes))throw new IllegalArgumentException("Source contradicts relations");
        Set<String> regionIds=new HashSet<>();JSONArray regions=proposal.getJSONArray("regions");boxes.put("viewport",new Rect(0,0,w,h));
        for(int i=0;i<regions.length();i++) { JSONObject region=regions.getJSONObject(i);if(!regionIds.add(region.getString("id")))throw new IllegalArgumentException("Duplicate region");LearnedMatcher.region(region.getJSONObject("bounds"),boxes); }
    }
    String save(JSONObject proposal,JSONObject request,File source,ModelConfig config) throws Exception {
        String id=UUID.randomUUID().toString();File directory=directory(id);if(!directory.mkdir())throw new IOException("Cannot create candidate");
        byte[] png=bytes(source);if(!hash(png).equals(request.getJSONObject("frame").getString("sha256")))throw new IOException("Source changed");
        Bitmap bitmap=BitmapFactory.decodeByteArray(png,0,png.length);if(bitmap==null)throw new IOException("Invalid source PNG");
        try {
            validate(proposal,request,bitmap);if(!"candidate".equals(proposal.getString("outcome")))throw new IllegalArgumentException("Unknown is not a candidate");
            JSONArray anchors=proposal.getJSONArray("anchors");JSONObject hashes=new JSONObject();
            for(int i=0;i<anchors.length();i++) {
                JSONObject a=anchors.getJSONObject(i);Rect b=box(a.getJSONArray("crop_xyxy_norm"),bitmap.getWidth(),bitmap.getHeight());Bitmap patch=Bitmap.createBitmap(bitmap,b.left,b.top,b.width(),b.height());
                ByteArrayOutputStream out=new ByteArrayOutputStream();patch.compress(Bitmap.CompressFormat.PNG,100,out);patch.recycle();byte[] crop=out.toByteArray();write(new File(directory,a.getString("id")+".png"),crop);hashes.put(a.getString("id"),hash(crop));
            }
            write(new File(directory,"source.png"),png);write(new File(directory,"proposal.json"),proposal);
            write(new File(directory,"candidate.json"),Json.obj("id",id,"status","candidate","created_ms",System.currentTimeMillis(),"proposal_sha256",hash(bytes(new File(directory,"proposal.json"))),"request",request,"crop_sha256",hashes,"provenance",Json.obj("origin","model_api","model",config.model,"prompt_version","page-learning-v1")));
        }finally { bitmap.recycle(); }
        context.getSharedPreferences("rules",0).edit().putString("last_candidate",id).commit();return id;
    }
    File directory(String id) { if(!id.matches("[a-f0-9-]{36}"))throw new IllegalArgumentException("Invalid candidate ID");return new File(root,id); }
    JSONObject verified(String id) throws Exception {
        File dir=directory(id);JSONObject doc=read(new File(dir,"candidate.json"));if(!doc.getString("proposal_sha256").equals(hash(bytes(new File(dir,"proposal.json")))))throw new IOException("Proposal integrity failure");
        JSONObject hashes=doc.getJSONObject("crop_sha256");Iterator<String> names=hashes.keys();while(names.hasNext()) { String name=names.next();if(!name.matches("[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}"))throw new IOException("Invalid crop name");if(!hashes.getString(name).equals(hash(bytes(new File(dir,name+".png")))))throw new IOException("Crop integrity failure"); }
        return doc;
    }
    JSONObject manifest() throws Exception { File file=new File(root,"active.json");return file.isFile()?read(file):Json.obj("generation",0,"active",new JSONObject(),"history",new JSONArray()); }
    void publish(String id) throws Exception {
        if(!new File(directory(id),"validation.json").isFile())throw new IllegalStateException("候选尚未通过独立样本验证，禁止发布");
        JSONObject doc=verified(id),validation=read(new File(directory(id),"validation.json"));
        if(!validation.getBoolean("passed")||!doc.getString("proposal_sha256").equals(validation.getString("proposal_sha256")))throw new IllegalStateException("Candidate has not passed independent validation");
        JSONObject p=read(new File(directory(id),"proposal.json")),m=manifest();String key=p.getString("page_kind")+":"+p.getJSONObject("variant").getString("theme")+":"+p.getJSONObject("variant").getString("input_mode");
        m.getJSONArray("history").put(new JSONObject(m.getJSONObject("active").toString()));m.getJSONObject("active").put(key,id);m.put("generation",m.getInt("generation")+1);write(new File(root,"active.json"),m);
    }
    void rollback() throws Exception { JSONObject m=manifest();JSONArray history=m.getJSONArray("history");if(history.length()==0)throw new IllegalStateException("No prior release");m.put("active",history.getJSONObject(history.length()-1));history.remove(history.length()-1);m.put("generation",m.getInt("generation")+1);write(new File(root,"active.json"),m); }
    JSONObject contractChecks(String id) throws Exception {
        JSONObject doc=verified(id),p=read(new File(directory(id),"proposal.json"));Bitmap source=BitmapFactory.decodeFile(new File(directory(id),"source.png").getPath());JSONArray results=new JSONArray();
        String[] cases={"wrong_frame","wrong_request","extra_code","missing_required_role","reversed_crop","cyclic_reference","unknown_relation_reference","dynamic_overlap","wrong_variant","wrong_region_reference"};
        try {
            validate(p,doc.getJSONObject("request"),source);
            for(String name:cases) {
                JSONObject bad=new JSONObject(p.toString()),a=bad.getJSONArray("anchors").getJSONObject(0);
                switch(name) {
                    case "wrong_frame":bad.getJSONObject("frame").put("sha256",String.join("",Collections.nCopies(64,"0")));break;
                    case "wrong_request":bad.put("request_id","other-request");break;
                    case "extra_code":bad.put("code","arbitrary expression");break;
                    case "missing_required_role":for(int i=0;i<bad.getJSONArray("anchors").length();i++)bad.getJSONArray("anchors").getJSONObject(i).put("required",false);break;
                    case "reversed_crop":a.put("crop_xyxy_norm",new JSONArray(new double[]{.8,.1,.2,.2}));break;
                    case "cyclic_reference":a.getJSONObject("search").put("relative_to",a.getString("id"));break;
                    case "unknown_relation_reference":bad.getJSONArray("relations").getJSONObject(0).getJSONArray("anchors").put(0,"missing");break;
                    case "dynamic_overlap":bad.getJSONArray("dynamic_regions").put(Json.obj("box_xyxy_norm",a.getJSONArray("crop_xyxy_norm"),"reason","badge"));break;
                    case "wrong_variant":bad.getJSONObject("variant").put("theme","executable");break;
                    case "wrong_region_reference":bad.getJSONArray("regions").put(Json.obj("id","invalid_region","purpose","visible_messages","bounds",Json.obj("left",Json.obj("ref","missing","edge","left"),"right",Json.obj("ref","viewport","edge","right"),"top",Json.obj("ref","viewport","edge","top"),"bottom",Json.obj("ref","viewport","edge","bottom"))));break;
                }
                boolean rejected=false;try { validate(bad,doc.getJSONObject("request"),source); }catch(Exception expected) { rejected=true; }
                results.put(Json.obj("case",name,"rejected",rejected));if(!rejected)throw new IllegalStateException("Invalid proposal accepted: "+name);
            }
            return Json.obj("passed",true,"valid_candidate_accepted",true,"cases",results);
        }finally { source.recycle(); }
    }
}
