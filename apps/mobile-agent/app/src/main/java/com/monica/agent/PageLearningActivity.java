package com.monica.agent;

import android.app.Activity;
import android.content.Intent;
import android.os.Bundle;
import android.widget.*;
import org.json.*;
import java.io.File;

/** Explicit local learning / validation / release controls. No exported endpoint. */
public final class PageLearningActivity extends Activity {
    private TextView status;
    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);LinearLayout body=Ui.column(this);ScrollView scroll=new ScrollView(this);scroll.addView(body);setContentView(scroll);
        body.addView(Ui.text(this,"页面规则学习与发布",25));
        body.addView(Ui.text(this,"先在微信停在目标页，再返回此页点学习。模型只生成候选；独立正负样本验证通过后才能发布。停止后必须重新启动。",15));
        Ui.button(this,body,"学习微信当前页",v->learn());
        Ui.button(this,body,"验证最后候选（手机冻结样本）",v->validate());
        Ui.button(this,body,"发布最后候选",v->change(false));
        Ui.button(this,body,"回滚上次发布",v->change(true));
        Switch only=new Switch(this);only.setText("仅使用已发布学习规则（关闭固定模板）");only.setChecked(getSharedPreferences("rules",0).getBoolean("learned_only",false));only.setOnCheckedChangeListener((b,on)->getSharedPreferences("rules",0).edit().putBoolean("learned_only",on).commit());body.addView(only);
        Switch auto=new Switch(this);auto.setText("未知页面自动学习候选（每任务最多一次）");auto.setChecked(getSharedPreferences("rules",0).getBoolean("auto_learn",true));auto.setOnCheckedChangeListener((b,on)->getSharedPreferences("rules",0).edit().putBoolean("auto_learn",on).commit());body.addView(auto);
        Ui.button(this,body,"刷新状态",v->refresh());
        Ui.button(this,body,"停止",v->{AgentAccessibilityService s=AgentAccessibilityService.instance;if(s!=null)s.stopAll("用户停止页面学习");refresh();});
        status=Ui.text(this,"",14);body.addView(status);refresh();
    }
    private AgentAccessibilityService ready() { AgentAccessibilityService s=AgentAccessibilityService.instance;if(s==null||!ServiceAccess.enabled(this))throw new IllegalStateException("请先开启无障碍服务");if(s.runtime.isRunning()||s.controller.isArmed()||s.maintenance!=null)throw new IllegalStateException("请先停止当前任务");return s; }
    private RunRecord record(String mode) { RunRecord r=new RunRecord(this,mode);getSharedPreferences("agent",0).edit().putString("last_run",r.id).apply();return r; }
    private void message(String value) { Toast.makeText(this,value,Toast.LENGTH_LONG).show();if(status!=null)status.setText(value); }
    private String last() { String id=getSharedPreferences("rules",0).getString("last_candidate","");if(id.isEmpty())throw new IllegalStateException("尚无候选规则");return id; }
    private void refresh() { try { PageRules store=new PageRules(this);status.setText("最后候选："+getSharedPreferences("rules",0).getString("last_candidate","无")+"\n发布状态："+store.manifest().toString(2)); }catch(Exception e) { message(e.toString()); } }
    private void learn() {
        try {
            AgentAccessibilityService s=ready();ModelConfig config=ModelConfig.load(this);if(config==null)throw new IllegalStateException("请配置模型接口");s.stopAll("开始新页面学习");RunRecord r=record("page_learning");int maintenance=s.beginMaintenance(r);s.controller.arm("com.tencent.mm",r);int token=s.controller.sessionToken();
            Intent launch=getPackageManager().getLaunchIntentForPackage("com.tencent.mm");if(launch==null)throw new IllegalStateException("未安装微信");startActivity(launch);
            s.handler.postDelayed(()->{if(s.controller.sessionToken()!=token)return;s.controller.capture("learning_source",new PhoneController.Result<PhoneController.Frame>() {
                public void success(PhoneController.Frame frame) {
                    if(s.controller.sessionToken()!=token)return;s.panel.showTask("学习当前页面",()->s.stopAll("用户停止学习"));
                    s.learning.learn(frame,config,r,true,()->s.controller.sessionToken()==token,new PhoneController.Result<JSONObject>() {
                        public void success(JSONObject result) { if(s.controller.sessionToken()!=token)return;r.finish(true,result.toString());s.finishMaintenance(maintenance);s.controller.stop();s.panel.hide();message(result.toString()); }
                        public void failure(String error) { if(s.controller.sessionToken()!=token)return;r.finish(false,error);s.finishMaintenance(maintenance);s.controller.stop();s.panel.hide();message(error); }
                    });
                }
                public void failure(String error) { if(s.controller.sessionToken()!=token)return;r.finish(false,error);s.finishMaintenance(maintenance);s.controller.stop();message(error); }
            });},1200);
        }catch(Exception e) { message(e.toString()); }
    }
    private void validate() {
        try {
            AgentAccessibilityService s=ready();String id=last();RunRecord r=record("rule_validation");int token=s.beginMaintenance(r);status.setText("验证中……");
            s.vision.rulesJob(()->s.vision.validateCandidate(id,new File(getFilesDir(),"vision-replay"),()->s.maintenanceEpoch==token),new PhoneController.Result<JSONObject>() {
                public void success(JSONObject result) { if(s.maintenanceEpoch!=token)return;s.finishMaintenance(token);r.event("rule_validation",result);r.finish(result.optBoolean("passed"),"独立样本验证");message(result.optBoolean("passed")?"验证通过，可以发布":"验证失败，禁止发布；请检查样本与提案"); }
                public void failure(String error) { if(s.maintenanceEpoch!=token)return;s.finishMaintenance(token);r.finish(false,error);message(error); }
            });
        }catch(Exception e) { message(e.toString()); }
    }
    private void change(boolean rollback) {
        try { ready();RunRecord r=record(rollback?"rule_rollback":"rule_publish");try { PageRules store=new PageRules(this);if(rollback)store.rollback();else store.publish(last());r.event("active_manifest",store.manifest());r.finish(true,rollback?"回滚成功":"发布成功");refresh(); }catch(Exception e) { r.finish(false,e.toString());throw e; } }
        catch(Exception e) { message(e.toString()); }
    }
}
