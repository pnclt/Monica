package com.monica.visionbenchmark;

import android.app.Instrumentation;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.os.Bundle;
import android.os.Debug;
import android.os.SystemClock;
import ai.onnxruntime.*;
import org.json.*;
import org.opencv.android.Utils;
import org.opencv.core.*;
import org.opencv.imgproc.Imgproc;
import java.io.*;
import java.nio.FloatBuffer;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.*;

/** Offline replay benchmark. No INTERNET permission, no messages or input injection. */
public final class VisionBenchmark extends Instrumentation {
    private Bundle args;
    private File root;
    private OrtEnvironment env;
    private OrtSession det, rec;
    private final List<String> keys = new ArrayList<>();
    private final List<Profile> profiles = new ArrayList<>();
    private AdaptiveMatcher adaptive;
    private volatile boolean sampling;
    private volatile long peakRssKb;
    private Thread sampler;

    @Override public void onCreate(Bundle value) { super.onCreate(value); args=value; start(); }
    private static long now() { return SystemClock.elapsedRealtimeNanos(); }
    private static double ms(long start) { return (now()-start)/1e6; }
    private String read(String name) throws Exception { return new String(Files.readAllBytes(new File(root,name).toPath()),StandardCharsets.UTF_8); }
    private void write(String name, JSONObject value) throws Exception { Files.write(new File(root,name).toPath(),value.toString(2).getBytes(StandardCharsets.UTF_8)); }
    private static Rect rect(JSONArray a) throws Exception { return new Rect(a.getInt(0),a.getInt(1),a.getInt(2)-a.getInt(0),a.getInt(3)-a.getInt(1)); }

    @Override public void onStart() {
        JSONObject result=new JSONObject(); boolean ok=false;
        try {
            root=getTargetContext().getFilesDir();
            int threads=Integer.parseInt(args.getString("threads","2"));
            int runs=Integer.parseInt(args.getString("runs","20"));
            if(threads<1||threads>8||runs<1||runs>100) throw new IllegalArgumentException("Invalid benchmark settings");
            result.put("run_id",args.getString("run_id", "manual")).put("revision",2)
                .put("is_64_bit",android.os.Process.is64Bit()).put("thread_priority",android.os.Process.getThreadPriority(android.os.Process.myTid()))
                .put("threads",threads).put("runs",runs).put("backend","Android OpenCV 4.10.0 + ONNX Runtime 1.20.0 CPU")
                .put("models","PP-OCRv4 mobile det+rec; no angle classifier; detection long edge <=960")
                .put("memory_baseline",memory());
            sampling=true;
            sampler=new Thread(()->{ while(sampling) { peakRssKb=Math.max(peakRssKb,procKb("VmRSS:")); SystemClock.sleep(10); } },"rss-sampler");
            sampler.start();
            long start=now(); System.loadLibrary("opencv_java4"); Core.setNumThreads(threads);
            result.put("opencv_load_ms",ms(start)).put("memory_after_opencv",memory());
            JSONObject config=new JSONObject(read("dataset.json"));
            JSONArray profileJson=config.getJSONArray("profiles");
            boolean useAdaptive="true".equals(args.getString("adaptive","false"));
            result.put("matching_strategy",useAdaptive?"adaptive-row-v1":"fixed-roi-baseline");
            if(useAdaptive)adaptive=new AdaptiveMatcher(root,profileJson);
            else for(int i=0;i<profileJson.length();i++) profiles.add(new Profile(profileJson.getJSONObject(i)));
            result.put("memory_with_templates",memory());
            start=now();
            env=OrtEnvironment.getEnvironment();
            try(OrtSession.SessionOptions options=new OrtSession.SessionOptions()) {
                options.setIntraOpNumThreads(threads); options.setInterOpNumThreads(1);
                options.setOptimizationLevel(OrtSession.SessionOptions.OptLevel.ALL_OPT);
                options.addConfigEntry("session.intra_op.allow_spinning","0");
                det=env.createSession(assetFile("det.onnx").getAbsolutePath(),options);
                rec=env.createSession(assetFile("rec.onnx").getAbsolutePath(),options);
            }
            result.put("ocr_model_init_ms",ms(start)).put("memory_after_models",memory());
            keys.add("");
            try(BufferedReader reader=new BufferedReader(new InputStreamReader(getTargetContext().getAssets().open("keys.txt"),StandardCharsets.UTF_8))) {
                String line; while((line=reader.readLine())!=null) keys.add(line);
            }
            keys.add(" ");
            result.put("dictionary_entries",keys.size()).put("det_input",det.getInputInfo().toString()).put("rec_input",rec.getInputInfo().toString());
            JSONArray cases=config.getJSONArray("cases"), reports=new JSONArray();
            for(int i=0;i<cases.length();i++) {
                JSONObject c=cases.getJSONObject(i), report=new JSONObject();
                Bitmap bitmap=BitmapFactory.decodeFile(new File(root,c.getString("image")).getAbsolutePath());
                if(bitmap==null) throw new IOException("Cannot decode "+c.getString("image"));
                Mat rgba=new Mat(), rgb=new Mat(); Utils.bitmapToMat(bitmap,rgba); Imgproc.cvtColor(rgba,rgb,Imgproc.COLOR_RGBA2BGR); rgba.release(); bitmap.recycle();
                report.put("name",c.getString("name")).put("expected_page",c.getString("expected_page")).put("width",rgb.cols()).put("height",rgb.rows());
                Match match=null;
                for(int warm=0;warm<3;warm++) match=classify(rgb);
                double[] matchTimes=new double[50];
                for(int n=0;n<matchTimes.length;n++) { start=now(); match=classify(rgb); matchTimes[n]=ms(start); }
                report.put("page",match.page).put("profile_scores",match.scores).put("anchor_positions",match.anchors).put("cv_ms",stats(matchTimes));
                if(c.has("ocr_roi")) {
                    Rect roi=rect(c.getJSONArray("ocr_roi")); Mat crop=rgb.submat(roi);
                    Ocr first=ocr(crop);
                    report.put("first_ocr",first.json(roi.x,roi.y));
                    if(i==0) result.put("cold_first_ocr_ms",first.total);
                    for(int warm=0;warm<2;warm++) ocr(crop);
                    double[] totals=new double[runs], detects=new double[runs], recognizes=new double[runs];
                    Ocr last=first;
                    for(int n=0;n<runs;n++) { last=ocr(crop); totals[n]=last.total; detects[n]=last.detect; recognizes[n]=last.recognize; }
                    report.put("ocr_ms",stats(totals)).put("detection_pipeline_ms",stats(detects)).put("recognition_pipeline_ms",stats(recognizes))
                        .put("ocr_result",last.json(roi.x,roi.y)).put("ocr_roi",c.getJSONArray("ocr_roi"));
                    crop.release();
                }
                rgb.release();
                report.put("memory_after_case",memory()); reports.put(report);
                result.put("cases",reports); write("result-partial.json",result);
            }
            result.put("memory_end",memory()).put("sampled_peak_rss_kb",peakRssKb);
            ok=true;
        } catch(Throwable error) {
            try { StringWriter stack=new StringWriter(); error.printStackTrace(new PrintWriter(stack)); result.put("error",stack.toString()); } catch(Exception ignored) {}
        } finally {
            sampling=false;
            try { if(sampler!=null) sampler.join(1000); if(det!=null)det.close(); if(rec!=null)rec.close(); if(adaptive!=null)adaptive.close(); for(Profile p:profiles)p.close(); result.put("ok",ok); write("result.json",result); } catch(Exception ignored) {}
            Bundle status=new Bundle(); status.putString("stream",ok?"VISION_BENCH_OK\n":"VISION_BENCH_ERROR\n"); finish(ok?-1:0,status);
        }
    }

    private File assetFile(String name) throws Exception {
        File file=new File(root,name);
        if(!file.exists()) try(InputStream input=getTargetContext().getAssets().open(name); FileOutputStream output=new FileOutputStream(file)) {
            byte[] buffer=new byte[65536]; int count; while((count=input.read(buffer))!=-1)output.write(buffer,0,count);
        }
        return file;
    }

    private static long procKb(String key) {
        try(BufferedReader r=new BufferedReader(new FileReader("/proc/self/status"))) { String line; while((line=r.readLine())!=null)if(line.startsWith(key))return Long.parseLong(line.trim().split("\\s+")[1]); } catch(Exception ignored) {} return -1;
    }
    private static JSONObject memory() throws Exception {
        Debug.MemoryInfo m=new Debug.MemoryInfo(); Debug.getMemoryInfo(m); Runtime r=Runtime.getRuntime();
        return new JSONObject().put("pss_kb",m.getTotalPss()).put("rss_kb",procKb("VmRSS:")).put("rss_high_water_kb",procKb("VmHWM:"))
            .put("native_allocated_kb",Debug.getNativeHeapAllocatedSize()/1024).put("java_used_kb",(r.totalMemory()-r.freeMemory())/1024);
    }
    private static JSONObject stats(double[] values) throws Exception {
        double[] a=values.clone(); Arrays.sort(a); double sum=0;for(double v:a)sum+=v;
        return new JSONObject().put("n",a.length).put("min",a[0]).put("p50",a[a.length/2]).put("p95",a[Math.min(a.length-1,(int)Math.ceil(a.length*.95)-1)])
            .put("max",a[a.length-1]).put("mean",sum/a.length).put("raw",new JSONArray(values));
    }

    private final class Profile {
        String name,page; List<Mat> templates=new ArrayList<>(); List<Rect> rois=new ArrayList<>(); Rect green;
        Profile(JSONObject config) throws Exception {
            name=config.getString("name");page=config.getString("page");
            Bitmap b=BitmapFactory.decodeFile(new File(root,config.getString("source")).getAbsolutePath());
            Mat rgba=new Mat(),gray=new Mat(); Utils.bitmapToMat(b,rgba);Imgproc.cvtColor(rgba,gray,Imgproc.COLOR_RGBA2GRAY);rgba.release();b.recycle();
            JSONArray anchors=config.getJSONArray("anchors");
            for(int n=0;n<anchors.length();n++) { JSONObject a=anchors.getJSONObject(n);templates.add(gray.submat(rect(a.getJSONArray("crop"))).clone());rois.add(rect(a.getJSONArray("search"))); }
            gray.release();if(config.has("green_roi"))green=rect(config.getJSONArray("green_roi"));
        }
        void close() { for(Mat t:templates)t.release(); }
    }
    private static final class Match { String page="unknown"; JSONObject scores=new JSONObject(),anchors=new JSONObject(); }
    private Match classify(Mat rgb) throws Exception {
        if(adaptive!=null) {
            JSONObject value=adaptive.classify(rgb);Match match=new Match();match.page=value.getString("page");
            match.scores=value.getJSONObject("scores");match.anchors=value.getJSONObject("anchors");return match;
        }
        Mat gray=new Mat();Imgproc.cvtColor(rgb,gray,Imgproc.COLOR_BGR2GRAY); Match found=new Match();double best=.85;
        for(Profile p:profiles) {
            double score=1;
            for(int i=0;i<p.templates.size();i++) {
                Mat source=gray.submat(p.rois.get(i)), response=new Mat();
                Imgproc.matchTemplate(source,p.templates.get(i),response,Imgproc.TM_CCOEFF_NORMED);
                score=Math.min(score,Core.minMaxLoc(response).maxVal);source.release();response.release();
            }
            if(p.green!=null) {
                Mat patch=rgb.submat(p.green);byte[] pixels=new byte[(int)patch.total()*3];patch.get(0,0,pixels);int greenPixels=0;
                for(int n=0;n<pixels.length;n+=3) { int b=pixels[n]&255,g=pixels[n+1]&255,r=pixels[n+2]&255;if(g>100&&g>r+30&&g>b+30)greenPixels++; }
                if(greenPixels<patch.total()*.03)score=0;patch.release();
            }
            found.scores.put(p.name,score); if(score>best){best=score;found.page=p.page;}
        }
        gray.release();return found;
    }

    private static final class Line { Rect box; String text; double confidence; }
    private static final class Ocr {
        double total,detect,recognize; List<Line> lines=new ArrayList<>();
        JSONObject json(int offsetX,int offsetY) throws Exception {
            JSONArray out=new JSONArray();for(Line l:lines)out.put(new JSONObject().put("text",l.text).put("confidence",l.confidence)
                .put("bounds",new JSONArray(new int[]{l.box.x+offsetX,l.box.y+offsetY,l.box.x+l.box.width+offsetX,l.box.y+l.box.height+offsetY})));
            return new JSONObject().put("total_ms",total).put("detection_ms",detect).put("recognition_ms",recognize).put("line_count",lines.size()).put("lines",out);
        }
    }

    private Ocr ocr(Mat rgb) throws Exception {
        long start=now(); Ocr out=new Ocr(); List<Rect> boxes=detect(rgb);out.detect=ms(start);long recStart=now();
        for(Rect box:boxes) { Mat crop=rgb.submat(box);Line line=recognize(crop);crop.release();line.box=box;if(!line.text.isEmpty()&&line.confidence>=.5)out.lines.add(line); }
        out.recognize=ms(recStart);out.total=ms(start);return out;
    }

    private List<Rect> detect(Mat rgb) throws Exception {
        double scale=Math.min(1,960.0/Math.max(rgb.rows(),rgb.cols()));
        int h=Math.max(32,(int)Math.round(rgb.rows()*scale/32)*32),w=Math.max(32,(int)Math.round(rgb.cols()*scale/32)*32);
        Mat resized=new Mat();Imgproc.resize(rgb,resized,new Size(w,h));
        FloatBuffer input=normalized(resized,true,w);resized.release();
        float[][] probability;
        try(OnnxTensor tensor=OnnxTensor.createTensor(env,input,new long[]{1,3,h,w});OrtSession.Result prediction=det.run(Collections.singletonMap(det.getInputNames().iterator().next(),tensor))) {
            probability=((float[][][][])prediction.get(0).getValue())[0][0];
        }
        int ph=probability.length,pw=probability[0].length;float[] flat=new float[ph*pw];
        for(int y=0;y<ph;y++)System.arraycopy(probability[y],0,flat,y*pw,pw);
        Mat prob=new Mat(ph,pw,CvType.CV_32F);prob.put(0,0,flat);Mat binary=new Mat();Imgproc.threshold(prob,binary,.3,255,Imgproc.THRESH_BINARY);binary.convertTo(binary,CvType.CV_8U);
        List<MatOfPoint> contours=new ArrayList<>();Mat hierarchy=new Mat();Imgproc.findContours(binary,contours,hierarchy,Imgproc.RETR_LIST,Imgproc.CHAIN_APPROX_SIMPLE);
        List<Rect> boxes=new ArrayList<>();
        for(MatOfPoint contour:contours) {
            MatOfPoint2f points=new MatOfPoint2f(contour.toArray());RotatedRect rotated=Imgproc.minAreaRect(points);points.release();
            if(Math.min(rotated.size.width,rotated.size.height)<3){contour.release();continue;}
            Rect bound=Imgproc.boundingRect(contour);Mat mask=Mat.zeros(ph,pw,CvType.CV_8U);Imgproc.drawContours(mask,Collections.singletonList(contour),0,new Scalar(255),-1);
            double score=Core.mean(prob,mask).val[0];mask.release();
            if(score<.5){contour.release();continue;}
            double area=Imgproc.contourArea(contour),perimeter=2*(rotated.size.width+rotated.size.height),pad=area*1.5/Math.max(1,perimeter);
            int x1=Math.max(0,(int)Math.floor((bound.x-pad)*rgb.cols()/pw)), y1=Math.max(0,(int)Math.floor((bound.y-pad)*rgb.rows()/ph));
            int x2=Math.min(rgb.cols(),(int)Math.ceil((bound.x+bound.width+pad)*rgb.cols()/pw)),y2=Math.min(rgb.rows(),(int)Math.ceil((bound.y+bound.height+pad)*rgb.rows()/ph));
            if(x2>x1&&y2>y1)boxes.add(new Rect(x1,y1,x2-x1,y2-y1));contour.release();
        }
        prob.release();binary.release();hierarchy.release();
        boxes.sort((a,b)->Math.abs(a.y-b.y)<10?Integer.compare(a.x,b.x):Integer.compare(a.y,b.y));return boxes;
    }

    private Line recognize(Mat rgb) throws Exception {
        int width=Math.min(1280,Math.max(1,(int)Math.ceil(48.0*rgb.cols()/rgb.rows()))),target=Math.max(320,width);
        Mat resized=new Mat();Imgproc.resize(rgb,resized,new Size(width,48));FloatBuffer input=normalized(resized,false,target);resized.release();
        Line line=new Line();StringBuilder text=new StringBuilder();double confidence=0;int count=0,last=-1;
        try(OnnxTensor tensor=OnnxTensor.createTensor(env,input,new long[]{1,3,48,target});OrtSession.Result prediction=rec.run(Collections.singletonMap(rec.getInputNames().iterator().next(),tensor))) {
            float[][] scores=((float[][][])prediction.get(0).getValue())[0];
            if(scores[0].length!=keys.size())throw new IllegalStateException("Dictionary mismatch: "+keys.size()+" vs "+scores[0].length);
            for(float[] step:scores) { int index=0;for(int c=1;c<step.length;c++)if(step[c]>step[index])index=c;
                if(index!=0&&index!=last){text.append(keys.get(index));confidence+=step[index];count++;}last=index; }
        }
        line.text=text.toString();line.confidence=count==0?0:confidence/count;return line;
    }

    private static FloatBuffer normalized(Mat rgb,boolean detection,int targetWidth) {
        int h=rgb.rows(),w=rgb.cols(),plane=h*targetWidth;byte[] bytes=new byte[h*w*3];rgb.get(0,0,bytes);float[] values=new float[plane*3];
        float[] mean={.485f,.456f,.406f},std={.229f,.224f,.225f};
        for(int y=0;y<h;y++)for(int x=0;x<w;x++)for(int c=0;c<3;c++) { float v=(bytes[(y*w+x)*3+c]&255)/255f;values[c*plane+y*targetWidth+x]=detection?(v-mean[c])/std[c]:(v-.5f)/.5f; }
        return FloatBuffer.wrap(values);
    }
}
