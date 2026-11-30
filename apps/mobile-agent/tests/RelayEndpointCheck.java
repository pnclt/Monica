package com.monica.agent;

public final class RelayEndpointCheck {
    public static void main(String[] args) throws Exception {
        String base=RelayEndpoint.normalize(" https://relay.example/monica/ ");
        if(!base.equals("https://relay.example/monica")||!(base+"/v1/device/token").equals("https://relay.example/monica/v1/device/token")||!RelayEndpoint.socketUrl(base,false).equals("wss://relay.example/monica/v1/device/connect"))throw new AssertionError("Proxy prefix lost");
        if(!RelayEndpoint.normalize("https://192.168.3.18:8780/").equals("https://192.168.3.18:8780"))throw new AssertionError("LAN root changed");
        String[] rejected={"http://host/monica","https://user@host/monica","https://host/monica?x=1","https://host/monica#x","https://host//monica","https://host/monica//","https://host/../monica","https://host/%2e%2e/monica","https://host/monica%2fv1","https://host/monica/v1","https://host:0/monica","https://host:65536/monica","https://host:/monica","https://host/monica\\x"};
        for(String value:rejected) { boolean denied=false;try { RelayEndpoint.normalize(value); }catch(Exception expected) { denied=true; }if(!denied)throw new AssertionError("Accepted ambiguous endpoint "+value); }
        String http=RelayEndpoint.normalize("http://relay.example/monica/",true);
        if(!http.equals("http://relay.example/monica")||!RelayEndpoint.socketUrl(http,true).equals("ws://relay.example/monica/v1/device/connect"))throw new AssertionError("Explicit HTTP/WS prefix lost");
        RelayEndpoint.checkCa(http,"");RelayEndpoint.checkCa(base,"explicit-ca");RelayEndpoint.checkRequest(http,true,false);RelayEndpoint.checkRequest(base,false,true);
        boolean caDenied=false;try { RelayEndpoint.checkCa(http,"explicit-ca"); }catch(IllegalArgumentException expected) { caDenied=true; }if(!caDenied)throw new AssertionError("HTTP silently ignored configured CA");
        String[] ambiguousHttp={"http://host/a?x=1","http://host/a#fragment","http://user@host/a","http://host//a","http://host/a//","http://host/%2e%2e/a","http://host/../a","ws://host/a","ftp://host/a"};
        for(String value:ambiguousHttp) { boolean denied=false;try { RelayEndpoint.normalize(value,true); }catch(Exception expected) { denied=true; }if(!denied)throw new AssertionError("HTTP opt-in accepted ambiguous endpoint "+value); }
        for(boolean mode:new boolean[]{false,true}) { boolean denied=false;try { RelayEndpoint.checkRequest(base,mode,false); }catch(java.io.IOException expected) { denied=true; }if(!denied)throw new AssertionError("HTTPS binding downgraded to HTTP"); }
        boolean implicitDenied=false;try { RelayEndpoint.checkRequest(http,false,false); }catch(java.io.IOException expected) { implicitDenied=true; }if(!implicitDenied)throw new AssertionError("HTTP request bypassed opt-in");
        System.out.println("Relay endpoint checks passed: explicit HTTP/WS prefix, HTTPS/WSS, CA isolation, no downgrade and 23 rejected endpoint forms");
    }
}
