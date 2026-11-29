package com.monica.agent;

import android.app.Activity;
import android.os.Bundle;
import android.text.*;
import android.view.WindowManager;
import android.widget.*;

/** Instrumented fixture ONLY for evaluating the loop. Runtime never receives these view coordinates. */
public final class TaskPracticeActivity extends Activity {
    private int clicks;
    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        ScrollView scroll=new ScrollView(this);LinearLayout body=Ui.column(this);scroll.addView(body);setContentView(scroll);
        body.addView(Ui.text(this,"Agent 任务测试页",26));
        body.addView(Ui.text(this,"请让Agent点击下面的按钮，再在空输入框写入文字。此页用于接口与执行循环验证。",15));
        Button button=Ui.button(this,body,"测试按钮 · 已点击0次",v->{clicks++;((Button)v).setText("测试按钮 · 已点击"+clicks+"次");event("fixture_click",Json.obj("actual_click_count",clicks));});
        EditText editor=new EditText(this);editor.setMinLines(2);editor.setHint("待输入中文");body.addView(editor);
        editor.addTextChangedListener(new TextWatcher() {
            public void beforeTextChanged(CharSequence s,int start,int count,int after) { }
            public void onTextChanged(CharSequence s,int start,int before,int count) { event("fixture_text",Json.obj("actual",s.toString())); }
            public void afterTextChanged(Editable value) { }
        });
        Ui.button(this,body,"停止任务",v->{AgentAccessibilityService service=AgentAccessibilityService.instance;if(service!=null)service.stopAll("用户从测试页停止");});
        for(int i=1;i<=30;i++)body.addView(Ui.text(this,"任务测试列表 · 第"+i+"项",18));
        scroll.setOnScrollChangeListener((v,x,y,oldX,oldY)->event("fixture_scroll",Json.obj("scroll_y",y)));
    }
    private void event(String stage,org.json.JSONObject detail) {
        AgentAccessibilityService service=AgentAccessibilityService.instance;
        if(service!=null&&service.controller!=null&&service.controller.isArmed())service.controller.emit(stage,detail);
    }
}
