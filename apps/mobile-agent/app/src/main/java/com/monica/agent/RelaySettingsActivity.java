package com.monica.agent;

import android.app.*;
import android.content.*;
import android.os.*;
import android.text.InputType;
import android.widget.*;
import org.json.*;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.*;

/** Explicit owner pairing and connection controls. Secrets are never shown in status or logs. */
public final class RelaySettingsActivity extends Activity {
    private final ExecutorService network=Executors.newSingleThreadExecutor();
    private final Handler handler=new Handler(Looper.getMainLooper());
    private TextView status;private EditText url,code,name,ca,packages;private CheckBox allowHttp;private Button pair;
    private final Runnable refresh=new Runnable() { public void run() { update();handler.postDelayed(this,1500); } };
    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);LinearLayout body=Ui.column(this);ScrollView scroll=new ScrollView(this);scroll.addView(body);setContentView(scroll);
        body.addView(Ui.text(this,"私有云配对与连接",25));body.addView(Ui.text(this,"手机主动连接Relay，默认HTTPS/WSS；HTTP/WS仅在明确勾选测试模式后使用，无传输加密。模型与任务规划仍在外部Agent，配对凭据加密保存在手机。",14));
        status=Ui.text(this,"",14);body.addView(status);
        url=field(body,"服务地址（默认HTTPS，可带/monica，不含/v1）",true);allowHttp=new CheckBox(this);allowHttp.setText("允许 HTTP 测试连接（无传输加密）");allowHttp.setSaveEnabled(false);allowHttp.setChecked(false);body.addView(allowHttp);code=field(body,"一次性配对码",true);code.setInputType(InputType.TYPE_CLASS_TEXT|InputType.TYPE_TEXT_VARIATION_PASSWORD);
        name=field(body,"设备名称",true);name.setText(Build.MODEL);packages=field(body,"允许控制的App包名，逗号分隔",false);packages.setText("com.tencent.mm,com.monica.agent");
        ca=field(body,"可信CA：PEM或base64 DER；公网可信HTTPS或HTTP测试留空",false);ca.setMaxLines(3);
        try {
            RelayConfig current=RelayConfig.load(this);if(current!=null) { url.setText(current.baseUrl);packages.setText(current.packages);ca.setText(current.ca);allowHttp.setChecked(current.allowInsecureHttp); }
            else try(InputStream in=getAssets().open("relay-dev-ca.pem");ByteArrayOutputStream out=new ByteArrayOutputStream()) { byte[] b=new byte[2048];int n;while((n=in.read(b))!=-1)out.write(b,0,n);ca.setText(new String(out.toByteArray(),StandardCharsets.US_ASCII)); }catch(FileNotFoundException ignored) { }
        }catch(Exception e) { Toast.makeText(this,"旧配对配置无法读取，请清除后重新配对",Toast.LENGTH_LONG).show(); }
        pair=Ui.button(this,body,"配对设备",v->pair());
        Ui.button(this,body,"启动云端连接",v->startConnection());
        Ui.button(this,body,"停止云端连接",v->RelayConnectionService.stopNow(this));
        Ui.button(this,body,"解除配对",v->new AlertDialog.Builder(this).setMessage("清除设备凭据和待上传事件/指令账本；原通知调试日志保留。之后需要新配对码。").setNegativeButton("取消",null).setPositiveButton("解除配对",(d,w)->{
            RelayConnectionService.stopNow(this);getSharedPreferences("relay",0).edit().clear().commit();RelayStore.get(this).resetPairing();pair.setEnabled(true);code.setText("");allowHttp.setChecked(false);url.setText("");ca.setText("");update();
        }).show());
        body.addView(Ui.text(this,"本地停止连接会撤销当前控制会话。服务端可撤销身份/租约；合法凭据也不能绕过锁屏、撤权、来源帧和已有草稿检查。",13));
    }
    private EditText field(LinearLayout body,String hint,boolean single) { EditText v=new EditText(this);v.setHint(hint);v.setSingleLine(single);v.setSaveEnabled(false);body.addView(v);return v; }
    private void pair() {
        try {
            if(RelayConfig.load(this)!=null)throw new IllegalStateException("已配对；更换服务前请先解除配对");
            RelayConfig draft=new RelayConfig(url.getText().toString(),"","",ca.getText().toString(),packages.getText().toString(),allowHttp.isChecked());String pairing=code.getText().toString().trim(),deviceName=name.getText().toString().trim();
            if(pairing.isEmpty()||pairing.length()>512||deviceName.isEmpty()||deviceName.length()>200)throw new IllegalArgumentException("配对码或设备名称格式不正确");String pairingTicket=RelayStore.get(this).beginPairing();pair.setEnabled(false);status.setText("配对中……");
            network.execute(()->{
                try {
                    okhttp3.OkHttpClient client=draft.client();JSONObject reply;
                    try { reply=RelayConfig.post(client,draft.baseUrl+"/v1/enrollment/claim",Json.obj("protocol",RelayConfig.PROTOCOL,"pairing_code",pairing,"install_id",RelayStore.get(this).installId(),"device_name",deviceName),null); }
                    finally { client.connectionPool().evictAll();client.dispatcher().executorService().shutdown(); }
                    if(!RelayConfig.PROTOCOL.equals(reply.getString("protocol"))||!reply.getString("device_id").matches("[A-Za-z0-9][A-Za-z0-9_.-]{0,95}"))throw new IllegalStateException("配对回复身份不匹配");
                    RelayConfig paired=new RelayConfig(draft.baseUrl,reply.getString("device_id"),reply.getString("device_credential"),draft.ca,draft.packages,draft.allowInsecureHttp);
                    handler.post(()->{
                        if(isFinishing()||isDestroyed()||!RelayStore.get(this).pairingCurrent(pairingTicket))return;
                        try { paired.save(this);if(!RelayStore.get(this).activatePairing(pairingTicket,paired.deviceId))throw new IllegalStateException("配对代次已改变");code.setText("");pair.setEnabled(true);update();Toast.makeText(this,"配对成功，可以启动连接",Toast.LENGTH_LONG).show(); }
                        catch(Exception error) { getSharedPreferences("relay",0).edit().clear().commit();pair.setEnabled(true);status.setText("配对状态保存失败，请重新配对"); }
                    });
                }catch(Exception e) { handler.post(()->{if(isFinishing()||isDestroyed()||!RelayStore.get(this).pairingCurrent(pairingTicket))return;pair.setEnabled(true);status.setText("配对失败：请检查服务地址、传输配置与配对码。响应丢失时请管理员重新配对；未自动重试。");}); }
            });
        }catch(Exception e) { Toast.makeText(this,e.getMessage(),Toast.LENGTH_LONG).show(); }
    }
    private void startConnection() {
        try { if(RelayConfig.load(this)==null)throw new IllegalStateException("请先配对");if(Build.VERSION.SDK_INT>=33&&checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS)!=android.content.pm.PackageManager.PERMISSION_GRANTED)requestPermissions(new String[]{android.Manifest.permission.POST_NOTIFICATIONS},31);startForegroundService(new Intent(this,RelayConnectionService.class)); }
        catch(Exception e) { Toast.makeText(this,e.getMessage(),Toast.LENGTH_LONG).show(); }
    }
    private void update() { try { RelayConfig cfg=RelayConfig.load(this);status.setText("设备："+(cfg==null?"未配对":cfg.deviceId)+"\n传输："+(cfg==null?"尚未配置":cfg.baseUrl.startsWith("http:")?"HTTP/WS测试（无传输加密）":"HTTPS/WSS")+"\n连接："+RelayConnectionService.status+"\n待上传异常："+RelayStore.get(this).meta("storage_error","无")); }catch(Exception e) { status.setText("配对配置读取失败"); } }
    @Override protected void onResume() { super.onResume();handler.post(refresh); }
    @Override protected void onPause() { handler.removeCallbacks(refresh);super.onPause(); }
    @Override protected void onDestroy() { network.shutdown();super.onDestroy(); }
}
