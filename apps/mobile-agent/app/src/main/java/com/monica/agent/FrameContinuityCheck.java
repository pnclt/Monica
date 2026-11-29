package com.monica.agent;

import android.graphics.*;
import org.json.JSONObject;
import java.io.*;

/** Native regression check: transient scrollbar vs real content change, not UI task performance. */
final class FrameContinuityCheck {
    static JSONObject run(File directory) throws Exception {
        Bitmap original=Bitmap.createBitmap(320,640,Bitmap.Config.ARGB_8888);original.eraseColor(Color.WHITE);
        File file=new File(directory,"frame-continuity-check.png");
        try {
            try(FileOutputStream out=new FileOutputStream(file)) { original.compress(Bitmap.CompressFormat.PNG,100,out); }
            Bitmap scrollbar=original.copy(Bitmap.Config.ARGB_8888,true);Canvas canvas=new Canvas(scrollbar);Paint paint=new Paint();paint.setColor(Color.GRAY);canvas.drawRect(316,100,320,540,paint);
            PhoneController.Frame scrollFrame=new PhoneController.Frame(scrollbar,"synthetic");
            AgentContracts.Action center=new AgentContracts.Action(Json.obj("kind","tap","frame_id","synthetic","x",.5,"y",.5),"synthetic");
            AgentContracts.Action edge=new AgentContracts.Action(Json.obj("kind","tap","frame_id","synthetic","x",.995,"y",.5),"synthetic");
            boolean ignored=FrameComparison.compare(file,scrollFrame,center).getBoolean("same_enough");
            boolean protectedEdge=!FrameComparison.compare(file,scrollFrame,edge).getBoolean("same_enough");scrollbar.recycle();
            Bitmap changed=original.copy(Bitmap.Config.ARGB_8888,true);Canvas body=new Canvas(changed);body.drawRect(130,280,190,360,paint);
            boolean rejected=!FrameComparison.compare(file,new PhoneController.Frame(changed,"synthetic"),center).getBoolean("same_enough");changed.recycle();
            if(!ignored||!protectedEdge||!rejected)throw new IllegalStateException("Frame continuity regression check failed");
            return Json.obj("source","synthetic_android_bitmaps","scrollbar_ignored",ignored,"changed_edge_target_rejected",protectedEdge,"changed_content_rejected",rejected);
        } finally { original.recycle();file.delete(); }
    }
}
