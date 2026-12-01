package com.monica.agent;
import android.app.*;
import android.content.*;
import android.hardware.Camera;
import android.os.*;
import android.view.*;
import android.widget.*;
import com.google.zxing.*;
import com.google.zxing.common.HybridBinarizer;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicBoolean;

/** Live camera QR decoding with ZXing core. Frames/codes are never logged or saved. */
@SuppressWarnings("deprecation")
public final class QrScanActivity extends Activity implements SurfaceHolder.Callback {
    private SurfaceView preview;private TextView state;private Camera camera;private final AtomicBoolean decoding=new AtomicBoolean();private final ExecutorService worker=Executors.newSingleThreadExecutor();private long lastFrame;private volatile boolean active;
    @Override public void onCreate(Bundle saved) { super.onCreate(saved);getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);LinearLayout body=Ui.column(this);body.addView(Ui.text(this,"扫描手机连接码",25));state=Ui.text(this,"将控制台中的二维码放入取景框",15);body.addView(state);preview=new SurfaceView(this);body.addView(preview,new LinearLayout.LayoutParams(-1,0,1));preview.getHolder().addCallback(this);Ui.secondary(this,body,"返回，粘贴连接码",v->finish());setContentView(body); }
    public void surfaceCreated(SurfaceHolder holder) { open(); }
    public void surfaceChanged(SurfaceHolder holder,int format,int width,int height) { }
    public void surfaceDestroyed(SurfaceHolder holder) { close(); }
    private void open() {
        if(camera!=null||!preview.getHolder().getSurface().isValid())return;
        if(checkSelfPermission(android.Manifest.permission.CAMERA)!=android.content.pm.PackageManager.PERMISSION_GRANTED) { requestPermissions(new String[]{android.Manifest.permission.CAMERA},72);return; }
        try { camera=Camera.open();Camera.Parameters p=camera.getParameters();Camera.Size best=null;for(Camera.Size s:p.getSupportedPreviewSizes())if(s.width<=1280&&(best==null||s.width>best.width))best=s;if(best!=null)p.setPreviewSize(best.width,best.height);if(p.getSupportedFocusModes().contains(Camera.Parameters.FOCUS_MODE_CONTINUOUS_PICTURE))p.setFocusMode(Camera.Parameters.FOCUS_MODE_CONTINUOUS_PICTURE);camera.setParameters(p);camera.setDisplayOrientation(90);camera.setPreviewDisplay(preview.getHolder());active=true;camera.setPreviewCallback(this::frame);camera.startPreview(); }
        catch(Exception e) { close();state.setText("暂时无法打开相机，可以返回粘贴连接码"); }
    }
    private void frame(byte[] data,Camera source) {
        long now=SystemClock.elapsedRealtime();if(!active||data==null||now-lastFrame<350||!decoding.compareAndSet(false,true))return;lastFrame=now;Camera.Size size=source.getParameters().getPreviewSize();byte[] luminance=Arrays.copyOf(data,size.width*size.height);
        try { worker.execute(()->{try { Map<DecodeHintType,Object> hints=new EnumMap<>(DecodeHintType.class);hints.put(DecodeHintType.TRY_HARDER,Boolean.TRUE);Result[] results=new com.google.zxing.multi.qrcode.QRCodeMultiReader().decodeMultiple(new BinaryBitmap(new HybridBinarizer(new PlanarYUVLuminanceSource(luminance,size.width,size.height,0,0,size.width,size.height,false))),hints);for(Result result:results) { String code=result.getText();try { new ProductCrypto.Invitation(code); }catch(Exception ignored) { continue; }runOnUiThread(()->{if(!active||isFinishing())return;active=false;setResult(RESULT_OK,new Intent().putExtra("connection_code",code));finish();});break; } }catch(Exception ignored) { }finally { decoding.set(false); }}); }catch(RejectedExecutionException ignored) { decoding.set(false); }
    }
    private void close() { active=false;if(camera!=null) { camera.setPreviewCallback(null);try { camera.stopPreview(); }catch(Exception ignored) { }camera.release();camera=null; } }
    @Override public void onRequestPermissionsResult(int request,String[] permissions,int[] grants) { super.onRequestPermissionsResult(request,permissions,grants);if(request==72&&grants.length>0&&grants[0]==android.content.pm.PackageManager.PERMISSION_GRANTED)open();else state.setText("未授权相机，可以返回粘贴连接码"); }
    @Override protected void onResume() { super.onResume();if(preview!=null&&preview.getHolder().getSurface().isValid())open(); }
    @Override protected void onPause() { close();super.onPause(); }
    @Override protected void onDestroy() { worker.shutdownNow();super.onDestroy(); }
}
