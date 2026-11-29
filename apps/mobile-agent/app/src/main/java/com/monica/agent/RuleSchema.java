package com.monica.agent;

import org.json.*;
import java.util.*;

/** Deliberately bounded interpreter for the keywords in our shipped page-proposal-v1 schema. */
final class RuleSchema {
    private final JSONObject root;
    RuleSchema(JSONObject root) { this.root=root; }
    void check(Object value) throws Exception { check(value,root,0); }
    private void check(Object value,JSONObject schema,int depth) throws Exception {
        if(depth>32)throw new IllegalArgumentException("Rule nesting exceeds limit");
        if(schema.has("$ref")) { String ref=schema.getString("$ref");if(!ref.startsWith("#/$defs/"))bad();check(value,root.getJSONObject("$defs").getJSONObject(ref.substring(8)),depth+1);return; }
        if(schema.has("oneOf")) {
            int count=0;JSONArray options=schema.getJSONArray("oneOf");for(int i=0;i<options.length();i++)try { check(value,options.getJSONObject(i),depth+1);count++; }catch(Exception ignored) { }
            if(count!=1)bad();return;
        }
        if(schema.has("const")&&!schema.get("const").equals(value))bad();
        if(schema.has("enum")) { boolean found=false;JSONArray options=schema.getJSONArray("enum");for(int i=0;i<options.length();i++)found|=options.get(i).equals(value);if(!found)bad(); }
        String type=schema.optString("type");
        if("object".equals(type)) {
            if(!(value instanceof JSONObject))bad();JSONObject object=(JSONObject)value,properties=schema.getJSONObject("properties");
            JSONArray required=schema.optJSONArray("required");if(required!=null)for(int i=0;i<required.length();i++)if(!object.has(required.getString(i)))bad();
            Iterator<String> names=object.keys();while(names.hasNext()) { String name=names.next();if(!properties.has(name))bad();check(object.get(name),properties.getJSONObject(name),depth+1); }
        } else if("array".equals(type)) {
            if(!(value instanceof JSONArray))bad();JSONArray array=(JSONArray)value;
            if(array.length()<schema.optInt("minItems",0)||array.length()>schema.optInt("maxItems",1024))bad();
            Set<String> seen=new HashSet<>();for(int i=0;i<array.length();i++) { Object item=array.get(i);if(schema.optBoolean("uniqueItems")&&!seen.add(item.toString()))bad();check(item,schema.getJSONObject("items"),depth+1); }
        } else if("string".equals(type)) {
            if(!(value instanceof String))bad();String text=(String)value;
            if(text.length()<schema.optInt("minLength",0)||text.length()>schema.optInt("maxLength",4096))bad();
            if(schema.has("pattern")&&!text.matches(schema.getString("pattern")))bad();
        } else if("boolean".equals(type)) { if(!(value instanceof Boolean))bad(); }
        else if("number".equals(type)||"integer".equals(type)) {
            if(!(value instanceof Number))bad();double n=((Number)value).doubleValue();
            if(!Double.isFinite(n)||("integer".equals(type)&&n!=Math.rint(n))||n<schema.optDouble("minimum",-Double.MAX_VALUE)||n>schema.optDouble("maximum",Double.MAX_VALUE))bad();
        }
    }
    private static void bad() { throw new IllegalArgumentException("Proposal does not match page-proposal-v1"); }
}
