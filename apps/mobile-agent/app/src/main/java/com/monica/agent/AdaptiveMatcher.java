package com.monica.agent;

import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import org.json.*;
import org.opencv.android.Utils;
import org.opencv.core.*;
import org.opencv.imgproc.Imgproc;
import java.io.File;
import java.util.*;

/** Reused from our frozen vision-benchmark. Reads static icon crops, never personal source screenshots. */
final class AdaptiveMatcher implements AutoCloseable {
    private static final class Anchor {
        String role;Mat original;Map<String,Mat> scales=new HashMap<>();
        Anchor(String role,Mat original) { this.role=role;this.original=original; }
        Mat scaled(int width,int reference,double factor) {
            String key=width+":"+factor;Mat value=scales.get(key);
            if(value==null) {
                value=new Mat();double scale=width/(double)reference*factor;
                Imgproc.resize(original,value,new Size(Math.max(2,Math.round(original.cols()*scale)),Math.max(2,Math.round(original.rows()*scale))));
                scales.put(key,value);
            }
            return value;
        }
        void close() { original.release();for(Mat m:scales.values())m.release(); }
    }
    private static final class Profile {
        String page,name;int width,lastWidth,lastHeight;List<Anchor> anchors=new ArrayList<>();Map<String,Rect> previous=new HashMap<>();
    }
    private final List<Profile> profiles=new ArrayList<>();
    AdaptiveMatcher(File root,JSONArray values) throws Exception {
        for(int i=0;i<values.length();i++) {
            JSONObject value=values.getJSONObject(i);Profile p=new Profile();p.page=value.getString("page");p.name=value.getString("name");
            p.width=value.getInt("reference_width");JSONArray anchors=value.getJSONArray("anchors");
            for(int n=0;n<anchors.length();n++) {
                JSONObject a=anchors.getJSONObject(n);
                Bitmap bitmap=BitmapFactory.decodeFile(new File(root,a.getString("template")).getAbsolutePath());
                if(bitmap==null)throw new IllegalArgumentException("Missing template icon");
                Mat rgba=new Mat(),gray=new Mat();
                try { Utils.bitmapToMat(bitmap,rgba);Imgproc.cvtColor(rgba,gray,Imgproc.COLOR_RGBA2GRAY);p.anchors.add(new Anchor(a.getString("id"),gray)); }
                finally { rgba.release();bitmap.recycle(); }
            }
            if("wechat.chat".equals(p.page))p.anchors.sort((a,b)->Integer.compare(priority(a.role),priority(b.role)));
            profiles.add(p);
        }
    }
    private static int priority(String role) { return Arrays.asList("back","more","voice","emoji","add").indexOf(role); }
    private static double cx(Rect r) { return r.x+r.width/2.; }
    private static double cy(Rect r) { return r.y+r.height/2.; }
    JSONObject classify(Mat rgb) throws Exception {
        Mat gray=new Mat();Imgproc.cvtColor(rgb,gray,Imgproc.COLOR_BGR2GRAY);
        JSONObject scores=new JSONObject(),details=new JSONObject();String selected="unknown";int matches=0,candidates=0;
        int width=gray.cols(),height=gray.rows();
        try {
            for(Profile p:profiles) {
                double score=1;Map<String,Rect> positions=new HashMap<>();JSONObject evidence=new JSONObject();
                for(Anchor a:p.anchors) {
                    double[] band;
                    if("back".equals(a.role))band=new double[]{0,.04,.15,.14};
                    else if("more".equals(a.role)||"search".equals(a.role)||("add".equals(a.role)&&"wechat.home".equals(p.page)))band=new double[]{.75,.04,1,.14};
                    else if("wechat_tab".equals(a.role))band=new double[]{0,.85,.25,.98};
                    else if("voice".equals(a.role))band=new double[]{0,.43,.15,.98};
                    else band=new double[]{.75,.43,1,.98};
                    int x0=(int)Math.round(band[0]*width),y0=(int)Math.round(band[1]*height),x1=(int)Math.round(band[2]*width),y1=(int)Math.round(band[3]*height);
                    if("wechat.chat".equals(p.page)&&"add".equals(a.role))x0=(int)Math.round(width*.88);
                    Rect row=positions.get("voice");
                    if("wechat.chat".equals(p.page)&&row!=null&&("add".equals(a.role)||"emoji".equals(a.role))) {
                        double margin=a.original.rows()*width/(double)p.width;
                        y0=Math.max(y0,(int)Math.round(cy(row)-margin));y1=Math.min(y1,(int)Math.round(cy(row)+margin));
                    }
                    double best=-1;Rect location=null;
                    List<Rect> searches=new ArrayList<>();Rect hint=p.previous.get(a.role);
                    if(hint!=null&&p.lastWidth==width&&p.lastHeight==height) {
                        int pad=Math.max(4,(int)Math.round(width*.008));
                        int hx0=Math.max(x0,hint.x-pad),hy0=Math.max(y0,hint.y-pad),hx1=Math.min(x1,hint.x+hint.width+pad),hy1=Math.min(y1,hint.y+hint.height+pad);
                        if(hx1>hx0&&hy1>hy0)searches.add(new Rect(hx0,hy0,hx1-hx0,hy1-hy0));
                    }
                    if(y1>y0&&x1>x0)searches.add(new Rect(x0,y0,x1-x0,y1-y0));
                    for(Rect area:searches) {
                        Mat region=gray.submat(area);
                        try {
                            for(double factor:new double[]{1,.96,1.04}) {
                                Mat template=a.scaled(width,p.width,factor);
                                if(template.rows()>region.rows()||template.cols()>region.cols())continue;
                                Mat response=new Mat();Core.MinMaxLocResult mm;
                                try { Imgproc.matchTemplate(region,template,response,Imgproc.TM_CCOEFF_NORMED);mm=Core.minMaxLoc(response); }
                                finally { response.release(); }
                                if(mm.maxVal>best) { best=mm.maxVal;location=new Rect(area.x+(int)mm.maxLoc.x,area.y+(int)mm.maxLoc.y,template.cols(),template.rows()); }
                                if(mm.maxVal>=.85)break;
                            }
                        } finally { region.release(); }
                        if(best>=.85)break;
                    }
                    JSONObject item=new JSONObject().put("score",best);
                    if(location!=null) { positions.put(a.role,location);item.put("bounds",new JSONArray(new int[]{location.x,location.y,location.x+location.width,location.y+location.height})); }
                    evidence.put(a.role,item);if(!("wechat.chat".equals(p.page)&&"add".equals(a.role)))score=Math.min(score,best);if(score<.6)break;
                }
                boolean composerCandidate=false;
                if(score>=.85&&"wechat.chat".equals(p.page)) {
                    Rect back=positions.get("back"),more=positions.get("more"),voice=positions.get("voice"),emoji=positions.get("emoji"),add=positions.get("add");
                    if(back==null||more==null||voice==null||emoji==null||cx(voice)>=cx(emoji)||Math.abs(cy(voice)-cy(emoji))>height*.025
                        ||Math.abs(cy(back)-cy(more))>height*.02||cy(back)>=cy(voice))score=0;
                    else { boolean addOk=add!=null&&evidence.getJSONObject("add").optDouble("score",-1)>=.85&&cx(emoji)<cx(add)&&Math.abs(cy(add)-cy(voice))<=height*.025;if(!addOk)composerCandidate=true; }
                }
                if(score>=.85&&"wechat.home".equals(p.page)) {
                    Rect tab=positions.get("wechat_tab");
                    if(tab==null)score=0;
                    else {
                        Mat patch=rgb.submat(tab);byte[] pixels=new byte[(int)patch.total()*3];patch.get(0,0,pixels);int green=0;
                        for(int n=0;n<pixels.length;n+=3) { int b=pixels[n]&255,g=pixels[n+1]&255,r=pixels[n+2]&255;if(g>100&&g>r+30&&g>b+30)green++; }
                        if(green<patch.total()*.03)score=0;patch.release();
                    }
                }
                scores.put(p.name,score);details.put(p.name,evidence);
                if(score>=.85) { if(composerCandidate)candidates++;else { matches++;selected=p.page; }p.previous=new HashMap<>(positions);p.lastWidth=width;p.lastHeight=height; }
            }
            return new JSONObject().put("page",matches==1?selected:"unknown").put("chat_composer_candidate",matches==0&&candidates==1).put("scores",scores).put("anchors",details);
        } finally { gray.release(); }
    }
    @Override public void close() { for(Profile p:profiles)for(Anchor a:p.anchors)a.close(); }
}
