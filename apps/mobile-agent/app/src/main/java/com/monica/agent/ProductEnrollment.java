package com.monica.agent;
import android.content.Context;
import java.util.*;
import java.security.*;
import org.json.*;
import okhttp3.*;

/** Owner-triggered registration; pending bytes/key survive a lost response for explicit retry. */
final class ProductEnrollment {
    final JSONObject state;final ProductCrypto.Invitation invite;final String ticket,alias;final byte[] registration;
    private ProductEnrollment(JSONObject state) throws Exception { this.state=state;invite=new ProductCrypto.Invitation(state.getString("code"));ticket=state.getString("ticket");alias=state.getString("key_alias");registration=ProductCrypto.unb64(state.getString("registration_b64"),12000); }
    static synchronized ProductEnrollment prepare(Context c,String code,String name) throws Exception {
        ProductCrypto.Invitation invite=new ProductCrypto.Invitation(code);JSONObject old=RelayConfig.loadPrivate(c,"enrollment-v2");
        if(old!=null&&code.equals(old.optString("code"))&&RelayStore.get(c).pairingCurrent(old.optString("ticket")))return new ProductEnrollment(old);
        if(old!=null)ProductKeys.delete(old.optString("key_alias"));String ticket=RelayStore.get(c).beginPairing(),alias="monica-product-"+UUID.randomUUID();KeyPair key=ProductKeys.create(alias);
        byte[] registration=ProductCrypto.bytes(Json.obj("role","device","name",name,"public_key",ProductCrypto.pem(key.getPublic()),"install_id",RelayStore.get(c).installId()).toString());
        JSONObject state=Json.obj("code",code,"ticket",ticket,"key_alias",alias,"registration_b64",ProductCrypto.b64(registration));RelayConfig.savePrivate(c,"enrollment-v2",state);return new ProductEnrollment(state);
    }
    RelayConfig register(String ca) throws Exception {
        RelayEndpoint.checkCa(invite.base,ca);OkHttpClient http=RelayConfig.client(invite.base,invite.http,ca);
        try {
            JSONObject profile=ProductNetwork.identity(http,invite.base,invite.pin);long serverMs=ProductCrypto.integer(profile,"server_time_ms"),start=android.os.SystemClock.elapsedRealtime();PublicKey signing=ProductCrypto.publicKey(profile.getString("signing_public_key")),encryption=ProductCrypto.publicKey(profile.getString("encryption_public_key"));
            byte[] ciphertext=ProductCrypto.encrypt(encryption,ProductCrypto.bytes(Json.obj("token",invite.token,"registration_sha256",ProductCrypto.hash(registration)).toString()));String fingerprint=ProductCrypto.hash(ProductKeys.publicKey(alias).getEncoded());
            JSONObject claims=ProductCrypto.claims(fingerprint,invite.pin,(serverMs+android.os.SystemClock.elapsedRealtime()-start)/1000).put("sub",fingerprint).put("body_sha256",ProductCrypto.hash(registration)).put("invitation_sha256",ProductCrypto.hash(ciphertext));
            JSONObject payload=Json.obj("protocol",ProductCrypto.PROTOCOL,"registration_b64",ProductCrypto.b64(registration),"invitation_ciphertext",ProductCrypto.b64(ciphertext),"proof",ProductCrypto.sign(ProductKeys.privateKey(alias),"monica-register+jwt",fingerprint,claims));
            try(Response response=http.newCall(new Request.Builder().url(invite.base+"/v2/register").post(RequestBody.create(ProductCrypto.bytes(payload.toString()),MediaType.get("application/json"))).build()).execute()) {
                byte[] bytes=ProductNetwork.read(response,65536);ProductNetwork.verifyResponse(response,bytes,response.header("X-Monica-Response"),signing,invite.pin,fingerprint,claims.getString("jti"),(serverMs+android.os.SystemClock.elapsedRealtime()-start)/1000);JSONObject reply=RelayJson.parse(new String(bytes,ProductCrypto.UTF8));if(!response.isSuccessful())throw new ProductNetwork.SignedError(response.code(),reply);
                if(!ProductCrypto.PROTOCOL.equals(reply.getString("protocol"))||!"device".equals(reply.getString("role"))||!invite.pin.equals(reply.getString("server_key_id")))throw new SecurityException("注册身份不符");JSONArray allowed=reply.getJSONArray("allowed_packages");StringJoiner packages=new StringJoiner(",");for(int i=0;i<allowed.length();i++)packages.add(allowed.getString(i));
                return new RelayConfig(Json.obj("auth_protocol",ProductCrypto.PROTOCOL,"base_url",invite.base,"allow_insecure_http",invite.http,"device_id",reply.getString("device_id"),"identity_id",reply.getString("identity_id"),"server_key_id",invite.pin,"server_signing_key",profile.getString("signing_public_key"),"server_encryption_key",profile.getString("encryption_public_key"),"key_alias",alias,"ca",ca,"packages",packages.toString(),"granted_packages",allowed,"capabilities",reply.getJSONArray("capabilities")));
            }
        }finally { RelayCleanup.execute(()->{try { http.connectionPool().evictAll(); }finally { http.dispatcher().executorService().shutdown(); }}); }
    }
    static void cancelPending(Context c) throws Exception { JSONObject old=RelayConfig.loadPrivate(c,"enrollment-v2");if(old!=null)ProductKeys.delete(old.optString("key_alias"));c.getSharedPreferences("enrollment-v2",0).edit().clear().commit(); }
}
