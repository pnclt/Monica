package com.monica.agent;

import java.net.URI;

/** Explicit reverse-proxy prefixes; reject ambiguous paths instead of URL-decoding/normalizing them. */
final class RelayEndpoint {
    static String normalize(String value) throws Exception {
        String base=value.trim();URI uri=new URI(base);String path=uri.getRawPath();
        if(!"https".equals(uri.getScheme())||uri.getHost()==null||uri.getUserInfo()!=null||uri.getRawQuery()!=null||uri.getRawFragment()!=null||uri.getPort()==0||uri.getPort()>65535||uri.getRawAuthority().endsWith(":"))throw new IllegalArgumentException("请输入HTTPS地址，可带/monica前缀，不含/v1、查询参数或片段");
        if(path.endsWith("/")) { path=path.substring(0,path.length()-1);base=base.substring(0,base.length()-1); }
        if(!path.matches("(?:/[A-Za-z0-9_-]+)*"))throw new IllegalArgumentException("路径前缀仅支持字母、数字、下划线和横线，禁止空路径段");
        if(path.equals("/v1")||path.endsWith("/v1"))throw new IllegalArgumentException("服务地址不含/v1");
        return base;
    }
}
