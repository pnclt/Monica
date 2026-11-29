/*
 * Derived from IPADS-SAI/MobiAgent, GestureUtils.java, commit
 * 4ee794021bb34a8de4d00c52ca8fa6f0065a45ff (Apache License 2.0).
 * https://github.com/IPADS-SAI/MobiAgent/blob/4ee794021bb34a8de4d00c52ca8fa6f0065a45ff/app/app/src/main/java/com/mobi/agent/GestureUtils.java
 * Modified for Monica, 2026: retain the two gesture builders, rename/package,
 * remove logging helpers and the API<24 branch (this app requires API30).
 * Original license: assets/licenses/MobiAgent-LICENSE.
 */
package com.monica.agent.thirdparty;

import android.graphics.Path;
import android.accessibilityservice.GestureDescription;

public final class MobiGestures {
    private MobiGestures() {}
    public static GestureDescription click(float x,float y) {
        Path path=new Path();path.moveTo(x,y);
        GestureDescription.StrokeDescription stroke=new GestureDescription.StrokeDescription(path,0,100);
        GestureDescription.Builder builder=new GestureDescription.Builder();builder.addStroke(stroke);
        return builder.build();
    }
    public static GestureDescription swipe(float x,float y,float endX,float endY,long duration) {
        Path path=new Path();path.moveTo(x,y);path.lineTo(endX,endY);
        GestureDescription.StrokeDescription stroke=new GestureDescription.StrokeDescription(path,0,duration);
        GestureDescription.Builder builder=new GestureDescription.Builder();builder.addStroke(stroke);
        return builder.build();
    }
}
