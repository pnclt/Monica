package com.monica.agent;

import android.graphics.PixelFormat;
import android.os.Handler;
import android.view.*;
import android.widget.*;
import org.json.JSONObject;

/** User-operated native controls, scoped to the selected target app. */
final class ControlPanel {
    private final AgentAccessibilityService service;
    private final WindowManager windows;
    private View panel,picker;
    private String input="Monica 手机端中文输入测试";
    ControlPanel(AgentAccessibilityService service) { this.service=service;windows=(WindowManager)service.getSystemService(android.content.Context.WINDOW_SERVICE); }
    void setInput(String text) { input=text; }
    void hide() {
        if(panel!=null) { windows.removeView(panel);panel=null; }
        if(picker!=null) { windows.removeView(picker);picker=null; }
    }
    private WindowManager.LayoutParams params(int width,int height) {
        WindowManager.LayoutParams p=new WindowManager.LayoutParams(width,height,WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE|WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,PixelFormat.TRANSLUCENT);
        p.gravity=Gravity.RIGHT|Gravity.TOP;p.x=Ui.dp(service,5);p.y=Ui.dp(service,100);return p;
    }
    void show() {
        if(panel!=null)return;
        LinearLayout box=new LinearLayout(service);box.setOrientation(LinearLayout.VERTICAL);box.setPadding(6,5,6,5);box.setBackgroundColor(0xeeebefff);
        add(box,"截图",()->capture("manual_screenshot",frame->{Toast.makeText(service,"已保存本机截图",Toast.LENGTH_SHORT).show();show();}));
        add(box,"点选",this::pick);
        add(box,"上滑",()->capture("before_manual_swipe",frame->service.controller.swipe(frame,frame.bitmap.getWidth()*.45f,frame.bitmap.getHeight()*.72f,
            frame.bitmap.getWidth()*.45f,frame.bitmap.getHeight()*.35f,400,result("滑动手势已完成，请核对界面"))));
        add(box,"输入",()->{
            hide();service.handler.postDelayed(()->AgentInputMethodService.commit(service.controller,input,null,result("中文已写入并读回一致")),250);
        });
        add(box,"停止",()->{service.controller.emit("user_stopped",Json.obj("source","phone_overlay"));service.controller.stop();hide();});
        panel=box;windows.addView(panel,params(Ui.dp(service,78),-2));
    }
    void showTask(String state,Runnable stop) {
        hide();LinearLayout box=new LinearLayout(service);box.setOrientation(LinearLayout.VERTICAL);box.setPadding(6,5,6,5);box.setBackgroundColor(0xeeebefff);
        TextView text=new TextView(service);text.setText(state);text.setTextSize(12);box.addView(text);
        add(box,"停止任务",stop);panel=box;windows.addView(panel,params(Ui.dp(service,100),-2));
    }
    private interface FrameAction { void run(PhoneController.Frame frame); }
    private void add(LinearLayout box,String title,Runnable action) {
        Button button=new Button(service);button.setText(title);button.setTextSize(12);button.setMinHeight(0);button.setMinimumHeight(0);button.setPadding(0,0,0,0);
        button.setOnClickListener(v->action.run());box.addView(button,new LinearLayout.LayoutParams(-1,Ui.dp(service,42)));
    }
    private void capture(String label,FrameAction action) {
        hide();service.handler.postDelayed(()->service.controller.capture(label,new PhoneController.Result<PhoneController.Frame>() {
            public void success(PhoneController.Frame frame) { action.run(frame); }
            public void failure(String error) { fail(error); }
        }),250);
    }
    private PhoneController.Result<JSONObject> result(String message) {
        return new PhoneController.Result<JSONObject>() {
            public void success(JSONObject value) { Toast.makeText(service,message,Toast.LENGTH_LONG).show();if(service.controller.isArmed())show(); }
            public void failure(String error) { fail(error); }
        };
    }
    private void fail(String error) { Toast.makeText(service,error,Toast.LENGTH_LONG).show();if(service.controller.isArmed())show(); }
    private void pick() {
        hide();Toast.makeText(service,"请点选目标位置，Monica 将在移除选择层后提交点击",Toast.LENGTH_LONG).show();
        View view=new View(service);view.setBackgroundColor(0x22315be8);
        WindowManager.LayoutParams p=params(-1,-1);p.gravity=Gravity.TOP|Gravity.LEFT;p.x=0;p.y=0;
        picker=view;
        view.setOnTouchListener((v,event)->{
            if(event.getAction()==android.view.MotionEvent.ACTION_UP) {
                float x=event.getRawX(),y=event.getRawY();hide();
                service.handler.postDelayed(()->service.controller.capture("before_manual_tap",new PhoneController.Result<PhoneController.Frame>() {
                    public void success(PhoneController.Frame frame) { service.controller.tap(frame,x,y,result("点击手势已完成，请核对目标变化")); }
                    public void failure(String error) { fail(error); }
                }),250);
            }
            return true;
        });windows.addView(picker,p);
    }
}
