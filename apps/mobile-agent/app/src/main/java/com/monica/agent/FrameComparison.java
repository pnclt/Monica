package com.monica.agent;

import android.graphics.*;
import org.json.JSONObject;
import java.io.File;

/** Conservative visual continuity check, not semantic target verification. */
final class FrameComparison {
    static JSONObject compare(File original,PhoneController.Frame current,AgentContracts.Action action) throws Exception {
        Bitmap previous=BitmapFactory.decodeFile(original.getAbsolutePath());
        if(previous==null)throw new IllegalStateException("无法读取模型对应截图");
        try {
            int width=current.bitmap.getWidth(),height=current.bitmap.getHeight(),changed=0,total=0,targetChanged=0,targetTotal=0;
            boolean pointed=action.kind.equals("tap")||action.kind.equals("swipe");
            float tx=pointed?action.point("x"):-1,ty=pointed?action.point("y"):-1;
            if(previous.getWidth()!=width||previous.getHeight()!=height)throw new IllegalStateException("模型推理期间屏幕尺寸变化");
            // Ignore passive system bands/right scrollbar globally. Always check the actual touch region.
            for(int y=0;y<height;y+=4)for(int x=0;x<width;x+=4) {
                float ny=y/(float)height,nx=x/(float)width;
                int a=previous.getPixel(x,y),b=current.bitmap.getPixel(x,y);
                boolean different=Math.max(Math.abs(Color.red(a)-Color.red(b)),Math.max(Math.abs(Color.green(a)-Color.green(b)),Math.abs(Color.blue(a)-Color.blue(b))))>32;
                if(tx>=0&&Math.abs(nx-tx)<.06&&Math.abs(ny-ty)<.04) { targetTotal++;if(different)targetChanged++; }
                if(ny<.05f||ny>.97f||nx>.985f)continue;
                total++;if(different)changed++;
            }
            double fraction=changed/(double)Math.max(1,total),target=targetChanged/(double)Math.max(1,targetTotal);
            return Json.obj("same_enough",fraction<=.002&&target<=.005,"changed_fraction",fraction,"target_changed_fraction",target,
                "method","sampled_pixel_difference_v2","ignored_global_right_fraction",.015,"touch_region_always_checked",true,"semantic_guarantee",false);
        } finally { previous.recycle(); }
    }
}
