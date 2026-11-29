package com.monica.agent;

import org.json.*;
import java.io.*;
import java.net.*;
import java.nio.charset.StandardCharsets;

/** Non-streaming Chat Completions compatible subset. No automatic retries or redirects. */
final class ModelClient {
    private volatile HttpURLConnection active;
    private volatile boolean cancelled;
    void cancel() { cancelled=true;HttpURLConnection connection=active;if(connection!=null)connection.disconnect(); }
    JSONObject request(ModelConfig config,JSONArray messages) throws Exception {
        if(!ExecutorBuild.LOCAL_AGENT_ENABLED)throw new IOException("执行器模式不调用模型，请由外部Agent处理推理");
        config.validate();if(cancelled)throw new IOException("模型请求已取消");
        HttpURLConnection connection=(HttpURLConnection)new URL(config.baseUrl+"/chat/completions").openConnection();
        active=connection;
        try {
            connection.setConnectTimeout(10000);connection.setReadTimeout(60000);connection.setInstanceFollowRedirects(false);
            connection.setRequestMethod("POST");connection.setDoOutput(true);connection.setRequestProperty("Content-Type","application/json");
            if(!config.apiKey.isEmpty())connection.setRequestProperty("Authorization","Bearer "+config.apiKey);
            JSONObject body=Json.obj("model",config.model,"messages",messages,"stream",false);
            if(config.jsonMode)body.put("response_format",Json.obj("type","json_object"));
            byte[] bytes=body.toString().getBytes(StandardCharsets.UTF_8);if(bytes.length>8*1024*1024)throw new IOException("模型请求超过8MiB限制");
            connection.setFixedLengthStreamingMode(bytes.length);
            if(cancelled)throw new IOException("模型请求已取消");
            try(OutputStream out=connection.getOutputStream()) { out.write(bytes); }
            int code=connection.getResponseCode();if(code!=200)throw new IOException("模型接口HTTP "+code+"；未重试，接口错误正文不写入日志");
            ByteArrayOutputStream out=new ByteArrayOutputStream();try(InputStream in=connection.getInputStream()) {
                byte[] buffer=new byte[4096];int n;while((n=in.read(buffer))!=-1) { if(cancelled)throw new IOException("模型请求已取消");if(out.size()+n>128*1024)throw new IOException("模型回复过长");out.write(buffer,0,n); }
            }
            JSONObject response=new JSONObject(new String(out.toByteArray(),StandardCharsets.UTF_8));
            JSONArray choices=response.getJSONArray("choices");if(choices.length()!=1)throw new IOException("需要恰好一个模型回复");
            JSONObject choice=choices.getJSONObject(0);if(!"stop".equals(choice.optString("finish_reason")))throw new IOException("模型回复不完整或协议不支持");
            String content=choice.getJSONObject("message").getString("content");if(content.length()>12000)throw new IOException("模型动作过长");
            return new JSONObject(content.trim());
        } finally { connection.disconnect();if(active==connection)active=null; }
    }
}
