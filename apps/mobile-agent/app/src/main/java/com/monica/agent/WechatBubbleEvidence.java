package com.monica.agent;

import org.json.*;
import java.util.*;

/** Conservative visual direction evidence, never delivery or post-send novelty proof. Pure BGR/OCR implementation. */
final class WechatBubbleEvidence {
    private static final class Bubble {
        int id,left,top,right,bottom,count;double density,r,g,b,variation;
        final List<JSONObject> lines=new ArrayList<>();int patches;double confidence=1;
    }
    private static boolean green(int r,int g,int b) { return r>=20&&r<=200&&g>=105&&b>=25&&b<=200&&g-r>=35&&g-b>=25; }
    static JSONArray outgoing(byte[] bgr,int width,int height,JSONArray lines,int[] content) throws Exception {
        if(width<1||height<1||(long)width*height*3!=bgr.length||content.length!=4)throw new IllegalArgumentException("Invalid message image");
        int cell=Math.max(2,width/360),left=Math.max(0,content[0]),right=Math.min(width,content[2]),top=Math.max(content[1],(int)Math.ceil(height*.11)),bottom=Math.min(content[3],(int)Math.floor(height*.90));
        if(right<=left||bottom<=top||!darkChatBackground(bgr,width,height,top,bottom))return new JSONArray();int cols=(right-left+cell-1)/cell,rows=(bottom-top+cell-1)/cell,total=cols*rows;boolean[] mask=new boolean[total];int[] labels=new int[total],queue=new int[total];
        for(int y=0;y<rows;y++)for(int x=0;x<cols;x++) { int px=Math.min(right-1,left+x*cell+cell/2),py=Math.min(bottom-1,top+y*cell+cell/2),p=(py*width+px)*3;mask[y*cols+x]=green(bgr[p+2]&255,bgr[p+1]&255,bgr[p]&255); }
        List<Bubble> candidates=new ArrayList<>();int id=0;
        for(int seed=0;seed<total;seed++) {
            if(!mask[seed]||labels[seed]!=0)continue;id++;int take=0,put=0;queue[put++]=seed;labels[seed]=id;int minX=cols,minY=rows,maxX=0,maxY=0;long sr=0,sg=0,sb=0,sr2=0,sg2=0,sb2=0;
            while(take<put) { int n=queue[take++],x=n%cols,y=n/cols;minX=Math.min(minX,x);minY=Math.min(minY,y);maxX=Math.max(maxX,x);maxY=Math.max(maxY,y);int px=Math.min(right-1,left+x*cell+cell/2),py=Math.min(bottom-1,top+y*cell+cell/2),p=(py*width+px)*3,r=bgr[p+2]&255,g=bgr[p+1]&255,b=bgr[p]&255;sr+=r;sg+=g;sb+=b;sr2+=r*r;sg2+=g*g;sb2+=b*b;
                for(int dy=-1;dy<=1;dy++)for(int dx=-1;dx<=1;dx++) { if(dx==0&&dy==0)continue;int nx=x+dx,ny=y+dy;if(nx<0||ny<0||nx>=cols||ny>=rows)continue;int k=ny*cols+nx;if(mask[k]&&labels[k]==0) { labels[k]=id;queue[put++]=k; } }
            }
            Bubble bubble=new Bubble();bubble.id=id;bubble.left=left+minX*cell;bubble.top=top+minY*cell;bubble.right=Math.min(right,left+(maxX+1)*cell);bubble.bottom=Math.min(bottom,top+(maxY+1)*cell);bubble.count=put;bubble.density=put/(double)((maxX-minX+1)*(maxY-minY+1));bubble.r=sr/(double)put;bubble.g=sg/(double)put;bubble.b=sb/(double)put;
            bubble.variation=Math.max(Math.sqrt(Math.max(0,sr2/(double)put-bubble.r*bubble.r)),Math.max(Math.sqrt(Math.max(0,sg2/(double)put-bubble.g*bubble.g)),Math.sqrt(Math.max(0,sb2/(double)put-bubble.b*bubble.b))));
            int bw=bubble.right-bubble.left,bh=bubble.bottom-bubble.top;
            // Full, flat, connected green region with a right-side chat margin. Avatars, labels, and cropped bubbles fail closed.
            if(bubble.right<width*.76||bubble.right>width*.92||bubble.left<width*.08||bw<width*.085||bh<height*.018||bw<bh*.22||bubble.density<.54||bubble.variation>18||bubble.top<=top+cell||bubble.bottom>=bottom-cell)continue;
            candidates.add(bubble);
        }
        for(int i=0;i<lines.length();i++) {
            JSONObject line=lines.getJSONObject(i);String text=line.optString("text","");double confidence=line.optDouble("confidence",0);JSONArray a=line.optJSONArray("bounds");if(text.trim().isEmpty()||confidence<.85||a==null||a.length()!=4)continue;
            int x0=a.getInt(0),y0=a.getInt(1),x1=a.getInt(2),y1=a.getInt(3);if(x0<left||x1>right||y0<top||y1>bottom||x1<=x0||y1<=y0)continue;
            Bubble selected=null;int votes=0;
            for(Bubble bubble:candidates) {
                if(x0<bubble.left-cell||x1>bubble.right+cell||y0<bubble.top-cell||y1>bubble.bottom+cell)continue;
                int pad=Math.max(cell*2,(int)Math.round((y1-y0)*.18)),cx=(x0+x1)/2,cy=(y0+y1)/2;int[][] points={{cx,y0-pad},{cx,y1+pad},{x0-pad,cy},{x1+pad,cy},{x0-pad,y0-pad},{x1+pad,y0-pad},{x0-pad,y1+pad},{x1+pad,y1+pad}};int good=0;
                for(int[] point:points)if(patch(bgr,width,height,point[0],point[1],Math.max(1,cell/2),bubble,labels,left,top,cell,cols,rows))good++;
                if(good>=7) { if(selected!=null) { selected=null;break; }selected=bubble;votes=good; }
            }
            if(selected!=null) { selected.lines.add(new JSONObject(line.toString()));selected.patches+=votes;selected.confidence=Math.min(selected.confidence,confidence); }
        }
        candidates.sort(Comparator.comparingInt(a->a.top));JSONArray output=new JSONArray();
        for(Bubble bubble:candidates) {
            if(bubble.lines.isEmpty())continue;bubble.lines.sort((a,b)->{try { JSONArray x=a.getJSONArray("bounds"),y=b.getJSONArray("bounds");int delta=x.getInt(1)-y.getInt(1);return Math.abs(delta)>8?delta:x.getInt(0)-y.getInt(0); }catch(Exception e) { return 0; }});
            int x0=width,y0=height,x1=0,y1=0;StringBuilder text=new StringBuilder();JSONArray evidenceLines=new JSONArray();
            for(JSONObject line:bubble.lines) { JSONArray a=line.getJSONArray("bounds");x0=Math.min(x0,a.getInt(0));y0=Math.min(y0,a.getInt(1));x1=Math.max(x1,a.getInt(2));y1=Math.max(y1,a.getInt(3));if(text.length()>0)text.append('\n');text.append(line.getString("text"));evidenceLines.put(line); }
            output.put(new JSONObject().put("text",text.toString()).put("bounds",new JSONArray(new int[]{x0,y0,x1,y1})).put("confidence",bubble.confidence).put("evidence","green_bubble").put("direction","outgoing").put("bubble_bounds",new JSONArray(new int[]{bubble.left,bubble.top,bubble.right,bubble.bottom})).put("lines",evidenceLines).put("visual_evidence",new JSONObject().put("background_patches",bubble.patches).put("minimum_patches_per_line",7).put("connected_fill_ratio",bubble.density).put("background_stddev",bubble.variation)).put("verification_scope","visible_outgoing_direction_not_delivery_or_newness"));
        }
        return output;
    }
    private static boolean darkChatBackground(byte[] bgr,int width,int height,int top,int bottom) {
        int confirmed=0,x=Math.max(1,(int)(width*.01));for(int i=0;i<9;i++) { int y=top+(int)((bottom-top)*(i+.5)/9),p=(y*width+x)*3,b=bgr[p]&255,g=bgr[p+1]&255,r=bgr[p+2]&255;if(Math.max(r,Math.max(g,b))<=60&&Math.max(r,Math.max(g,b))-Math.min(r,Math.min(g,b))<=15)confirmed++; }return confirmed>=8;
    }
    private static boolean patch(byte[] bgr,int width,int height,int x,int y,int radius,Bubble bubble,int[] labels,int left,int top,int cell,int cols,int rows) {
        int gx=(x-left)/cell,gy=(y-top)/cell;if(x<left||y<top||gx<0||gy<0||gx>=cols||gy>=rows||labels[gy*cols+gx]!=bubble.id||x-radius<0||y-radius<0||x+radius>=width||y+radius>=height)return false;
        int count=0,good=0,sr=0,sg=0,sb=0;for(int py=y-radius;py<=y+radius;py++)for(int px=x-radius;px<=x+radius;px++) { int p=(py*width+px)*3,r=bgr[p+2]&255,g=bgr[p+1]&255,b=bgr[p]&255;count++;if(green(r,g,b))good++;sr+=r;sg+=g;sb+=b; }
        return good>=Math.ceil(count*.88)&&Math.abs(sr/(double)count-bubble.r)<=20&&Math.abs(sg/(double)count-bubble.g)<=20&&Math.abs(sb/(double)count-bubble.b)<=20;
    }
}
