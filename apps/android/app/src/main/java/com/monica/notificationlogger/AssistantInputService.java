package com.monica.notificationlogger;

import android.inputmethodservice.InputMethodService;
import android.os.Handler;
import android.os.Looper;
import android.view.View;
import android.view.inputmethod.EditorInfo;
import android.view.inputmethod.ExtractedText;
import android.view.inputmethod.ExtractedTextRequest;
import android.view.inputmethod.InputConnection;
import android.widget.TextView;
import org.json.JSONObject;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;

/** Unicode input for the ADB-authorized assistant. Only the protected ControlProvider exposes it. */
public final class AssistantInputService extends InputMethodService {
    private static volatile AssistantInputService instance;
    @Override public void onCreate() { super.onCreate(); instance=this; }
    @Override public void onDestroy() { if(instance==this)instance=null;super.onDestroy(); }
    @Override public View onCreateInputView() {
        TextView view=new TextView(this);view.setText("Monica 调试输入 · 可通过系统切换键盘");
        view.setPadding(20,20,20,20);view.setTextSize(14);return view;
    }
    static JSONObject call(String argument) throws Exception {
        JSONObject request=argument==null?new JSONObject():new JSONObject(argument);
        AtomicReference<JSONObject> result=new AtomicReference<>();AtomicReference<Exception> failure=new AtomicReference<>();
        CountDownLatch latch=new CountDownLatch(1);
        new Handler(Looper.getMainLooper()).post(()->{
            try {
                AssistantInputService service=instance;
                if(service==null)throw new IllegalStateException("Monica input method is not active");
                EditorInfo editor=service.getCurrentInputEditorInfo();InputConnection connection=service.getCurrentInputConnection();
                if(editor==null||connection==null||!"com.tencent.mm".equals(editor.packageName))
                    throw new IllegalStateException("Input requires a focused WeChat editor");
                int variation=editor.inputType&0xfff;
                if(variation==0x81||variation==0x91||variation==0xe1||variation==0x12)
                    throw new IllegalStateException("Password editors are not supported");
                ExtractedText extracted=connection.getExtractedText(new ExtractedTextRequest(),0);
                String previous=extracted==null||extracted.text==null?"":extracted.text.toString();
                JSONObject out=new JSONObject().put("package",editor.packageName).put("field_id",editor.fieldId)
                    .put("input_type",editor.inputType).put("text",previous);
                if(request.has("text")) {
                    String text=request.getString("text");
                    if(text.length()>8000)throw new IllegalArgumentException("Input is limited to 8000 characters");
                    boolean replace=request.optBoolean("replace",false);
                    if(!previous.isEmpty()&&!replace)throw new IllegalStateException("Editor contains an existing draft");
                    connection.beginBatchEdit();
                    try {
                        if(replace) { connection.setSelection(0,previous.length());connection.commitText("",1); }
                        if(!connection.commitText(text,1))throw new IllegalStateException("Editor rejected input");
                    } finally { connection.endBatchEdit(); }
                    out.put("committed",true).put("characters",text.length());
                }
                result.set(out);
            } catch(Exception error) { failure.set(error); } finally { latch.countDown(); }
        });
        if(!latch.await(5,TimeUnit.SECONDS))throw new IllegalStateException("Input operation timed out; inspect editor before retrying");
        if(failure.get()!=null)throw failure.get();return result.get();
    }
}
