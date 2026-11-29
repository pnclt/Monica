package com.monica.agent;

public final class RelayEndpointCheck {
    public static void main(String[] args) throws Exception {
        String base=RelayEndpoint.normalize(" https://relay.example/monica/ ");
        if(!base.equals("https://relay.example/monica")||!(base+"/v1/device/token").equals("https://relay.example/monica/v1/device/token")||!(base.replaceFirst("^https:","wss:")+"/v1/device/connect").equals("wss://relay.example/monica/v1/device/connect"))throw new AssertionError("Proxy prefix lost");
        if(!RelayEndpoint.normalize("https://192.168.3.18:8780/").equals("https://192.168.3.18:8780"))throw new AssertionError("LAN root changed");
        String[] rejected={"http://host/monica","https://user@host/monica","https://host/monica?x=1","https://host/monica#x","https://host//monica","https://host/monica//","https://host/../monica","https://host/%2e%2e/monica","https://host/monica%2fv1","https://host/monica/v1","https://host:0/monica","https://host:65536/monica","https://host:/monica","https://host/monica\\x"};
        for(String value:rejected) { boolean denied=false;try { RelayEndpoint.normalize(value); }catch(Exception expected) { denied=true; }if(!denied)throw new AssertionError("Accepted ambiguous endpoint "+value); }
        System.out.println("Relay HTTPS/prefix checks passed: root, HTTP/WSS prefix preservation and 14 rejected endpoint forms");
    }
}
