package com.monica.agent;

import android.app.*;
import android.content.Intent;
import android.os.*;
import android.widget.*;
import org.json.*;
import java.io.File;

/** Local, explicit read-only experiment entry; no incoming control API. */
public final class VisionTestActivity extends Activity {
    static final String GOAL="打开文件传输助手，读取当前可见的文字聊天内容，返回微信首页后结束。不要输入或发送任何消息。完成时在message列出看到的文字。";
    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);LinearLayout body=Ui.column(this);ScrollView scroll=new ScrollView(this);scroll.addView(body);setContentView(scroll);
        body.addView(Ui.text(this,"本地视觉识别",25));
        body.addView(Ui.text(this,"手机只输出截图、页面分类与OCR结果。未知页原图及学习请求交由外部Agent处理；本页不会调用模型。",14));
        Ui.button(this,body,"只识别微信当前页（不调用模型）",v->probe());
        Ui.button(this,body,"回放冻结正负样本（开发验证）",v->replay());
        Ui.button(this,body,"停止",v->{AgentAccessibilityService s=AgentAccessibilityService.instance;if(s!=null)s.stopAll("用户停止视觉验证");});
        Ui.button(this,body,"本地页面规则库",v->startActivity(new Intent(this,RuleLibraryActivity.class)));
    }
    private AgentAccessibilityService ready() {
        AgentAccessibilityService s=AgentAccessibilityService.instance;
        if(s==null||!ServiceAccess.enabled(this))throw new IllegalStateException("请先开启无障碍服务");return s;
    }
    private void openWechat() {
        Intent launch=getPackageManager().getLaunchIntentForPackage("com.tencent.mm");if(launch==null)throw new IllegalStateException("未安装微信");startActivity(launch);
    }
    private void error(Exception e) { Toast.makeText(this,e.getMessage(),Toast.LENGTH_LONG).show(); }
    private void task(String mode) {
        try { AgentAccessibilityService s=ready();ModelConfig config=ModelConfig.load(this);if(config==null)throw new IllegalStateException("请先配置模型接口");
            s.stopAll("开始微信对比任务");openWechat();s.runtime.start("com.tencent.mm",GOAL,config,mode,true);
        }catch(Exception e) { error(e); }
    }
    private RunRecord record(String mode) {
        RunRecord r=new RunRecord(this,mode);getSharedPreferences("agent",0).edit().putString("last_run",r.id).apply();return r;
    }
    private void probe() {
        try {
            AgentAccessibilityService s=ready();s.stopAll("开始微信当前页识别");RunRecord r=record("manual_vision");s.controller.arm("com.tencent.mm",r);int token=s.controller.sessionToken();openWechat();
            s.handler.postDelayed(()->s.controller.capture("vision_probe",new PhoneController.Result<PhoneController.Frame>() {
                public void success(PhoneController.Frame frame) {
                    s.panel.showTask("本地识别",()->{r.finishStatus("cancelled","用户停止识别");s.stopAll("用户停止识别");});
                    s.vision.analyze(frame,true,new PhoneController.Result<JSONObject>() {
                        public void success(JSONObject result) {
                            if(s.controller.sessionToken()!=token)return;r.event("perception",Json.obj("label","vision_probe","state",result));
                            r.finish(result.optBoolean("trustworthy"),"当前页："+result.optString("page")+"；标题："+result.optString("chat_title"));s.controller.stop();s.panel.hide();
                            Toast.makeText(s,result.optString("page")+" "+result.optString("chat_title"),Toast.LENGTH_LONG).show();
                        }
                        public void failure(String error) { if(s.controller.sessionToken()!=token)return;r.finish(false,error);s.controller.stop();s.panel.hide(); }
                    });
                }
                public void failure(String error) { if(s.controller.sessionToken()==token) { r.finish(false,error);s.controller.stop(); } }
            }),1200);
        }catch(Exception e) { error(e); }
    }
    private void replay() {
        try {
            AgentAccessibilityService s=ready();if(s.controller.isArmed()||s.maintenance!=null)throw new IllegalStateException("请先停止当前控制");RunRecord r=record("vision_replay");
            s.vision.replay(new File(getFilesDir(),"vision-replay"),new PhoneController.Result<JSONObject>() {
                public void success(JSONObject result) { r.event("vision_replay_result",result);r.finish(result.optInt("correct")==result.optInt("total"),"回放 "+result.optInt("correct")+"/"+result.optInt("total"));Toast.makeText(s,"回放 "+result.optInt("correct")+"/"+result.optInt("total"),Toast.LENGTH_LONG).show(); }
                public void failure(String error) { r.finish(false,error);Toast.makeText(s,error,Toast.LENGTH_LONG).show(); }
            });
        }catch(Exception e) { error(e); }
    }
}
