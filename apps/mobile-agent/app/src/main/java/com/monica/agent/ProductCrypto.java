package com.monica.agent;

import org.json.*;
import java.nio.charset.StandardCharsets;
import java.security.*;
import java.security.interfaces.RSAPublicKey;
import java.security.spec.*;
import java.util.*;
import javax.crypto.*;
import javax.crypto.spec.*;

/** Platform JCA only. Raw bytes, explicit algorithms and bounded replay protection. */
final class ProductCrypto {
    static final String PROTOCOL="monica.auth.v2";
    static final java.nio.charset.Charset UTF8=StandardCharsets.UTF_8;
    static byte[] bytes(String text) { return text.getBytes(UTF8); }
    static String b64(byte[] bytes) { return Base64.getUrlEncoder().withoutPadding().encodeToString(bytes); }
    static byte[] unb64(String text,int max) {
        if(text.length()>(max*4L/3+8)||!text.matches("[A-Za-z0-9_-]+"))throw new IllegalArgumentException("Invalid base64url");
        byte[] value=Base64.getUrlDecoder().decode(text);if(value.length>max||!b64(value).equals(text))throw new IllegalArgumentException("Noncanonical or oversized base64url");return value;
    }
    static String hash(byte[] bytes) throws Exception { byte[] digest=MessageDigest.getInstance("SHA-256").digest(bytes);StringBuilder out=new StringBuilder();for(byte b:digest)out.append(String.format(java.util.Locale.ROOT,"%02x",b&255));return out.toString(); }
    static RSAPublicKey publicKey(String pem) throws Exception {
        if(pem.length()>12000||!pem.startsWith("-----BEGIN PUBLIC KEY-----")||!pem.trim().endsWith("-----END PUBLIC KEY-----"))throw new IllegalArgumentException("Expected SPKI key");
        byte[] raw=Base64.getDecoder().decode(pem.replace("-----BEGIN PUBLIC KEY-----","").replace("-----END PUBLIC KEY-----","").replaceAll("\\s",""));
        RSAPublicKey key=(RSAPublicKey)KeyFactory.getInstance("RSA").generatePublic(new X509EncodedKeySpec(raw));
        if(key.getModulus().bitLength()<2048||key.getModulus().bitLength()>4096||!key.getPublicExponent().equals(java.math.BigInteger.valueOf(65537)))throw new IllegalArgumentException("Unsupported RSA key");return key;
    }
    static String pem(PublicKey key) { return "-----BEGIN PUBLIC KEY-----\n"+Base64.getMimeEncoder(64,new byte[]{10}).encodeToString(key.getEncoded())+"\n-----END PUBLIC KEY-----\n"; }
    static String sign(PrivateKey key,String typ,String kid,JSONObject claims) throws Exception {
        JSONObject header=new JSONObject();header.put("alg","RS256");header.put("typ",typ);header.put("kid",kid);
        String input=b64(bytes(header.toString()))+"."+b64(bytes(claims.toString()));Signature signer=Signature.getInstance("SHA256withRSA");signer.initSign(key);signer.update(bytes(input));return input+"."+b64(signer.sign());
    }
    static JSONObject verify(String compact,PublicKey key,String typ,String kid,String audience,long nowSeconds) throws Exception {
        if(compact==null||compact.length()>2097152)throw new SecurityException("Missing or oversized signature");String[] parts=compact.split("\\.",-1);if(parts.length!=3)throw new SecurityException("Invalid JWS");
        JSONObject header=RelayJson.parse(new String(unb64(parts[0],8192),UTF8));RelayJson.keys(header,"alg","typ","kid");
        if(!"RS256".equals(header.getString("alg"))||!typ.equals(header.getString("typ"))||!kid.equals(header.getString("kid")))throw new SecurityException("Wrong JWS identity or algorithm");
        Signature verifier=Signature.getInstance("SHA256withRSA");verifier.initVerify(key);verifier.update(bytes(parts[0]+"."+parts[1]));if(!verifier.verify(unb64(parts[2],1024)))throw new SecurityException("Invalid signature");
        JSONObject claims=RelayJson.parse(new String(unb64(parts[1],1048576),UTF8));
        if(!kid.equals(claims.getString("iss"))||!audience.equals(claims.getString("aud")))throw new SecurityException("Wrong audience or issuer");
        long iat=integer(claims,"iat"),exp=integer(claims,"exp");if(exp<=iat||exp-iat>60||iat>nowSeconds+5||exp<nowSeconds-5)throw new SecurityException("Signature expired or clock invalid");
        uuid(claims.getString("jti"));return claims;
    }
    static long integer(JSONObject value,String name) throws Exception { Object raw=value.get(name);if(!(raw instanceof Integer)&&!(raw instanceof Long))throw new SecurityException("Expected integer claim");long n=((Number)raw).longValue();if(n<0)throw new SecurityException("Negative claim");return n; }
    static void uuid(String value) { if(!value.matches("[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}"))throw new SecurityException("Expected UUID"); }
    static JSONObject claims(String issuer,String audience,long now) throws Exception { return new JSONObject().put("iss",issuer).put("aud",audience).put("iat",now).put("exp",now+45).put("jti",UUID.randomUUID().toString()); }
    static JSONObject requestClaims(String issuer,String audience,long now,String method,String path,byte[] body) throws Exception {
        if(!method.matches("[A-Z]+")||!path.startsWith("/v1/")||path.contains("#"))throw new SecurityException("Invalid signed application target");
        return claims(issuer,audience,now).put("sub",issuer).put("htm",method).put("htu",path).put("body_sha256",hash(body));
    }
    static byte[] encrypt(PublicKey key,byte[] plaintext) throws Exception {
        int maximum=(((RSAPublicKey)key).getModulus().bitLength()+7)/8-66;if(plaintext.length>maximum)throw new SecurityException("Invitation exceeds OAEP capacity");
        Cipher cipher=Cipher.getInstance("RSA/ECB/OAEPPadding");cipher.init(Cipher.ENCRYPT_MODE,key,new OAEPParameterSpec("SHA-256","MGF1",MGF1ParameterSpec.SHA256,PSource.PSpecified.DEFAULT));return cipher.doFinal(plaintext);
    }
    static JSONObject identity(byte[] profileBytes,String proof,String pin) throws Exception {
        JSONObject profile=RelayJson.parse(new String(profileBytes,UTF8));PublicKey key=publicKey(profile.getString("signing_public_key"));
        if(!pin.equals(hash(key.getEncoded()))||!pin.equals(profile.getString("server_key_id")))throw new SecurityException("Server pin mismatch");
        JSONObject claims=verify(proof,key,"monica-bootstrap+jwt",pin,"monica-bootstrap",integer(profile,"server_time_ms")/1000);
        if(!hash(profileBytes).equals(claims.getString("body_sha256")))throw new SecurityException("Identity hash mismatch");publicKey(profile.getString("encryption_public_key"));return profile;
    }
    static void response(int status,byte[] body,String proof,PublicKey serverKey,String serverId,String audience,String requestJti,long now) throws Exception {
        JSONObject signed=verify(proof,serverKey,"monica-response+jwt",serverId,audience,now);if(!requestJti.equals(signed.getString("request_jti"))||integer(signed,"status")!=status||!hash(body).equals(signed.getString("body_sha256")))throw new SecurityException("Response request/status/body mismatch");
    }
    static JSONObject frame(String compact,PublicKey serverKey,String serverId,String identity,String channel,long now,Replay replay) throws Exception {
        JSONObject claims=verify(compact,serverKey,"monica-ws+jwt",serverId,identity,now);if(!channel.equals(claims.getString("channel_id")))throw new SecurityException("Wrong WebSocket channel");replay.accept(claims,now);JSONObject data=claims.getJSONObject("data");if(bytes(data.toString()).length>1048576)throw new SecurityException("Frame too large");return data;
    }
    static final class Replay {
        private final LinkedHashMap<String,Long> live=new LinkedHashMap<>();
        synchronized void accept(JSONObject claims,long now) throws Exception { Iterator<Map.Entry<String,Long>> i=live.entrySet().iterator();while(i.hasNext())if(i.next().getValue()<now-5)i.remove();String id=claims.getString("jti");if(live.containsKey(id)||live.size()>=4096)throw new SecurityException("Replay or channel capacity reached");live.put(id,integer(claims,"exp")); }
    }
    static final class Invitation {
        final String base,pin,token;final boolean http;
        Invitation(String code) throws Exception {
            if(!code.startsWith("MONICA2.")||code.length()>16384)throw new IllegalArgumentException("请使用控制台生成的MONICA2连接码");JSONObject v=RelayJson.parse(new String(unb64(code.substring(8),12000),UTF8));
            RelayJson.keys(v,"version","server_url","server_key_id","invitation_token","role","allow_insecure_http");
            if(integer(v,"version")!=2||!"device".equals(v.getString("role"))||!(v.get("allow_insecure_http") instanceof Boolean))throw new IllegalArgumentException("此连接码不是手机邀请");
            http=v.getBoolean("allow_insecure_http");base=RelayEndpoint.normalize(v.getString("server_url"),http);pin=v.getString("server_key_id");token=v.getString("invitation_token");if(!pin.matches("[a-f0-9]{64}")||token.isEmpty()||token.length()>180)throw new IllegalArgumentException("连接码格式无效");
        }
    }
}
