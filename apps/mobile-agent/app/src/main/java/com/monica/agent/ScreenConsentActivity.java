package com.monica.agent;
import android.app.*;
import android.content.*;
import android.media.projection.*;
import android.os.*;
import android.widget.Toast;

/** Every projection session uses a fresh explicit system consent result exactly once. */
public final class ScreenConsentActivity extends Activity {
    private String binding;private long generation;
    @Override public void onCreate(Bundle state) {
        super.onCreate(state);if(state!=null) { finish();return; }
        RelayConnectionService bridge=RelayConnectionService.instance;
        if(bridge==null||bridge.generation<=0||MainActivity.paused(this)||bridge.serverPaused||!ServiceAccess.enabled(this)) { Toast.makeText(this,"请先连接服务、开启手机控制并恢复控制",Toast.LENGTH_LONG).show();finish();return; }
        if(ScreenStreamService.ready()) { finish();return; }binding=bridge.bindingTicket();generation=bridge.generation;
        MediaProjectionManager manager=getSystemService(MediaProjectionManager.class);
        Intent request=Build.VERSION.SDK_INT>=34?manager.createScreenCaptureIntent(MediaProjectionConfig.createConfigForDefaultDisplay()):manager.createScreenCaptureIntent();startActivityForResult(request,81);
    }
    @Override protected void onActivityResult(int request,int result,Intent data) {
        super.onActivityResult(request,result,data);RelayConnectionService bridge=RelayConnectionService.instance;
        if(request==81&&result==RESULT_OK&&data!=null&&bridge!=null&&bridge.generation==generation&&bridge.store.bindingValid(binding))startForegroundService(new Intent(this,ScreenStreamService.class).putExtra("projection_result",result).putExtra("projection_data",data).putExtra("binding",binding).putExtra("generation",generation));
        finish();
    }
}
