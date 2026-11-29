package com.monica.agent;

import org.json.*;
import java.nio.charset.StandardCharsets;
import java.util.*;

/** Strict bounded JSON, including duplicate-key rejection, and stable local ledger serialization. */
final class RelayJson {
    private final String source;private int pos;
    private RelayJson(String source) { this.source=source; }
    static JSONObject parse(String text) throws Exception {
        if(text.getBytes(StandardCharsets.UTF_8).length>1048576)throw new IllegalArgumentException("Relay message too large");
        RelayJson p=new RelayJson(text);Object value=p.value(0);p.space();if(p.pos!=text.length()||!(value instanceof JSONObject))throw new IllegalArgumentException("Expected one JSON object");return (JSONObject)value;
    }
    private void space() { while(pos<source.length()&&" \r\n\t".indexOf(source.charAt(pos))>=0)pos++; }
    private char take() { if(pos>=source.length())throw new IllegalArgumentException("Incomplete JSON");return source.charAt(pos++); }
    private Object value(int depth) throws Exception {
        if(depth>32)throw new IllegalArgumentException("JSON nesting limit");space();char c=take();
        if(c=='{') { JSONObject out=new JSONObject();Set<String> keys=new HashSet<>();space();if(pos<source.length()&&source.charAt(pos)=='}') { pos++;return out; }
            while(true) { space();if(take()!='"')throw new IllegalArgumentException("Object key must be a string");String k=string();if(!keys.add(k))throw new IllegalArgumentException("Duplicate JSON key");space();if(take()!=':')throw new IllegalArgumentException("Missing colon");out.put(k,value(depth+1));space();char end=take();if(end=='}')return out;if(end!=',')throw new IllegalArgumentException("Missing separator"); }
        }
        if(c=='[') { JSONArray out=new JSONArray();space();if(pos<source.length()&&source.charAt(pos)==']') { pos++;return out; }while(true) { out.put(value(depth+1));space();char end=take();if(end==']')return out;if(end!=',')throw new IllegalArgumentException("Missing separator"); } }
        if(c=='"')return string();
        int start=pos-1;while(pos<source.length()&&",]} \r\n\t".indexOf(source.charAt(pos))<0)pos++;String token=source.substring(start,pos);
        if(token.equals("true"))return true;if(token.equals("false"))return false;if(token.equals("null"))return JSONObject.NULL;
        if(!token.matches("-?(0|[1-9][0-9]*)(\\.[0-9]+)?([eE][+-]?[0-9]+)?"))throw new IllegalArgumentException("Invalid JSON value");
        if(!token.contains(".")&&!token.contains("e")&&!token.contains("E"))return Long.parseLong(token);double n=Double.parseDouble(token);if(!Double.isFinite(n))throw new IllegalArgumentException("Nonfinite number");return n;
    }
    private String string() {
        StringBuilder out=new StringBuilder();while(true) { char c=take();if(c=='"')return out.toString();if(c<32)throw new IllegalArgumentException("Control character in JSON");
            if(c!='\\')out.append(c);else { char e=take();switch(e) { case '"':case '\\':case '/':out.append(e);break;case 'b':out.append('\b');break;case 'f':out.append('\f');break;case 'n':out.append('\n');break;case 'r':out.append('\r');break;case 't':out.append('\t');break;case 'u':if(pos+4>source.length())throw new IllegalArgumentException("Invalid escape");String hex=source.substring(pos,pos+4);if(!hex.matches("[0-9a-fA-F]{4}"))throw new IllegalArgumentException("Invalid escape");out.append((char)Integer.parseInt(hex,16));pos+=4;break;default:throw new IllegalArgumentException("Invalid escape");} }
        }
    }
    static String canonical(Object value) throws Exception {
        if(value==null||value==JSONObject.NULL)return "null";
        if(value instanceof JSONObject) { JSONObject object=(JSONObject)value;List<String> keys=new ArrayList<>();Iterator<String> i=object.keys();while(i.hasNext())keys.add(i.next());Collections.sort(keys);StringBuilder out=new StringBuilder("{");for(String k:keys) { if(out.length()>1)out.append(',');out.append(JSONObject.quote(k)).append(':').append(canonical(object.get(k))); }return out.append('}').toString(); }
        if(value instanceof JSONArray) { JSONArray a=(JSONArray)value;StringBuilder out=new StringBuilder("[");for(int i=0;i<a.length();i++) { if(i>0)out.append(',');out.append(canonical(a.get(i))); }return out.append(']').toString(); }
        if(value instanceof String)return JSONObject.quote((String)value);if(value instanceof Number) { if(!Double.isFinite(((Number)value).doubleValue()))throw new IllegalArgumentException("Nonfinite number");return JSONObject.numberToString((Number)value); }if(value instanceof Boolean)return value.toString();throw new IllegalArgumentException("Unsupported JSON type");
    }
    static void keys(JSONObject object,String... names) throws Exception { Set<String> expected=new HashSet<>(Arrays.asList(names));if(object.length()!=expected.size())throw new IllegalArgumentException("Unsupported command fields");Iterator<String> i=object.keys();while(i.hasNext())if(!expected.contains(i.next()))throw new IllegalArgumentException("Unsupported command fields"); }
    static long integer(JSONObject o,String name,long min,long max) throws Exception { Object v=o.get(name);if(!(v instanceof Number))throw new IllegalArgumentException("Expected integer");double d=((Number)v).doubleValue();long n=((Number)v).longValue();if(!Double.isFinite(d)||d!=n||n<min||n>max)throw new IllegalArgumentException("Invalid integer");return n; }
}
