package com.monica.agent;

import java.net.URI;
import java.io.IOException;

/** Explicit reverse-proxy prefixes; reject ambiguous paths instead of URL-decoding/normalizing them. */
final class RelayEndpoint {
    static String normalize(String value) throws Exception {
        return normalize(value,false);
    }
    static String normalize(String value,boolean allowInsecureHttp) throws Exception {
        String base=value.trim();URI uri=new URI(base);String path=uri.getRawPath();
        boolean secure="https".equals(uri.getScheme()),insecure="http".equals(uri.getScheme());
        if(!secure&&!(insecure&&allowInsecureHttp))throw new IllegalArgumentException("默认要求HTTPS；HTTP需明确勾选允许HTTP测试连接");
        if(uri.getHost()==null||uri.getUserInfo()!=null||uri.getRawQuery()!=null||uri.getRawFragment()!=null||uri.getPort()==0||uri.getPort()>65535||uri.getRawAuthority().endsWith(":"))throw new IllegalArgumentException("服务地址可带/monica前缀，不含/v1、用户信息、查询参数或片段");
        if(path.endsWith("/")) { path=path.substring(0,path.length()-1);base=base.substring(0,base.length()-1); }
        if(!path.matches("(?:/[A-Za-z0-9_-]+)*"))throw new IllegalArgumentException("路径前缀仅支持字母、数字、下划线和横线，禁止空路径段");
        if(path.equals("/v1")||path.endsWith("/v1"))throw new IllegalArgumentException("服务地址不含/v1");
        return base;
    }
    static void checkCa(String base,String ca) { if(base.startsWith("http:")&&!ca.trim().isEmpty())throw new IllegalArgumentException("HTTP测试连接不使用CA，请清空可信CA字段"); }
    static void checkRequest(String base,boolean allowInsecureHttp,boolean requestHttps) throws IOException { if(!requestHttps&&!(allowInsecureHttp&&base.startsWith("http:")))throw new IOException("当前绑定未启用HTTP测试模式"); }
    static String socketUrl(String value,boolean allowInsecureHttp) throws Exception { return normalize(value,allowInsecureHttp).replaceFirst("^https:","wss:").replaceFirst("^http:","ws:")+"/v1/device/connect"; }
    static String artifactPath(String id,String sha,String pkg) {
        if(!id.matches("[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}")||!sha.matches("[a-f0-9]{64}")||!pkg.matches("[A-Za-z_][A-Za-z0-9_]*(\\.[A-Za-z_][A-Za-z0-9_]*)+"))throw new IllegalArgumentException("Invalid signed artifact metadata");
        return "/v1/device/artifacts?frame_id="+id+"&frame_sha256="+sha+"&package="+pkg;
    }
}
