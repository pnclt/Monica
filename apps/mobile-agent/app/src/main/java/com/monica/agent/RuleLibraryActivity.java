package com.monica.agent;

import android.app.*;
import android.os.Bundle;
import android.widget.*;
import org.json.*;
import java.io.File;

/** Local deterministic rule operations; inference belongs to the external agent. */
public final class RuleLibraryActivity extends Activity {
    private TextView state;
    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);LinearLayout body=Ui.column(this);ScrollView scroll=new ScrollView(this);scroll.addView(body);setContentView(scroll);
        body.addView(Ui.text(this,"本地页面规则库",25));body.addView(Ui.text(this,"保留已学习的规则及手机校验/裁图/匹配能力。新提案由外部Agent生成，网络导入将在中转接口阶段接入；手机不直接请求模型。",14));
        Ui.button(this,body,"验证最后候选",v->validate());Ui.button(this,body,"发布最后候选",v->change(false));Ui.button(this,body,"回滚上次发布",v->change(true));
        Switch only=new Switch(this);only.setText("仅使用已发布学习规则");only.setChecked(getSharedPreferences("rules",0).getBoolean("learned_only",false));only.setOnCheckedChangeListener((b,on)->getSharedPreferences("rules",0).edit().putBoolean("learned_only",on).commit());body.addView(only);
        Ui.button(this,body,"刷新规则状态",v->update());Ui.button(this,body,"停止当前校验",v->{AgentAccessibilityService s=AgentAccessibilityService.instance;if(s!=null)s.stopAll("停止本地规则校验");});state=Ui.text(this,"",13);body.addView(state);update();
    }
    private AgentAccessibilityService ready() { AgentAccessibilityService s=AgentAccessibilityService.instance;if(s==null||!ServiceAccess.enabled(this))throw new IllegalStateException("请开启无障碍服务");if(s.controller.isArmed()||s.maintenance!=null)throw new IllegalStateException("执行器正忙");return s; }
    private String last() { String id=getSharedPreferences("rules",0).getString("last_candidate","");if(id.isEmpty())throw new IllegalStateException("没有候选规则");return id; }
    private void update() { try { state.setText(new PageRules(this).manifest().toString(2)); }catch(Exception e) { state.setText(e.toString()); } }
    private void change(boolean rollback) { try { ready();PageRules store=new PageRules(this);if(rollback)store.rollback();else store.publish(last());update(); }catch(Exception e) { Toast.makeText(this,e.getMessage(),Toast.LENGTH_LONG).show(); } }
    private void validate() {
        try { AgentAccessibilityService s=ready();String id=last();RunRecord r=new RunRecord(this,"rule_validation");getSharedPreferences("agent",0).edit().putString("last_run",r.id).apply();int token=s.beginMaintenance(r);state.setText("本地样本校验中……");
            s.vision.rulesJob(()->s.vision.validateCandidate(id,new File(getFilesDir(),"vision-replay"),()->s.maintenanceEpoch==token),new PhoneController.Result<JSONObject>() {
                public void success(JSONObject result) { if(s.maintenanceEpoch!=token)return;s.finishMaintenance(token);r.event("rule_validation",result);r.finish(result.optBoolean("passed"),"本地独立样本校验");update(); }
                public void failure(String error) { if(s.maintenanceEpoch!=token)return;s.finishMaintenance(token);r.finish(false,error);state.setText(error); }
            });
        }catch(Exception e) { Toast.makeText(this,e.getMessage(),Toast.LENGTH_LONG).show(); }
    }
}
