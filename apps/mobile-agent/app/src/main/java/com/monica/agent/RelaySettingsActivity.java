package com.monica.agent;
import android.app.*;
import android.content.*;
import android.os.*;
import android.text.InputType;
import android.widget.*;
import org.json.*;
import java.util.concurrent.*;

/** QR/paste initialization, pinned RSA enrollment and an explicit HTTP boundary. */
public final class RelaySettingsActivity extends Activity {
    private final ExecutorService network=Executors.newSingleThreadExecutor();private EditText code,ca;private TextView status;private Button connect;private CheckBox consent;
    @Override public void onCreate(Bundle state) { super.onCreate(state);render(); }
    private void render() {
        LinearLayout body=Ui.column(this);ScrollView scroll=new ScrollView(this);scroll.addView(body);setContentView(scroll);body.addView(Ui.text(this,"连接手机",27));status=Ui.text(this,"",14);status.setVisibility(android.view.View.GONE);status.addTextChangedListener(new android.text.TextWatcher() { public void beforeTextChanged(CharSequence s,int start,int count,int after) { }public void onTextChanged(CharSequence s,int start,int before,int count) { status.setVisibility(s.length()==0?android.view.View.GONE:android.view.View.VISIBLE); }public void afterTextChanged(android.text.Editable s) { } });body.addView(status);
        RelayConfig current=null;try { current=RelayConfig.load(this); }catch(Exception ignored) { }
        if(current!=null) {
            LinearLayout details=Ui.card(this,body);details.addView(Ui.text(this,"连接已初始化",20));details.addView(Ui.text(this,current.baseUrl,14));details.addView(Ui.text(this,"✓ RSA身份已验证 · "+(current.baseUrl.startsWith("http:")?"HTTP内容明文":"HTTPS传输加密")+"\n设备密钥由Android安全保存，不会上传。",14));
            if(current.baseUrl.startsWith("http:"))body.addView(Ui.text(this,"当前为HTTP：消息已签名并固定服务身份；内容和网页登录流量没有传输加密，无法防止主动中间人替换HTTP网页代码。",14));
            Ui.primary(this,body,"连接服务",v->startConnection());Ui.secondary(this,body,"断开连接",v->{RelayConnectionService.stopNow(this);status.setText("已断开连接");});
            Ui.danger(this,body,"重新初始化",v->new AlertDialog.Builder(this).setTitle("解除当前连接？").setMessage("清除本机连接与待上传队列。历史本地日志保留，需要新连接码。不删除其他手机数据。").setNegativeButton("取消",null).setPositiveButton("解除连接",(d,w)->{try { RelayConfig cfg=RelayConfig.load(this);RelayConnectionService.stopNow(this);if(cfg!=null)ProductKeys.delete(cfg.keyAlias);ProductEnrollment.cancelPending(this);getSharedPreferences("relay",0).edit().clear().commit();getSharedPreferences("product",0).edit().clear().commit();RelayStore.get(this).resetPairing();render(); }catch(Exception e) { status.setText("解除失败，请重试"); }}).show());return;
        }
        body.addView(Ui.text(this,"在控制台添加手机，扫描连接二维码即可。连接码5分钟内有效。",16));LinearLayout form=Ui.card(this,body);Ui.primary(this,form,"扫描连接二维码",v->startActivityForResult(new Intent(this,QrScanActivity.class),71));form.addView(Ui.text(this,"或粘贴连接码",14));
        code=new EditText(this);code.setHint("粘贴MONICA2连接码");code.setInputType(InputType.TYPE_CLASS_TEXT|InputType.TYPE_TEXT_VARIATION_PASSWORD|InputType.TYPE_TEXT_FLAG_MULTI_LINE);code.setMinLines(2);code.setMaxLines(2);code.setVerticalScrollBarEnabled(true);code.setSaveEnabled(false);form.addView(code);Ui.productField(this,code);
        consent=new CheckBox(this);consent.setText("使用HTTP时，我已了解内容无传输加密");consent.setTextSize(13);consent.setButtonTintList(android.content.res.ColorStateList.valueOf(Ui.PURPLE));consent.setPadding(0,Ui.dp(this,8),0,Ui.dp(this,8));consent.setSaveEnabled(false);form.addView(consent);connect=Ui.primary(this,form,"连接并初始化",v->enroll());
        ca=new EditText(this);ca.setHint("可信CA PEM或base64 DER（HTTP留空）");ca.setSaveEnabled(false);ca.setMaxLines(3);ca.setVisibility(android.view.View.GONE);Ui.link(this,body,"高级：私有HTTPS证书",v->ca.setVisibility(ca.getVisibility()==android.view.View.GONE?android.view.View.VISIBLE:android.view.View.GONE));body.addView(ca);Ui.productField(this,ca);
        TextView boundary=Ui.text(this,"RSA验证身份，HTTP内容仍为明文；HTTP网页登录和下载的网页代码也不受传输加密保护。",13);boundary.setTextColor(android.graphics.Color.rgb(113,115,131));body.addView(boundary);
    }
    private void enroll() {
        try { if(RelayConfig.load(this)!=null)throw new IllegalStateException("手机已初始化");String connectionCode=code.getText().toString().trim(),trustedCa=ca.getText().toString().trim();ProductCrypto.Invitation invite=new ProductCrypto.Invitation(connectionCode);if(invite.http&&!consent.isChecked())throw new IllegalArgumentException("请先确认HTTP传输说明");RelayEndpoint.checkCa(invite.base,trustedCa);connect.setEnabled(false);status.setText("正在生成手机密钥并验证服务身份…");
            network.execute(()->{try { ProductEnrollment enrollment=ProductEnrollment.prepare(this,connectionCode,Build.MODEL);RelayConfig cfg=enrollment.register(trustedCa);runOnUiThread(()->{if(isFinishing()||isDestroyed()||!RelayStore.get(this).pairingCurrent(enrollment.ticket))return;try { cfg.save(this);if(!RelayStore.get(this).activatePairing(enrollment.ticket,cfg.deviceId))throw new IllegalStateException();getSharedPreferences("enrollment-v2",0).edit().clear().commit();getSharedPreferences("product",0).edit().putBoolean("control_paused",false).commit();code.setText("");java.util.HashSet<String> notificationApps=new java.util.HashSet<>(java.util.Arrays.asList(cfg.packages.split(",")));notificationApps.remove(getPackageName());notificationApps.remove("");new MonitorSettings(this).savePackages(notificationApps);startConnection();render(); }catch(Exception e) { status.setText("连接保存失败，请重新初始化");connect.setEnabled(true); }}); }catch(Exception e) { runOnUiThread(()->{if(isFinishing()||isDestroyed())return;status.setText(e instanceof SecurityException?"服务身份或消息验签失败，已拒绝连接":"初始化未完成。请检查网络和连接码；回复丢失可用同一码重试。不会切换为旧认证方式。");connect.setEnabled(true);}); }});
        }catch(Exception e) { Toast.makeText(this,e.getMessage(),Toast.LENGTH_LONG).show(); }
    }
    private void startConnection() { try { if(Build.VERSION.SDK_INT>=33&&checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS)!=android.content.pm.PackageManager.PERMISSION_GRANTED)requestPermissions(new String[]{android.Manifest.permission.POST_NOTIFICATIONS},31);startForegroundService(new Intent(this,RelayConnectionService.class));status.setText("正在连接；请返回首页完成手机授权"); }catch(Exception e) { status.setText("连接暂时无法启动，请重试"); } }
    @Override protected void onActivityResult(int request,int result,Intent data) { super.onActivityResult(request,result,data);if(request==71&&result==RESULT_OK&&data!=null&&code!=null) { code.setText(data.getStringExtra("connection_code"));status.setText("已读取连接码，请确认传输说明后初始化"); } }
    @Override protected void onDestroy() { network.shutdown();super.onDestroy(); }
}
