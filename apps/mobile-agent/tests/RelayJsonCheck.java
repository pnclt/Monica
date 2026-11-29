package com.monica.agent;

import org.json.*;

/** Host executable security invariants; does not stand in for Android/TLS/gesture integration. */
public final class RelayJsonCheck {
    public static void main(String[] args) throws Exception {
        JSONObject a=RelayJson.parse("{\"b\":[1,true,null],\"a\":\"中文\\n🙂\"}"),b=RelayJson.parse("{\"a\":\"中文\\n🙂\",\"b\":[1,true,null]}");
        if(!RelayJson.canonical(a).equals(RelayJson.canonical(b)))throw new AssertionError("Ledger hash depends on key order");
        String[] invalid={"{\"a\":1,\"a\":2}","{\"a\":NaN}","{\"a\":1e9999}","{\"a\":01}","{a:1}","{'a':1}","{\"a\":1,}","{}{}","[]","{\"a\":\"bad\nline\"}"};
        for(String text:invalid) { boolean rejected=false;try { RelayJson.parse(text); }catch(Exception expected) { rejected=true; }if(!rejected)throw new AssertionError("Invalid JSON accepted"); }
        JSONObject integer=RelayJson.parse("{\"n\":1796000000000}");if(RelayJson.integer(integer,"n",0,Long.MAX_VALUE)!=1796000000000L)throw new AssertionError("Timestamp precision lost");
        System.out.println("Relay strict JSON/canonicalization checks passed: 12 invariants");
    }
}
