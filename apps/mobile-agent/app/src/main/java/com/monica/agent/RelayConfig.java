package com.monica.agent;

import android.content.Context;
import android.security.keystore.*;
import android.util.Base64;
import org.json.*;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.security.*;
import java.security.cert.*;
import javax.crypto.*;
import javax.crypto.spec.GCMParameterSpec;
import javax.net.ssl.*;
import okhttp3.*;
import java.util.concurrent.TimeUnit;

/** Credentials encrypted with a non-exportable Android key; optional explicit CA trust, never trust-all. */
final class RelayConfig {
    static final String PROTOCOL="monica.executor.v1";
    final String baseUrl,deviceId,credential,ca,packages;
    final boolean allowInsecureHttp;
    RelayConfig(String baseUrl,String deviceId,String credential,String ca,String packages) throws Exception {
        this(baseUrl,deviceId,credential,ca,packages,false);
    }
    RelayConfig(String baseUrl,String deviceId,String credential,String ca,String packages,boolean allowInsecureHttp) throws Exception {
        this.baseUrl=RelayEndpoint.normalize(baseUrl,allowInsecureHttp);this.deviceId=deviceId;this.credential=credential;this.ca=ca.trim();this.packages=packages;this.allowInsecureHttp=allowInsecureHttp;
        RelayEndpoint.checkCa(this.baseUrl,this.ca);
        if(!packages.matches("[A-Za-z0-9_.,\\s]+"))throw new IllegalArgumentException("允许App列表格式不正确");
    }
    boolean permits(String pkg) { for(String p:packages.split("[,\\s]+"))if(p.equals(pkg))return true;return false; }
    OkHttpClient client() throws Exception {
        OkHttpClient.Builder builder=new OkHttpClient.Builder().connectTimeout(10,TimeUnit.SECONDS).readTimeout(30,TimeUnit.SECONDS).writeTimeout(30,TimeUnit.SECONDS).followRedirects(false).followSslRedirects(false).retryOnConnectionFailure(false).pingInterval(25,TimeUnit.SECONDS);
        builder.addInterceptor(chain->{RelayEndpoint.checkRequest(baseUrl,allowInsecureHttp,chain.request().url().isHttps());return chain.proceed(chain.request());});
        if(!ca.isEmpty()) {
            byte[] bytes=ca.startsWith("-----BEGIN")?ca.getBytes(StandardCharsets.US_ASCII):Base64.decode(ca,Base64.DEFAULT);
            java.security.cert.Certificate certificate=CertificateFactory.getInstance("X.509").generateCertificate(new ByteArrayInputStream(bytes));((X509Certificate)certificate).checkValidity();
            KeyStore trust=KeyStore.getInstance(KeyStore.getDefaultType());trust.load(null);trust.setCertificateEntry("owner_relay_ca",certificate);
            TrustManagerFactory factory=TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm());factory.init(trust);X509TrustManager manager=(X509TrustManager)factory.getTrustManagers()[0];SSLContext ssl=SSLContext.getInstance("TLS");ssl.init(null,new TrustManager[]{manager},null);builder.sslSocketFactory(ssl.getSocketFactory(),manager);
        }
        return builder.build();
    }
    JSONObject json() { return Json.obj("base_url",baseUrl,"device_id",deviceId,"credential",credential,"ca",ca,"packages",packages,"allow_insecure_http",allowInsecureHttp); }
    void save(Context context) throws Exception {
        Cipher cipher=Cipher.getInstance("AES/GCM/NoPadding");cipher.init(Cipher.ENCRYPT_MODE,key());String body=Base64.encodeToString(cipher.doFinal(json().toString().getBytes(StandardCharsets.UTF_8)),Base64.NO_WRAP);
        if(!context.getSharedPreferences("relay",0).edit().putString("ciphertext",body).putString("iv",Base64.encodeToString(cipher.getIV(),Base64.NO_WRAP)).commit())throw new IOException("无法保存设备凭据");
    }
    static RelayConfig load(Context context) throws Exception {
        android.content.SharedPreferences prefs=context.getSharedPreferences("relay",0);String raw=prefs.getString("ciphertext",null);if(raw==null)return null;
        Cipher cipher=Cipher.getInstance("AES/GCM/NoPadding");cipher.init(Cipher.DECRYPT_MODE,key(),new GCMParameterSpec(128,Base64.decode(prefs.getString("iv",""),Base64.DEFAULT)));
        JSONObject v=RelayJson.parse(new String(cipher.doFinal(Base64.decode(raw,Base64.DEFAULT)),StandardCharsets.UTF_8));Object mode=v.opt("allow_insecure_http");if(mode!=null&&!(mode instanceof Boolean))throw new IOException("HTTP测试配置格式不正确");return new RelayConfig(v.getString("base_url"),v.getString("device_id"),v.getString("credential"),v.getString("ca"),v.getString("packages"),Boolean.TRUE.equals(mode));
    }
    private static javax.crypto.SecretKey key() throws Exception {
        KeyStore store=KeyStore.getInstance("AndroidKeyStore");store.load(null);String alias="monica-device-relay-v1";
        if(!store.containsAlias(alias)) { KeyGenerator generator=KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES,"AndroidKeyStore");generator.init(new KeyGenParameterSpec.Builder(alias,KeyProperties.PURPOSE_ENCRYPT|KeyProperties.PURPOSE_DECRYPT).setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).build());generator.generateKey(); }
        return (javax.crypto.SecretKey)store.getKey(alias,null);
    }
    static JSONObject post(OkHttpClient client,String url,JSONObject data,String token) throws Exception {
        Request.Builder request=new Request.Builder().url(url).post(RequestBody.create(data.toString(),MediaType.get("application/json; charset=utf-8")));if(token!=null)request.header("Authorization","Bearer "+token);
        try(Response response=client.newCall(request.build()).execute()) { if(!response.isSuccessful())throw new IOException("Relay HTTP "+response.code()+"；未自动重试");ResponseBody body=response.body();if(body==null)throw new IOException("Relay回复为空");String text=body.string();if(text.length()>262144)throw new IOException("Relay回复过长");return RelayJson.parse(text); }
    }
}
