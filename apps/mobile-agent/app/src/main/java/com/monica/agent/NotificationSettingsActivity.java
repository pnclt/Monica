package com.monica.agent;

import android.app.*;
import android.content.Intent;
import android.os.*;
import android.provider.Settings;
import android.widget.*;
import org.json.*;
import java.util.*;

/** Reuses the notification project's parser, controls and private journal; no public broadcast. */
public final class NotificationSettingsActivity extends Activity {
    private TextView state,preview;
    private final Handler handler=new Handler(Looper.getMainLooper());
    private final Runnable refresh=this::update;
    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);LinearLayout body=Ui.column(this);ScrollView scroll=new ScrollView(this);scroll.addView(body);setContentView(scroll);
        body.addView(Ui.text(this,"通知采集",25));body.addView(Ui.text(this,"复用通知工程的系统监听、正文/群聊解析和本地日志。通知更新不等于一条新聊天消息。已配对的通知按授权进入上传队列，连接云端后上传；未配对或旧绑定事件仅保留本地日志。",14));
        state=Ui.text(this,"",14);body.addView(state);
        Ui.button(this,body,"授权通知使用权",v->startActivity(new Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS)));
        Ui.button(this,body,"开启监听服务",v->control(()->MonitorController.setServiceEnabled(this,true)));
        Ui.button(this,body,"停止监听服务",v->control(()->MonitorController.setServiceEnabled(this,false)));
        Ui.button(this,body,"选择采集 App",v->choose());
        Ui.button(this,body,"仅采集微信",v->control(()->MonitorController.changePackages(this,"packages_set","com.tencent.mm")));
        MonitorSettings settings=new MonitorSettings(this);
        Switch record=new Switch(this);record.setText("记录通知事件");record.setChecked(settings.isEnabled());record.setOnCheckedChangeListener((b,on)->control(()->MonitorController.setRecording(this,on)));body.addView(record);
        Switch content=new Switch(this);content.setText("包含标题和正文");content.setChecked(settings.includesContent());content.setOnCheckedChangeListener((b,on)->control(()->MonitorController.setContent(this,on)));body.addView(content);
        Ui.button(this,body,"刷新日志",v->update());
        Ui.button(this,body,"导出日志",v->startActivityForResult(new Intent(Intent.ACTION_CREATE_DOCUMENT).setType("application/x-ndjson").addCategory(Intent.CATEGORY_OPENABLE).putExtra(Intent.EXTRA_TITLE,"monica-executor-notifications.jsonl"),17));
        preview=Ui.text(this,"",12);preview.setTextIsSelectable(true);body.addView(preview);
    }
    private interface Action { void run() throws Exception; }
    private void control(Action action) { try { action.run();update(); }catch(Exception e) { Toast.makeText(this,e.getMessage(),Toast.LENGTH_LONG).show(); } }
    private void choose() {
        try {
            JSONArray apps=MonitorController.apps(this,"");String[] names=new String[apps.length()];boolean[] selected=new boolean[apps.length()];Set<String> values=new HashSet<>(new MonitorSettings(this).packages());
            for(int i=0;i<apps.length();i++) { JSONObject app=apps.getJSONObject(i);names[i]=app.getString("label")+" · "+app.getString("package");selected[i]=app.getBoolean("selected"); }
            new AlertDialog.Builder(this).setTitle("只记录选中的App").setMultiChoiceItems(names,selected,(dialog,index,on)->{
                try { String pkg=apps.getJSONObject(index).getString("package");if(on)values.add(pkg);else values.remove(pkg); }catch(Exception ignored) { }
            }).setPositiveButton("保存",(dialog,which)->control(()->MonitorController.changePackages(this,"packages_set",String.join(",",values)))).setNegativeButton("取消",null).show();
        }catch(Exception e) { Toast.makeText(this,e.getMessage(),Toast.LENGTH_LONG).show(); }
    }
    private void update() {
        try { JSONObject s=MonitorController.status(this);state.setText("状态："+s.optString("state")+"\n权限："+s.optBoolean("permission_granted")+"；系统连接："+s.optBoolean("listener_connected")+"\n采集范围："+s.optJSONArray("selected_packages")); }
        catch(Exception e) { state.setText(e.getMessage()); }
        EventLog.preview(this,(text,error)->{if(isFinishing()||isDestroyed())return;preview.setText(error==null?text:"日志读取失败");});
    }
    @Override protected void onResume() { super.onResume();EventLog.observe(refresh);update(); }
    @Override protected void onPause() { EventLog.stopObserving(refresh);handler.removeCallbacksAndMessages(null);super.onPause(); }
    @Override protected void onActivityResult(int request,int result,Intent data) {
        super.onActivityResult(request,result,data);if(request==17&&result==RESULT_OK&&data!=null&&data.getData()!=null)EventLog.export(this,data.getData(),(count,error)->Toast.makeText(this,error==null?"已导出日志":"导出失败",Toast.LENGTH_LONG).show());
    }
}
