package com.monica.agent;
import android.os.SystemClock;
import java.io.*;
import java.security.*;
import java.util.*;
import org.json.*;
import okhttp3.*;

/** Every authenticated response is verified before JSON/PNG or error codes are consumed. */
final class ProductNetwork {
    final RelayConfig cfg;final OkHttpClient http;final PrivateKey key;final PublicKey serverKey;
    final long signedTime,elapsed;final ProductCrypto.Replay incoming=new ProductCrypto.Replay();
    ProductNetwork(RelayConfig cfg,OkHttpClient http) throws Exception { this.cfg=cfg;this.http=http;key=ProductKeys.privateKey(cfg.keyAlias);JSONObject identity=identity(http,cfg.baseUrl,cfg.serverKeyId);serverKey=ProductCrypto.publicKey(identity.getString("signing_public_key"));signedTime=identity.getLong("server_time_ms");elapsed=SystemClock.elapsedRealtime(); }
    long nowMs() { return signedTime+SystemClock.elapsedRealtime()-elapsed; }
    static byte[] read(Response response,int max) throws Exception { if(response.body()==null)throw new IOException("Empty Relay response");try(InputStream in=response.body().byteStream();ByteArrayOutputStream out=new ByteArrayOutputStream()) { byte[] b=new byte[8192];int n;while((n=in.read(b))!=-1) { if(out.size()+n>max)throw new IOException("Relay response limit");out.write(b,0,n); }return out.toByteArray(); } }
    static JSONObject identity(OkHttpClient http,String base,String pin) throws Exception {
        try(Response response=http.newCall(new Request.Builder().url(base+"/v2/identity").build()).execute()) {
            if(!response.isSuccessful())throw new IOException("Identity unavailable");JSONObject envelope=RelayJson.parse(new String(read(response,32768),ProductCrypto.UTF8));if(!ProductCrypto.PROTOCOL.equals(envelope.getString("protocol")))throw new SecurityException("Identity protocol");return ProductCrypto.identity(ProductCrypto.unb64(envelope.getString("profile_b64"),16384),envelope.getString("proof"),pin);
        }
    }
    static JSONObject verifyResponse(Response response,byte[] bytes,String proof,PublicKey serverKey,String serverId,String audience,String requestJti,long now) throws Exception {
        ProductCrypto.response(response.code(),bytes,proof,serverKey,serverId,audience,requestJti,now);return new JSONObject();
    }
    static final class SignedRequest { final Request request;final String jti;SignedRequest(Request request,String jti) { this.request=request;this.jti=jti; } }
    SignedRequest request(String method,String path,byte[] body,String mime,Map<String,String> headers) throws Exception {
        JSONObject claims=ProductCrypto.requestClaims(cfg.identityId,cfg.serverKeyId,nowMs()/1000,method,path,body);String jti=claims.getString("jti");Request.Builder b=new Request.Builder().url(cfg.baseUrl+path).header("Authorization","MonicaRSA "+ProductCrypto.sign(key,"monica-request+jwt",cfg.identityId,claims));if(headers!=null)for(Map.Entry<String,String> e:headers.entrySet())b.header(e.getKey(),e.getValue());b.method(method,"GET".equals(method)?null:RequestBody.create(body,MediaType.get(mime)));return new SignedRequest(b.build(),jti);
    }
    JSONObject response(Response response,String requestJti) throws Exception { byte[] bytes=read(response,1048576);verifyResponse(response,bytes,response.header("X-Monica-Response"),serverKey,cfg.serverKeyId,cfg.identityId,requestJti,nowMs()/1000);JSONObject result=RelayJson.parse(new String(bytes,ProductCrypto.UTF8));if(!response.isSuccessful())throw new SignedError(response.code(),result);return result; }
    static final class SignedError extends IOException { final int status;final JSONObject details;SignedError(int status,JSONObject details) { super("Authenticated Relay error "+status);this.status=status;this.details=details; } }
    String frame(JSONObject data,String channel) throws Exception { return ProductCrypto.sign(key,"monica-ws+jwt",cfg.identityId,ProductCrypto.claims(cfg.identityId,cfg.serverKeyId,nowMs()/1000).put("channel_id",channel).put("data",data)); }
    JSONObject unframe(String compact,String channel) throws Exception { return ProductCrypto.frame(compact,serverKey,cfg.serverKeyId,cfg.identityId,channel,nowMs()/1000,incoming); }
}
