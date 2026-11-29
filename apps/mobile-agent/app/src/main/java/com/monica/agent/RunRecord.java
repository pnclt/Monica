package com.monica.agent;

import android.content.Context;
import android.os.Build;
import android.os.SystemClock;
import org.json.*;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.util.UUID;

final class RunRecord {
    final Context context;
    final String id=UUID.randomUUID().toString();
    final File directory;
    final long startedElapsed=SystemClock.elapsedRealtime();
    final boolean detached;
    final String mode;
    private boolean terminal;
    private final JSONObject report;
    private final JSONArray events=new JSONArray();
    RunRecord(Context context,String mode) {
        this.context=context.getApplicationContext();this.mode=mode;detached="detached".equals(mode)||"manual_detached".equals(mode);
        directory=new File(context.getFilesDir(),"runs/"+id);
        if(!directory.mkdirs())throw new IllegalStateException("Cannot create run directory");
        report=Json.obj("schema_version",1,"id",id,"mode",mode,"status","running","started_ms",System.currentTimeMillis(),
            "started_elapsed_ms",startedElapsed,"device",Build.MODEL,"android_sdk",Build.VERSION.SDK_INT,
            "trigger","local_activity_button","runtime","android_native","uses_model_network",false,
            "transport_at_start",UsbState.get(context).snapshot(),"events",events);
        try {
            report.put("apk_sha256",apkHash(context));report.put("process_id",android.os.Process.myPid());
            report.put("version_name",context.getPackageManager().getPackageInfo(context.getPackageName(),0).versionName);
        } catch(Exception e) { throw new IllegalStateException("Cannot bind report to installed APK",e); }
        event("run_started",Json.obj("mode",mode));
    }
    private static String apkHash(Context context) throws Exception {
        java.security.MessageDigest digest=java.security.MessageDigest.getInstance("SHA-256");
        try(InputStream input=new FileInputStream(context.getApplicationInfo().sourceDir)) { byte[] buffer=new byte[16384];int n;while((n=input.read(buffer))!=-1)digest.update(buffer,0,n); }
        StringBuilder out=new StringBuilder();for(byte b:digest.digest())out.append(String.format("%02x",b));return out.toString();
    }
    synchronized void event(String stage,JSONObject detail) {
        events.put(Json.obj("stage",stage,"at_ms",System.currentTimeMillis(),"elapsed_ms",SystemClock.elapsedRealtime()-startedElapsed,
            "detail",detail,"transport",UsbState.get(context).snapshot()));save();
    }
    synchronized void finish(boolean passed,String message) {
        finishStatus(passed?"passed":"failed",message);
    }
    synchronized void set(String key,Object value) {
        try { report.put(key,value);save(); }catch(JSONException e) { throw new IllegalArgumentException(e); }
    }
    synchronized void finishStatus(String status,String message) {
        if(terminal)return;terminal=true;
        try {
            report.put("status",status);report.put("message",message);
            report.put("finished_ms",System.currentTimeMillis());report.put("duration_ms",SystemClock.elapsedRealtime()-startedElapsed);
            report.put("transport_at_finish",UsbState.get(context).snapshot());
        } catch(JSONException error) { throw new IllegalStateException(error); }
        event(status.equals("passed")?"run_passed":status.equals("failed")?"run_failed":"run_finished",Json.obj("status",status,"message",message));
    }
    private void save() {
        try {
            byte[] data=report.toString(2).getBytes(StandardCharsets.UTF_8);
            File tmp=new File(directory,"run.json.tmp"),target=new File(directory,"run.json");
            try(FileOutputStream stream=new FileOutputStream(tmp)) { stream.write(data);stream.getFD().sync(); }
            if(!tmp.renameTo(target))throw new IOException("Cannot commit report");
        } catch(Exception error) { throw new IllegalStateException("Cannot persist run report",error); }
    }
}
