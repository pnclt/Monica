package com.monica.agent;

import android.content.Context;
import android.security.keystore.*;
import android.util.Base64;
import org.json.*;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.security.KeyStore;
import javax.crypto.*;
import javax.crypto.spec.GCMParameterSpec;

/** API configuration stays on the phone, encrypted with an Android Keystore key. */
final class ModelConfig {
    final String baseUrl,model,apiKey;
    final boolean localHttp,jsonMode;
    ModelConfig(String baseUrl,String model,String apiKey,boolean localHttp,boolean jsonMode) {
        this.baseUrl=baseUrl.trim().replaceAll("/+$","");this.model=model.trim();this.apiKey=apiKey;
        this.localHttp=localHttp;this.jsonMode=jsonMode;
    }
    void validate() throws Exception {
        URI uri=new URI(baseUrl);String scheme=uri.getScheme(),host=uri.getHost();
        if(host==null||uri.getUserInfo()!=null||uri.getQuery()!=null||uri.getFragment()!=null)throw new IllegalArgumentException("API地址格式不正确");
        if(!"https".equals(scheme)&&!("http".equals(scheme)&&localHttp&&isPrivateLiteral(host)))throw new IllegalArgumentException("请使用HTTPS；仅显式启用的本机／内网测试允许HTTP");
        if(model.isEmpty()||model.length()>200||apiKey.contains("\n")||apiKey.contains("\r"))throw new IllegalArgumentException("模型名或密钥格式不正确");
    }
    static boolean isPrivateLiteral(String host) {
        if(host.equals("localhost")||host.equals("127.0.0.1")||host.equals("[::1]")||host.equals("::1"))return true;
        String[] parts=host.split("\\.");if(parts.length!=4)return false;
        int[] n=new int[4];try { for(int i=0;i<4;i++) { n[i]=Integer.parseInt(parts[i]);if(n[i]<0||n[i]>255||!parts[i].equals(Integer.toString(n[i])))return false; } }catch(Exception e) { return false; }
        return n[0]==10||(n[0]==192&&n[1]==168)||(n[0]==172&&n[1]>=16&&n[1]<=31);
    }
    private static javax.crypto.SecretKey key() throws Exception {
        KeyStore store=KeyStore.getInstance("AndroidKeyStore");store.load(null);
        if(!store.containsAlias("monica-model-config-v1")) {
            KeyGenerator gen=KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES,"AndroidKeyStore");
            gen.init(new KeyGenParameterSpec.Builder("monica-model-config-v1",KeyProperties.PURPOSE_ENCRYPT|KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).build());gen.generateKey();
        }
        return (javax.crypto.SecretKey)store.getKey("monica-model-config-v1",null);
    }
    void save(Context c) throws Exception {
        validate();Cipher cipher=Cipher.getInstance("AES/GCM/NoPadding");cipher.init(Cipher.ENCRYPT_MODE,key());
        String raw=Json.obj("base_url",baseUrl,"model",model,"api_key",apiKey,"local_http",localHttp,"json_mode",jsonMode).toString();
        String encrypted=Base64.encodeToString(cipher.doFinal(raw.getBytes(StandardCharsets.UTF_8)),Base64.NO_WRAP);
        c.getSharedPreferences("model",0).edit().putString("ciphertext",encrypted).putString("iv",Base64.encodeToString(cipher.getIV(),Base64.NO_WRAP)).commit();
    }
    static ModelConfig load(Context c) throws Exception {
        android.content.SharedPreferences prefs=c.getSharedPreferences("model",0);String encrypted=prefs.getString("ciphertext",null);if(encrypted==null)return null;
        Cipher cipher=Cipher.getInstance("AES/GCM/NoPadding");cipher.init(Cipher.DECRYPT_MODE,key(),new GCMParameterSpec(128,Base64.decode(prefs.getString("iv",""),Base64.NO_WRAP)));
        JSONObject v=new JSONObject(new String(cipher.doFinal(Base64.decode(encrypted,Base64.NO_WRAP)),StandardCharsets.UTF_8));
        ModelConfig config=new ModelConfig(v.getString("base_url"),v.getString("model"),v.getString("api_key"),v.getBoolean("local_http"),v.getBoolean("json_mode"));config.validate();return config;
    }
}
