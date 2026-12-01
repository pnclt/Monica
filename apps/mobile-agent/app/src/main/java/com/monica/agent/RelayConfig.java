package com.monica.agent;

import android.content.Context;
import android.security.keystore.*;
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

/** Product binding: pinned server SPKI and a Keystore key reference; no bearer credential. */
final class RelayConfig {
    static final String PROTOCOL="monica.executor.v1";
    final String baseUrl,deviceId,identityId,serverKeyId,serverSigningKey,serverEncryptionKey,keyAlias,ca,packages;
    final boolean allowInsecureHttp;final JSONArray grantedPackages,capabilities;
    RelayConfig(JSONObject v) throws Exception {
        if(!ProductCrypto.PROTOCOL.equals(v.getString("auth_protocol")))throw new SecurityException("请使用新连接码初始化");
        Object mode=v.get("allow_insecure_http");if(!(mode instanceof Boolean))throw new SecurityException("Invalid HTTP opt-in");allowInsecureHttp=(Boolean)mode;
        baseUrl=RelayEndpoint.normalize(v.getString("base_url"),allowInsecureHttp);ca=v.optString("ca","");RelayEndpoint.checkCa(baseUrl,ca);
        deviceId=v.getString("device_id");identityId=v.getString("identity_id");serverKeyId=v.getString("server_key_id");serverSigningKey=v.getString("server_signing_key");serverEncryptionKey=v.getString("server_encryption_key");keyAlias=v.getString("key_alias");packages=v.getString("packages");grantedPackages=v.getJSONArray("granted_packages");capabilities=v.getJSONArray("capabilities");
        if(!ProductCrypto.hash(ProductCrypto.publicKey(serverSigningKey).getEncoded()).equals(serverKeyId))throw new SecurityException("Server pin mismatch");
    }
    boolean permits(String pkg) { for(String p:packages.split("[,\\s]+"))if(p.equals(pkg))return true;return false; }
    OkHttpClient client() throws Exception { return client(baseUrl,allowInsecureHttp,ca); }
    static OkHttpClient client(String base,boolean allow,String ca) throws Exception {
        RelayEndpoint.normalize(base,allow);RelayEndpoint.checkCa(base,ca);
        OkHttpClient.Builder builder=new OkHttpClient.Builder().connectTimeout(10,TimeUnit.SECONDS).readTimeout(30,TimeUnit.SECONDS).writeTimeout(30,TimeUnit.SECONDS).followRedirects(false).followSslRedirects(false).retryOnConnectionFailure(false).pingInterval(25,TimeUnit.SECONDS);
        builder.addInterceptor(chain->{RelayEndpoint.checkRequest(base,allow,chain.request().url().isHttps());return chain.proceed(chain.request());});
        if(!ca.isEmpty()) {
            byte[] bytes=ca.startsWith("-----BEGIN")?ca.getBytes(StandardCharsets.US_ASCII):java.util.Base64.getDecoder().decode(ca.replaceAll("\\s",""));
            java.security.cert.Certificate certificate=CertificateFactory.getInstance("X.509").generateCertificate(new ByteArrayInputStream(bytes));((X509Certificate)certificate).checkValidity();KeyStore trust=KeyStore.getInstance(KeyStore.getDefaultType());trust.load(null);trust.setCertificateEntry("owner_relay_ca",certificate);TrustManagerFactory factory=TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm());factory.init(trust);X509TrustManager manager=(X509TrustManager)factory.getTrustManagers()[0];SSLContext ssl=SSLContext.getInstance("TLS");ssl.init(null,new TrustManager[]{manager},null);builder.sslSocketFactory(ssl.getSocketFactory(),manager);
        }
        return builder.build();
    }
    JSONObject json() throws Exception { return Json.obj("auth_protocol",ProductCrypto.PROTOCOL,"base_url",baseUrl,"device_id",deviceId,"identity_id",identityId,"server_key_id",serverKeyId,"server_signing_key",serverSigningKey,"server_encryption_key",serverEncryptionKey,"key_alias",keyAlias,"ca",ca,"packages",packages,"granted_packages",grantedPackages,"capabilities",capabilities,"allow_insecure_http",allowInsecureHttp); }
    void save(Context context) throws Exception { savePrivate(context,"relay",json()); }
    static RelayConfig load(Context context) throws Exception { JSONObject v=loadPrivate(context,"relay");if(v==null||!ProductCrypto.PROTOCOL.equals(v.optString("auth_protocol")))return null;return new RelayConfig(v); }
    static void savePrivate(Context context,String name,JSONObject value) throws Exception {
        Cipher cipher=Cipher.getInstance("AES/GCM/NoPadding");cipher.init(Cipher.ENCRYPT_MODE,key());String body=java.util.Base64.getEncoder().encodeToString(cipher.doFinal(ProductCrypto.bytes(value.toString())));
        if(!context.getSharedPreferences(name,0).edit().putString("ciphertext",body).putString("iv",java.util.Base64.getEncoder().encodeToString(cipher.getIV())).commit())throw new IOException("无法保存安全配置");
    }
    static JSONObject loadPrivate(Context context,String name) throws Exception {
        android.content.SharedPreferences prefs=context.getSharedPreferences(name,0);String raw=prefs.getString("ciphertext",null);if(raw==null)return null;
        Cipher cipher=Cipher.getInstance("AES/GCM/NoPadding");cipher.init(Cipher.DECRYPT_MODE,key(),new GCMParameterSpec(128,java.util.Base64.getDecoder().decode(prefs.getString("iv",""))));return RelayJson.parse(new String(cipher.doFinal(java.util.Base64.getDecoder().decode(raw)),StandardCharsets.UTF_8));
    }
    private static javax.crypto.SecretKey key() throws Exception { KeyStore store=KeyStore.getInstance("AndroidKeyStore");store.load(null);String alias="monica-device-relay-v1";if(!store.containsAlias(alias)) { KeyGenerator g=KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES,"AndroidKeyStore");g.init(new KeyGenParameterSpec.Builder(alias,KeyProperties.PURPOSE_ENCRYPT|KeyProperties.PURPOSE_DECRYPT).setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).build());g.generateKey(); }return (javax.crypto.SecretKey)store.getKey(alias,null); }
}
