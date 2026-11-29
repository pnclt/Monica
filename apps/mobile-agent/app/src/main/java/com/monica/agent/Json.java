package com.monica.agent;
import org.json.JSONObject;
final class Json {
    static JSONObject obj(Object... pairs) {
        JSONObject value=new JSONObject();
        try { for(int i=0;i<pairs.length;i+=2)value.put((String)pairs[i],pairs[i+1]); }
        catch(Exception e) { throw new IllegalArgumentException(e); }
        return value;
    }
}
