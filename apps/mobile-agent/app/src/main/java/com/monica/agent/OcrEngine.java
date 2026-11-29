package com.monica.agent;

import android.content.Context;
import android.os.SystemClock;
import ai.onnxruntime.*;
import org.json.*;
import org.opencv.core.*;
import org.opencv.imgproc.Imgproc;
import java.io.*;
import java.nio.*;
import java.nio.charset.StandardCharsets;
import java.util.*;

/** CPU OCR extracted from this repository's frozen benchmark; horizontal UI text, no angle model. */
final class OcrEngine implements AutoCloseable {
    private final OrtEnvironment env;
    private final OrtSession det,rec;
    private final List<String> keys=new ArrayList<>();
    OcrEngine(File root) throws Exception {
        env=OrtEnvironment.getEnvironment();
        OrtSession created=null;
        try(OrtSession.SessionOptions options=new OrtSession.SessionOptions()) {
            options.setIntraOpNumThreads(2);options.setInterOpNumThreads(1);
            options.setOptimizationLevel(OrtSession.SessionOptions.OptLevel.ALL_OPT);
            options.addConfigEntry("session.intra_op.allow_spinning","0");
            created=env.createSession(new File(root,"det.onnx").getAbsolutePath(),options);
            rec=env.createSession(new File(root,"rec.onnx").getAbsolutePath(),options);det=created;
        } catch(Exception error) { if(created!=null)created.close();throw error; }
        keys.add("");try(BufferedReader r=new BufferedReader(new InputStreamReader(new FileInputStream(new File(root,"keys.txt")),StandardCharsets.UTF_8))) {
            String line;while((line=r.readLine())!=null)keys.add(line);
        }keys.add(" ");
    }
    private static long now() { return SystemClock.elapsedRealtimeNanos(); }
    private static double ms(long start) { return (now()-start)/1e6; }
    JSONObject read(Mat rgb,Rect roi) throws Exception {
        Mat crop=rgb.submat(roi);try { return ocr(crop).json(roi.x,roi.y); }finally { crop.release(); }
    }
    public void close() throws Exception { det.close();rec.close(); }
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
