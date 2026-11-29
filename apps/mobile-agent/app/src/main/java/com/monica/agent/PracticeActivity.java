package com.monica.agent;

import android.app.*;
import android.content.*;
import android.graphics.Color;
import android.os.*;
import android.view.*;
import android.view.inputmethod.InputMethodManager;
import android.widget.*;
import org.json.JSONObject;

/** Native acceptance fixture. Actions enter through Accessibility/IME, never performClick/setText. */
public final class PracticeActivity extends Activity {
    private final Handler handler=new Handler(Looper.getMainLooper());
    private ScrollView scroll;
    private EditText editor;
    private Button target;
    private TextView state;
    private int clickCount;
    private PhoneController controller;
    private RunRecord record;
    private boolean finished;
    private final String sample="你好，Pixel 6！Monica 手机端中文输入测试🙂";
    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        getWindow().setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_STATE_ALWAYS_HIDDEN|WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE);
        scroll=new ScrollView(this);LinearLayout body=Ui.column(this);scroll.addView(body);setContentView(scroll);
        body.addView(Ui.text(this,"手机原生控制验证",26));
        state=Ui.text(this,"正在准备：截图 → 点击 → 中文输入 → 滑动",15);body.addView(state);
        target=Ui.button(this,body,"点击目标 · 当前0次",v->{clickCount++;target.setText("点击目标 · 当前"+clickCount+"次");target.setBackgroundTintList(android.content.res.ColorStateList.valueOf(Color.rgb(115,211,163)));});
        editor=new EditText(this);editor.setHint("Monica 将通过辅助输入法写入中文");editor.setSingleLine(false);editor.setMinLines(2);editor.setTextSize(17);body.addView(editor,new LinearLayout.LayoutParams(-1,-2));
        Ui.button(this,body,"停止本次验证",v->fail("用户停止"));
        for(int i=1;i<=35;i++) { TextView row=Ui.text(this,"滑动验证行 "+i+"  ·  此区域由原生触摸手势滚动",16);row.setPadding(Ui.dp(this,8),Ui.dp(this,18),Ui.dp(this,8),Ui.dp(this,18));body.addView(row); }
        handler.postDelayed(this::begin,1000);
    }
    private void begin() {
        if(finished)return;
        try {
            if(AgentAccessibilityService.instance==null)throw new IllegalStateException("请先开启 Monica 手机控制 无障碍服务");
            String mode=getIntent().getStringExtra("mode");if(mode==null)mode="connected";
            record=new RunRecord(this,mode);getSharedPreferences("agent",0).edit().putString("last_run",record.id).apply();
            if(record.detached)UsbState.get(this).requireDetached(record.startedElapsed);
            controller=AgentAccessibilityService.instance.controller;controller.arm(getPackageName(),record);
            capture("baseline",frame->{
                record.event("screenshot_verified",Json.obj("width",frame.bitmap.getWidth(),"height",frame.bitmap.getHeight(),"sha256",frame.sha256));
                float[] xy=center(target);controller.tap(frame,xy[0],xy[1],result(()->handler.postDelayed(()->{
                    if(clickCount!=1) { fail("手势返回后按钮事件数不是1："+clickCount);return; }
                    record.event("tap_effect_verified",Json.obj("actual_click_count",clickCount,"expected_click_count",1));
                    inputStep();
                },250)));
            });
        } catch(Exception e) { fail(e.getMessage()); }
    }
    private void inputStep() {
        capture("after_click",frame->{
            float[] xy=center(editor);
            controller.tap(frame,xy[0],xy[1],result(()->handler.postDelayed(()->{
                AgentInputMethodService.commit(controller,sample,null,new PhoneController.Result<JSONObject>() {
                    public void success(JSONObject info) {
                        if(!sample.equals(editor.getText().toString())) { fail("页面实际文字与输入法读回不一致");return; }
                        record.event("input_effect_verified",Json.obj("actual",editor.getText().toString(),"expected",sample,"has_focus",editor.hasFocus()));
                        capture("after_chinese_input",f->{
                            ((InputMethodManager)getSystemService(INPUT_METHOD_SERVICE)).hideSoftInputFromWindow(editor.getWindowToken(),0);
                            handler.postDelayed(PracticeActivity.this::swipeStep,450);
                        });
                    }
                    public void failure(String error) { fail(error); }
                });
            },450)));
        });
    }
    private void swipeStep() {
        capture("before_swipe",frame->{
            int before=scroll.getScrollY();int[] origin=new int[2];scroll.getLocationOnScreen(origin);
            float x=origin[0]+scroll.getWidth()*.48f,start=origin[1]+scroll.getHeight()*.82f,end=origin[1]+scroll.getHeight()*.38f;
            controller.swipe(frame,x,start,x,end,400,result(()->handler.postDelayed(()->{
                int after=scroll.getScrollY();
                if(after-before<Ui.dp(this,40)) { fail("滑动未产生预期的页面滚动："+before+"→"+after);return; }
                record.event("swipe_effect_verified",Json.obj("before_scroll_y",before,"after_scroll_y",after,"delta_pixels",after-before));
                capture("after_swipe",f->pass());
            },300)));
        });
    }
    private interface FrameAction { void run(PhoneController.Frame frame); }
    private void capture(String label,FrameAction next) {
        if(finished)return;
        controller.capture(label,new PhoneController.Result<PhoneController.Frame>() {
            public void success(PhoneController.Frame frame) { if(!finished)next.run(frame); }
            public void failure(String error) { fail(error); }
        });
    }
    private PhoneController.Result<JSONObject> result(Runnable next) {
        return new PhoneController.Result<JSONObject>() {
            public void success(JSONObject value) { if(!finished)next.run(); }
            public void failure(String error) { fail(error); }
        };
    }
    private float[] center(View view) { int[] xy=new int[2];view.getLocationOnScreen(xy);return new float[]{xy[0]+view.getWidth()/2f,xy[1]+view.getHeight()/2f}; }
    private void pass() {
        try {
            if(record.detached)UsbState.get(this).requireDetached(record.startedElapsed);
            finished=true;record.finish(true,"截图、原生点击、中文输入读回和页面滑动均验证成功");controller.stop();
            showResult(true,"截图、点击、滑动、中文输入全部通过。\n模式："+(record.detached?"USB断开／无线调试关闭":"USB连接时验证（尚非拔线验收）")+"\n记录："+record.id);
        } catch(Exception e) { finished=false;fail(e.getMessage()); }
    }
    private void fail(String error) {
        if(finished)return;finished=true;
        if(record!=null)record.finish(false,error==null?"未知错误":error);
        if(controller!=null)controller.stop();
        if(!isFinishing())showResult(false,error==null?"未知错误":error);
    }
    private void showResult(boolean passed,String detail) {
        state.setText(passed?"验证通过":"验证未通过");
        new AlertDialog.Builder(this).setTitle(passed?"验证通过":"验证未通过").setMessage(detail).setCancelable(false).setPositiveButton("回到首页",(d,w)->finish()).show();
    }
    @Override protected void onPause() { super.onPause();if(!finished&&record!=null)fail("验证期间页面离开前台，已停止"); }
    @Override protected void onDestroy() { handler.removeCallbacksAndMessages(null);if(!finished&&controller!=null)controller.stop();super.onDestroy(); }
}
