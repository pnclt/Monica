package com.monica.agent;

import android.app.*;
import android.content.*;
import android.content.pm.*;
import android.os.*;
import android.provider.Settings;
import android.view.inputmethod.InputMethodManager;
import android.widget.*;
import org.json.*;
import java.util.*;

/** Phone-side collection and execution only; no task planner, scheduler or model connection. */
public final class DeveloperToolsActivity extends Activity {
    private final Handler handler=new Handler(Looper.getMainLooper());
    private TextView status;
    private Spinner apps;
    private EditText input;
    private CheckBox detached;
    private final List<String> packages=new ArrayList<>();
    private final Runnable refresh=new Runnable() { public void run() { update();handler.postDelayed(this,1500); } };
    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);UsbState.get(this);
        if(!getSharedPreferences("executor",0).getBoolean("agent_settings_retired",false)) {
            getSharedPreferences("model",0).edit().clear().commit();getSharedPreferences("resume",0).edit().clear().commit();
            getSharedPreferences("executor",0).edit().putBoolean("agent_settings_retired",true).commit();
        }
        LinearLayout body=Ui.column(this);ScrollView scroll=new ScrollView(this);scroll.addView(body);setContentView(scroll);
        body.addView(Ui.text(this,"Monica 手机执行器",27));
        body.addView(Ui.text(this,"采集数据与执行指令 · 任务规划和调度交给外部Agent",15));
        status=Ui.text(this,"",14);body.addView(status);
        Ui.button(this,body,"私有云配对与连接",v->startActivity(new Intent(this,RelaySettingsActivity.class)));
        Ui.button(this,body,"开启无障碍手机控制",v->startActivity(new Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS)));
        Ui.button(this,body,"启用 Monica 中文输入",v->startActivity(new Intent(Settings.ACTION_INPUT_METHOD_SETTINGS)));
        Ui.button(this,body,"选择 Monica 中文输入",v->((InputMethodManager)getSystemService(INPUT_METHOD_SERVICE)).showInputMethodPicker());
        Ui.button(this,body,"通知采集与设置",v->startActivity(new Intent(this,NotificationSettingsActivity.class)));
        Ui.button(this,body,"本地 OCR / OpenCV 识别",v->startActivity(new Intent(this,VisionTestActivity.class)));
        Ui.button(this,body,"本地页面规则库",v->startActivity(new Intent(this,RuleLibraryActivity.class)));
        body.addView(Ui.text(this,"手动执行检查",21));apps=new Spinner(this);loadApps();body.addView(apps);
        detached=new CheckBox(this);detached.setText("本次手动控制要求USB断开且无线调试关闭");body.addView(detached);
        input=new EditText(this);input.setText("Monica 手机端中文输入测试");input.setMinLines(2);body.addView(input);
        body.addView(Ui.text(this,"控制面板可截图、点击、上滑和输入。已有草稿保留。单条指令仍做权限、前台App及截图校验。",14));
        Ui.button(this,body,"打开目标 App 与控制面板",v->openTarget());
        Ui.button(this,body,"停止当前控制",v->{AgentAccessibilityService s=AgentAccessibilityService.instance;if(s!=null)s.stopAll("用户停止执行器控制");});
        body.addView(Ui.text(this,"原生能力回归",21));
        Ui.button(this,body,"连接状态验证四项能力",v->probe(false));
        Ui.button(this,body,"拔线后验证四项能力",v->probe(true));
        body.addView(Ui.text(this,"手机主动连接私有云，不提供入站控制端口；单条操作由已授权外部Agent请求，不调用模型或执行手机任务循环。",14));
    }
    private void loadApps() {
        List<String> names=new ArrayList<>();packages.add(getPackageName());names.add("本机能力测试页");packages.add("com.android.settings");names.add("系统设置");
        List<ResolveInfo> installed=getPackageManager().queryIntentActivities(new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER),0);
        installed.sort((a,b)->a.loadLabel(getPackageManager()).toString().compareTo(b.loadLabel(getPackageManager()).toString()));
        for(ResolveInfo info:installed) { String pkg=info.activityInfo.packageName;if(packages.contains(pkg))continue;packages.add(pkg);names.add(info.loadLabel(getPackageManager())+" · "+pkg); }
        apps.setAdapter(new ArrayAdapter<String>(this,android.R.layout.simple_spinner_dropdown_item,names));
    }
    private void openTarget() {
        try {
            AgentAccessibilityService s=AgentAccessibilityService.instance;if(s==null||!ServiceAccess.enabled(this))throw new IllegalStateException("请开启无障碍服务");
            String pkg=packages.get(apps.getSelectedItemPosition());Intent intent=pkg.equals(getPackageName())?new Intent(this,TaskPracticeActivity.class):getPackageManager().getLaunchIntentForPackage(pkg);
            if(intent==null)throw new IllegalStateException("目标App无启动入口");if(detached.isChecked())UsbState.get(this).requireDetached(SystemClock.elapsedRealtime());
            s.stopAll("开始本地执行检查");RunRecord record=new RunRecord(this,detached.isChecked()?"manual_detached":"manual");getSharedPreferences("agent",0).edit().putString("last_run",record.id).apply();
            s.controller.arm(pkg,record);s.panel.setInput(input.getText().toString());startActivity(intent);handler.postDelayed(()->{if(AgentAccessibilityService.instance==s&&s.controller.isArmed())s.panel.show();},700);
        }catch(Exception e) { Toast.makeText(this,e.getMessage(),Toast.LENGTH_LONG).show(); }
    }
    private void probe(boolean disconnected) {
        try {
            AgentAccessibilityService s=AgentAccessibilityService.instance;if(s==null||!ServiceAccess.enabled(this))throw new IllegalStateException("请开启无障碍服务");s.stopAll("进入原生能力检查");
            if(disconnected)UsbState.get(this).requireDetached(SystemClock.elapsedRealtime());startActivity(new Intent(this,PracticeActivity.class).putExtra("mode",disconnected?"detached":"connected"));
        }catch(Exception e) { Toast.makeText(this,e.getMessage(),Toast.LENGTH_LONG).show(); }
    }
    private void update() {
        try {
            JSONObject n=MonitorController.status(this);AgentAccessibilityService s=AgentAccessibilityService.instance;
            status.setText("模式：手机执行器\n无障碍："+(s!=null&&ServiceAccess.enabled(this)?"已连接":"未开启")+"\n通知采集："+n.optString("state")+"\n云端连接："+RelayConnectionService.status+"\n本地模型与任务规划：已停用");
        }catch(Exception e) { status.setText("状态读取失败"); }
    }
    @Override protected void onResume() { super.onResume();handler.post(refresh); }
    @Override protected void onPause() { handler.removeCallbacks(refresh);super.onPause(); }
}
