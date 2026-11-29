package com.monica.agent;

import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import org.json.*;
import org.opencv.android.Utils;
import org.opencv.core.*;
import org.opencv.imgproc.Imgproc;
import java.io.*;
import java.util.*;

/** Executes a declarative proposal. No model-supplied code, paths, thresholds or coordinates for actions. */
final class LearnedMatcher implements AutoCloseable {
    final JSONObject proposal;
    final String id;
    private final Map<String,Mat> templates=new HashMap<>();
    private final int referenceWidth;
    LearnedMatcher(PageRules store,String id) throws Exception {
        this.id=id;JSONObject doc=store.verified(id);File dir=store.directory(id);proposal=PageRules.read(new File(dir,"proposal.json"));referenceWidth=doc.getJSONObject("request").getJSONObject("frame").getInt("width");
        try {
            JSONArray anchors=proposal.getJSONArray("anchors");for(int i=0;i<anchors.length();i++) {
                String name=anchors.getJSONObject(i).getString("id");Bitmap bitmap=BitmapFactory.decodeFile(new File(dir,name+".png").getPath());if(bitmap==null)throw new IOException("Missing learned icon");
                Mat rgba=new Mat(),gray=new Mat();try { Utils.bitmapToMat(bitmap,rgba);Imgproc.cvtColor(rgba,gray,Imgproc.COLOR_RGBA2GRAY);templates.put(name,gray); }finally { bitmap.recycle();rgba.release(); }
            }
        }catch(Exception e) { close();throw e; }
    }
    static boolean relations(JSONArray relations,Map<String,android.graphics.Rect> positions) throws Exception {
        for(int i=0;i<relations.length();i++) {
            JSONObject relation=relations.getJSONObject(i);JSONArray ids=relation.getJSONArray("anchors");String op=relation.getString("op");
            if(!"same_row".equals(op)&&ids.length()!=2)return false;
            double min=Double.MAX_VALUE,max=-1,tolerance=0;android.graphics.Rect first=null;
            for(int j=0;j<ids.length();j++) {
                android.graphics.Rect p=positions.get(ids.getString(j));if(p==null)return false;
                min=Math.min(min,p.exactCenterY());max=Math.max(max,p.exactCenterY());tolerance=Math.max(tolerance,p.height()*.75);
                if(j==0)first=p;else if("left_of".equals(op)&&first.exactCenterX()>=p.exactCenterX()||"above".equals(op)&&first.exactCenterY()>=p.exactCenterY())return false;
            }
            if("same_row".equals(op)&&max-min>tolerance)return false;
        }return true;
    }
    static android.graphics.Rect region(JSONObject bounds,Map<String,android.graphics.Rect> positions) throws Exception {
        int[] edges=new int[4];String[] keys={"left","top","right","bottom"};
        for(int i=0;i<4;i++) { JSONObject edge=bounds.getJSONObject(keys[i]);android.graphics.Rect p=positions.get(edge.getString("ref"));if(p==null)throw new IllegalArgumentException("Missing region reference");switch(edge.getString("edge")) { case "left":edges[i]=p.left;break;case "top":edges[i]=p.top;break;case "right":edges[i]=p.right;break;case "bottom":edges[i]=p.bottom;break;default:throw new IllegalArgumentException("Invalid edge"); } }
        if(edges[0]>=edges[2]||edges[1]>=edges[3])throw new IllegalArgumentException("Empty region");return new android.graphics.Rect(edges[0],edges[1],edges[2],edges[3]);
    }
    private static Rect scope(String name,int w,int h) {
        double[] b;
        switch(name) {
            case "header_left":b=new double[]{0,.035,.3,.16};break;
            case "header_right":b=new double[]{.68,.035,1,.16};break;
            case "header":b=new double[]{0,.035,1,.16};break;
            case "composer":b=new double[]{0,.38,1,.98};break;
            case "bottom_navigation":b=new double[]{0,.82,1,.98};break;
            case "app_viewport":b=new double[]{0,.035,1,.98};break;
            default:throw new IllegalArgumentException("Invalid search scope");
        }
        return new Rect((int)(b[0]*w),(int)(b[1]*h),(int)((b[2]-b[0])*w),(int)((b[3]-b[1])*h));
    }
    JSONObject classify(Mat bgr) throws Exception {
        Mat gray=new Mat();Imgproc.cvtColor(bgr,gray,Imgproc.COLOR_BGR2GRAY);
        Map<String,android.graphics.Rect> positions=new HashMap<>();JSONObject evidence=new JSONObject();double total=1;int w=bgr.cols(),h=bgr.rows();
        JSONArray pending=new JSONArray(proposal.getJSONArray("anchors").toString());Set<String> processed=new HashSet<>();
        try {
            for(int round=0;round<pending.length();round++)for(int i=0;i<pending.length();i++) {
                JSONObject a=pending.getJSONObject(i);String name=a.getString("id"),dep=a.getJSONObject("search").optString("relative_to",null);
                if(processed.contains(name)||(dep!=null&&!processed.contains(dep)))continue;processed.add(name);
                Rect area=scope(a.getJSONObject("search").getString("scope"),w,h);
                if(dep!=null) {
                    android.graphics.Rect reference=positions.get(dep);if(reference==null) { total=0;continue; }
                    int margin=Math.max(reference.height()*2,(int)(h*.02)),top=Math.max(area.y,(int)reference.exactCenterY()-margin),bottom=Math.min(area.y+area.height,(int)reference.exactCenterY()+margin);area.y=top;area.height=bottom-top;
                }
                double best=-1;android.graphics.Rect location=null;Mat original=templates.get(name);
                if(area.height>0) {
                    Mat search=gray.submat(area);
                    try { for(double factor:new double[]{1,.96,1.04}) {
                        Mat scaled=new Mat(),response=new Mat();
                        try {
                            double scale=w/(double)referenceWidth*factor;Imgproc.resize(original,scaled,new Size(Math.max(2,Math.round(original.cols()*scale)),Math.max(2,Math.round(original.rows()*scale))));
                            if(scaled.cols()>search.cols()||scaled.rows()>search.rows())continue;
                            Imgproc.matchTemplate(search,scaled,response,Imgproc.TM_CCOEFF_NORMED);Core.MinMaxLocResult mm=Core.minMaxLoc(response);
                            if(Double.isFinite(mm.maxVal)&&mm.maxVal>best) { best=mm.maxVal;int x=area.x+(int)mm.maxLoc.x,y=area.y+(int)mm.maxLoc.y;location=new android.graphics.Rect(x,y,x+scaled.cols(),y+scaled.rows()); }
                            if(best>=.85)break;
                        }finally { scaled.release();response.release(); }
                    } }finally { search.release(); }
                }
                JSONObject item=Json.obj("score",best,"role",a.getString("role"));if(location!=null) { item.put("bounds",new JSONArray(new int[]{location.left,location.top,location.right,location.bottom}));if(best>=.85)positions.put(name,location); }
                evidence.put("input_mode".equals(a.getString("role"))?"voice":a.getString("role"),item);if(a.getBoolean("required"))total=Math.min(total,best);
                if("selected_tab".equals(a.getString("role"))&&location!=null&&a.getBoolean("required")) {
                    Mat patch=bgr.submat(new Rect(location.left,location.top,location.width(),location.height()));byte[] px=new byte[(int)patch.total()*3];patch.get(0,0,px);int green=0;
                    for(int k=0;k<px.length;k+=3) { int b=px[k]&255,g=px[k+1]&255,r=px[k+2]&255;if(g>100&&g>r+30&&g>b+30)green++; }if(green<patch.total()*.03)total=0;patch.release();
                }
            }
            if(processed.size()!=pending.length()||!relations(proposal.getJSONArray("relations"),positions))total=0;
            JSONObject regions=new JSONObject();positions.put("viewport",new android.graphics.Rect(0,0,w,h));
            if(total>=.85)for(int i=0;i<proposal.getJSONArray("regions").length();i++) {
                JSONObject r=proposal.getJSONArray("regions").getJSONObject(i);android.graphics.Rect box=region(r.getJSONObject("bounds"),positions);regions.put(r.getString("purpose"),new JSONArray(new int[]{box.left,box.top,box.right,box.bottom}));
            }
            return Json.obj("page",total>=.85?proposal.getString("page_kind"):"unknown","score",total,"candidate_id",id,"anchors",Json.obj(id,evidence),"regions",regions,"source","learned_rules");
        }finally { gray.release(); }
    }
    public void close() { for(Mat m:templates.values())m.release();templates.clear(); }
}
