package com.monica.agent;
import android.app.*;
import android.content.*;
import android.os.*;
import android.provider.Settings;
import android.view.inputmethod.InputMethodManager;
import android.widget.*;
import org.json.*;
import java.util.*;

/** Consumer home: explicit connection, permissions and local pause; never task planning. */
public final class MainActivity extends Activity {
    private final Handler handler=new Handler(Looper.getMainLooper());private TextView state,permissions,activity,streamState;private Button pause,accessButton,notificationButton,inputButton,streamButton;private RelayConfig cfg;
    private final Runnable refresh=new Runnable() { public void run() { update();handler.postDelayed(this,2000); } };
    @Override public void onCreate(Bundle saved) { super.onCreate(saved);UsbState.get(this);getSharedPreferences("model",0).edit().clear().commit();getSharedPreferences("resume",0).edit().clear().commit();getSharedPreferences("executor",0).edit().putBoolean("agent_settings_retired",true).commit(); }
    private void render() {
        state=null;pause=null;activity=null;streamState=null;streamButton=null;
        LinearLayout body=Ui.column(this);ScrollView scroll=new ScrollView(this);scroll.addView(body);setContentView(scroll);body.addView(Ui.text(this,"Monica",32));
        try { cfg=RelayConfig.load(this); }catch(Exception ignored) { cfg=null; }
        if(cfg==null) {
            body.addView(Ui.text(this,"让手机与你的助理连接",24));body.addView(Ui.text(this,"扫描控制台连接码，让助理在你的授权范围内帮忙。你随时可以暂停。",16));Ui.primary(this,body,"连接我的手机",v->startActivity(new Intent(this,RelaySettingsActivity.class)));
        } else {
            state=Ui.text(this,"",23);body.addView(state);body.addView(Ui.text(this,"RSA身份已验证 · "+(cfg.baseUrl.startsWith("http:")?"HTTP内容明文":"HTTPS传输加密"),14));body.addView(Ui.text(this,"连接服务："+cfg.baseUrl,14));
            pause=Ui.primary(this,body,"",v->{boolean stopped=!paused(this);getSharedPreferences("product",0).edit().putBoolean("control_paused",stopped).commit();AgentAccessibilityService service=AgentAccessibilityService.instance;if(service!=null)service.stopAll(stopped?"用户暂停远程控制":"用户恢复连接，需新观察");else RelayConnectionService.localStopped("本地控制状态变化");if(!stopped)startConnection();update();});
            Ui.link(this,body,"连接与设置",v->startActivity(new Intent(this,RelaySettingsActivity.class)));
        }
        LinearLayout permissionCard=Ui.card(this,body);TextView permissionTitle=Ui.text(this,"手机授权",20);permissionCard.addView(permissionTitle);permissions=Ui.text(this,"",13);permissionCard.addView(permissions);LinearLayout rows=new LinearLayout(this);rows.setOrientation(LinearLayout.VERTICAL);permissionCard.addView(rows);if(cfg!=null)rows.setVisibility(android.view.View.GONE);permissionTitle.setOnClickListener(v->{boolean show=rows.getVisibility()!=android.view.View.VISIBLE;rows.setVisibility(show?android.view.View.VISIBLE:android.view.View.GONE);permissionTitle.setText(show?"手机授权  ▴":"手机授权  ▾");});
        accessButton=Ui.secondary(this,rows,"",v->startActivity(new Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS)));
        notificationButton=Ui.secondary(this,rows,"",v->startActivity(new Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS)));
        inputButton=Ui.secondary(this,rows,"",v->new AlertDialog.Builder(this).setTitle("中文输入授权").setMessage("先在系统设置启用Monica中文输入，再从键盘选择器选中。可随时切回原键盘；密码和已有草稿不会被覆盖。").setNegativeButton("选择键盘",(d,w)->((InputMethodManager)getSystemService(INPUT_METHOD_SERVICE)).showInputMethodPicker()).setPositiveButton("启用输入法",(d,w)->startActivity(new Intent(Settings.ACTION_INPUT_METHOD_SETTINGS))).show());
        if(cfg!=null) {
            LinearLayout streamCard=Ui.card(this,body);streamCard.addView(Ui.text(this,"远程画面与控制",20));streamState=Ui.text(this,"",14);streamCard.addView(streamState);streamButton=Ui.secondary(this,streamCard,"停止当前画面",v->{ScreenStreamService.stopAll("user_stopped");update();});streamCard.addView(Ui.text(this,"首次开启手机控制和通知访问后，日常网页查看画面、点击和输入无需再次确认。默认使用无障碍截图，约每秒1–2帧；只在授权App、解锁且有效会话中传输。暂停可随时停止。",13));
            LinearLayout appsCard=Ui.card(this,body);appsCard.addView(Ui.text(this,"授权App",20));appsCard.addView(Ui.text(this,appNames(cfg.packages),16));Ui.link(this,appsCard,"管理授权范围",v->allowedApps());LinearLayout recent=Ui.card(this,body);recent.addView(Ui.text(this,"最近活动",20));activity=Ui.text(this,"",14);recent.addView(activity);
        }
        Ui.link(this,body,"高级",v->new AlertDialog.Builder(this).setItems(new String[]{"本地视觉与执行检查","通知采集设置","系统投屏（高级）"},(d,w)->{if(w==2)new AlertDialog.Builder(this).setTitle("系统投屏（可选）").setMessage("普通画面和控制无需此授权。更高帧率的系统投屏仍需Android逐次确认；结束或断开后需重新授权，请选择整个屏幕。").setNegativeButton("返回",null).setPositiveButton("继续系统授权",(a,b)->startActivity(new Intent(this,ScreenConsentActivity.class))).show();else startActivity(new Intent(this,w==0?DeveloperToolsActivity.class:NotificationSettingsActivity.class));}).setNegativeButton("返回",null).show());update();
    }
    static boolean paused(Context c) { return c.getSharedPreferences("product",0).getBoolean("control_paused",false); }
    private void startConnection() { try { if(Build.VERSION.SDK_INT>=33&&checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS)!=android.content.pm.PackageManager.PERMISSION_GRANTED)requestPermissions(new String[]{android.Manifest.permission.POST_NOTIFICATIONS},31);RelayConnectionIntent.enableAndStart(this); }catch(Exception e) { Toast.makeText(this,"暂时无法连接，请在连接设置重试",Toast.LENGTH_LONG).show(); } }
    private String label(String pkg) { if(pkg.equals(getPackageName()))return "Monica 执行器";if(pkg.equals("com.tencent.mm"))return "微信";try { return getPackageManager().getApplicationLabel(getPackageManager().getApplicationInfo(pkg,0)).toString(); }catch(Exception e) { return pkg; } }
    private String appNames(String packages) { StringJoiner out=new StringJoiner("、");for(String p:packages.split(","))if(!p.isEmpty())out.add(label(p));return out.length()==0?"暂无本机授权App":out.toString(); }
    private void allowedApps() {
        try { final RelayConfig current=RelayConfig.load(this);JSONArray grants=current.grantedPackages;String[] labels=new String[grants.length()],pkgs=new String[grants.length()];boolean[] checked=new boolean[grants.length()];for(int i=0;i<pkgs.length;i++) { pkgs[i]=grants.getString(i);labels[i]=label(pkgs[i]);checked[i]=current.permits(pkgs[i]); }
            new AlertDialog.Builder(this).setTitle("允许此手机操作的App").setMultiChoiceItems(labels,checked,(d,w,on)->checked[w]=on).setNegativeButton("取消",null).setPositiveButton("保存",(d,w)->{try { StringJoiner out=new StringJoiner(",");for(int i=0;i<pkgs.length;i++)if(checked[i])out.add(pkgs[i]);JSONObject json=current.json();json.put("packages",out.toString());new RelayConfig(json).save(this);AgentAccessibilityService s=AgentAccessibilityService.instance;if(s!=null)s.stopAll("本机授权App已变更");else RelayConnectionService.localStopped("本机授权已变更");render(); }catch(Exception e) { Toast.makeText(this,"授权保存失败",Toast.LENGTH_LONG).show(); }}).show();
        }catch(Exception e) { Toast.makeText(this,"授权读取失败",Toast.LENGTH_LONG).show(); }
    }
    private void update() {
        boolean access=ServiceAccess.enabled(this)&&AgentAccessibilityService.instance!=null;String selected=Settings.Secure.getString(getContentResolver(),Settings.Secure.DEFAULT_INPUT_METHOD);boolean ime=selected!=null&&selected.startsWith(getPackageName()+"/");
        boolean notifications=MonitorController.hasAccess(this);if(permissions!=null)permissions.setText((access?"✓ 手机控制已开启":"手机控制待开启")+" · "+(notifications?"✓ 通知已开启":"通知待开启")+"\n"+(ime?"✓ 中文输入已选中":"中文输入待选择"));if(accessButton!=null)Ui.permissionState(this,accessButton,"手机控制",access);if(notificationButton!=null)Ui.permissionState(this,notificationButton,"通知访问",notifications);if(inputButton!=null)Ui.permissionState(this,inputButton,"中文输入",ime);
        if(state!=null) { boolean stopped=paused(this),remote=RelayConnectionService.instance!=null&&RelayConnectionService.instance.serverPaused;state.setText(remote?"工作台已暂停 · 需在工作台恢复":stopped?"本机已暂停控制":RelayConnectionService.instance!=null&&RelayConnectionService.instance.generation>0?"手机已连接":"等待连接");state.setTextColor(remote||stopped?Ui.PURPLE:Ui.GREEN);pause.setText(stopped?"恢复本机控制":"暂停本机控制");Ui.styleButton(this,pause,stopped?0:2); }
        if(activity!=null)try { activity.setText(RelayStore.get(this).recentSummary()); }catch(Exception e) { activity.setText("暂时无法读取活动"); }
        RelayConnectionService connected=RelayConnectionService.instance;boolean streaming=connected!=null&&connected.screen.active()||(ScreenStreamService.instance!=null&&ScreenStreamService.instance.streaming());
        if(streamState!=null)streamState.setText(streaming?(ScreenStreamService.ready()?"系统投屏中":"画面传输中 · 无障碍截图"):access?"画面已就绪 · 在网页发起连接即可": "请先在手机授权中开启手机控制");if(streamButton!=null) { streamButton.setEnabled(streaming||ScreenStreamService.ready());streamButton.setText(ScreenStreamService.ready()?"停止系统投屏":"停止当前画面");Ui.styleButton(this,streamButton,2); }
    }
    @Override protected void onResume() { super.onResume();RelayConnectionIntent.restoreIfEnabled(this);render();RelayConnectionService.permissionsChanged();handler.post(refresh); }
    @Override protected void onPause() { handler.removeCallbacks(refresh);super.onPause(); }
}
