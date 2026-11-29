package com.monica.agent;

import android.app.*;
import android.os.Bundle;
import android.text.InputType;
import android.widget.*;

public final class ModelSettingsActivity extends Activity {
    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);ScrollView scroll=new ScrollView(this);LinearLayout body=Ui.column(this);scroll.addView(body);setContentView(scroll);
        body.addView(Ui.text(this,"模型接口设置",26));
        body.addView(Ui.text(this,"任务开始后，当前截图、目标和本任务历史将发送到你配置的模型接口。密钥使用手机Keystore加密保存，不写入任务日志。",15));
        EditText url=field(body,"API Base URL，如 https://服务地址/v1");url.setInputType(InputType.TYPE_CLASS_TEXT|InputType.TYPE_TEXT_VARIATION_URI);
        EditText model=field(body,"支持图片的模型名称");EditText token=field(body,"API密钥（留空保留已存密钥）");token.setInputType(InputType.TYPE_CLASS_TEXT|InputType.TYPE_TEXT_VARIATION_PASSWORD);
        CheckBox json=new CheckBox(this);json.setText("使用 JSON object 响应格式");json.setChecked(true);body.addView(json);
        CheckBox local=new CheckBox(this);local.setText("允许本机／内网HTTP测试接口（正式服务使用HTTPS）");body.addView(local);
        final ModelConfig existing;
        ModelConfig loaded=null;try { loaded=ModelConfig.load(this); }catch(Exception e) { Toast.makeText(this,"旧配置无法读取，请重新保存",Toast.LENGTH_LONG).show(); }existing=loaded;
        if(existing!=null) { url.setText(existing.baseUrl);model.setText(existing.model);json.setChecked(existing.jsonMode);local.setChecked(existing.localHttp); }
        Ui.button(this,body,"保存配置",v->{
            try { new ModelConfig(url.getText().toString(),model.getText().toString(),token.length()==0&&existing!=null?existing.apiKey:token.getText().toString(),local.isChecked(),json.isChecked()).save(this);
                Toast.makeText(this,"已保存，下次任务生效",Toast.LENGTH_LONG).show();finish();
            }catch(Exception e) { Toast.makeText(this,e.getMessage(),Toast.LENGTH_LONG).show(); }
        });
        Ui.button(this,body,"清除模型配置",v->{getSharedPreferences("model",0).edit().clear().commit();Toast.makeText(this,"已清除",Toast.LENGTH_SHORT).show();finish();});
    }
    private EditText field(LinearLayout body,String hint) { EditText v=new EditText(this);v.setHint(hint);v.setSingleLine(true);v.setSaveEnabled(false);body.addView(v);return v; }
}
