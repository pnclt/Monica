package com.monica.agent;

import android.inputmethodservice.InputMethodService;
import android.os.*;
import android.view.View;
import android.view.inputmethod.*;
import android.widget.*;
import org.json.JSONObject;

/** Adapted from this repository's AssistantInputService; runs entirely in the phone. */
public final class AgentInputMethodService extends InputMethodService {
    private static AgentInputMethodService instance;
    private long editorGeneration;
    @Override public void onCreate() { super.onCreate();instance=this; }
    @Override public void onDestroy() { if(instance==this)instance=null;super.onDestroy(); }
    @Override public void onStartInput(EditorInfo info,boolean restarting) { super.onStartInput(info,restarting);editorGeneration++; }
    @Override public void onFinishInput() { editorGeneration++;super.onFinishInput(); }
    @Override public View onCreateInputView() {
        LinearLayout view=new LinearLayout(this);view.setOrientation(LinearLayout.VERTICAL);view.setPadding(20,8,20,8);
        TextView label=new TextView(this);label.setText("Monica 中文输入 · 本机控制通道");view.addView(label);
        Button button=new Button(this);button.setText("切回之前的键盘");button.setOnClickListener(v->{if(!switchToPreviousInputMethod())((InputMethodManager)getSystemService(INPUT_METHOD_SERVICE)).showInputMethodPicker();});view.addView(button);
        return view;
    }
    static String editorPackage() {
        EditorInfo editor=instance==null?null:instance.getCurrentInputEditorInfo();return editor==null?"未激活":editor.packageName;
    }
    static boolean streamBoundTo(String target) {
        AgentInputMethodService current=instance;if(current==null||!current.isInputViewShown()||current.getCurrentInputConnection()==null)return false;
        EditorInfo editor=current.getCurrentInputEditorInfo();return editor!=null&&target.equals(editor.packageName);
    }
    private static String read(InputConnection connection) {
        ExtractedTextRequest request=new ExtractedTextRequest();request.hintMaxChars=8001;request.hintMaxLines=1000;
        ExtractedText extracted=connection.getExtractedText(request,0);
        if(extracted==null||extracted.text==null||extracted.startOffset!=0||extracted.text.length()>8000)
            throw new IllegalStateException("不能完整读回输入框，保留原内容");
        return extracted.text.toString();
    }
    static void commit(PhoneController controller,String text,String expectedPrevious,PhoneController.Result<JSONObject> callback) {
        if(Looper.myLooper()!=Looper.getMainLooper())throw new IllegalStateException("IME calls must run on main thread");
        long pendingInput=0;
        try {
            AgentInputMethodService service=instance;
            if(service==null)throw new IllegalStateException("请先通过系统键盘选择器选择 Monica 中文输入");
            EditorInfo editor=service.getCurrentInputEditorInfo();InputConnection connection=service.getCurrentInputConnection();
            if(editor==null||connection==null||!controller.allowsInput(editor.packageName))throw new IllegalStateException("当前输入焦点不在授权App");
            int variation=editor.inputType&0xfff;
            if(variation==0x81||variation==0x91||variation==0xe1||variation==0x12)throw new IllegalStateException("密码输入框由用户处理");
            if(text==null||text.length()>8000)throw new IllegalArgumentException("输入最多8000字符");
            String previous=read(connection);
            if(expectedPrevious!=null&&!expectedPrevious.equals(previous))throw new IllegalStateException("输入框内容已变化，保留原草稿");
            if(expectedPrevious==null&&!previous.isEmpty())throw new IllegalStateException("输入框已有草稿，未覆盖");
            long editorToken=service.editorGeneration;int controllerToken=controller.sessionToken();
            pendingInput=PhoneController.beginNativeInput();final long nativeInput=pendingInput;
            String pkg=editor.packageName;int field=editor.fieldId;
            controller.emit("input_prepared",Json.obj("package",pkg,"field_id",field,"characters",text.length(),"previous_characters",previous.length(),"source","InputConnection.commitText"));
            connection.beginBatchEdit();
            try {
                if(expectedPrevious!=null&&!previous.isEmpty()) {
                    if(!connection.setSelection(0,previous.length())||!connection.commitText("",1))throw new IllegalStateException("无法替换已核对的测试内容");
                }
                if(!connection.commitText(text,1))throw new IllegalStateException("输入框拒绝写入");
                controller.emit("action_dispatched",Json.obj("kind","input_text","submitted",true));
            } finally { connection.endBatchEdit(); }
            new Handler(Looper.getMainLooper()).postDelayed(()->{
                PhoneController.settleNativeInput(nativeInput);
                try {
                    if(instance!=service||service.editorGeneration!=editorToken||controller.sessionToken()!=controllerToken||!controller.allowsInput(pkg))throw new IllegalStateException("写入后焦点或会话变化；需要核查结果");
                    String actual=read(connection);
                    if(!text.equals(actual))throw new IllegalStateException("输入已提交，但读回与目标不一致；不自动重试");
                    JSONObject result=Json.obj("input_verified",true,"package",pkg,"field_id",field,"text",actual,"characters",actual.length());
                    controller.emit("input_verified",result);callback.success(result);
                } catch(Exception e) { callback.failure(e.getMessage()); }
            },150);
        } catch(Exception e) { if(pendingInput!=0)PhoneController.settleNativeInput(pendingInput);callback.failure(e.getMessage()); }
    }
}
