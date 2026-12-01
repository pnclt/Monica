package com.monica.agent;

import android.content.*;
import android.database.Cursor;
import android.database.sqlite.*;
import org.json.*;
import java.nio.charset.StandardCharsets;
import java.util.*;

/** SQLite truth for outbox/command idempotency; uncertain Android submissions are never replayed. */
final class RelayStore extends SQLiteOpenHelper {
    private static RelayStore instance;
    static synchronized RelayStore get(Context c) { if(instance==null)instance=new RelayStore(c.getApplicationContext());return instance; }
    private RelayStore(Context c) { super(c,"relay-v1.sqlite",null,2);setWriteAheadLoggingEnabled(true); }
    public void onCreate(SQLiteDatabase db) {
        db.execSQL("CREATE TABLE meta(k TEXT PRIMARY KEY,v TEXT NOT NULL)");
        db.execSQL("CREATE TABLE events(seq INTEGER PRIMARY KEY AUTOINCREMENT,event_id TEXT NOT NULL UNIQUE,raw TEXT NOT NULL)");
        db.execSQL("CREATE TABLE commands(id TEXT PRIMARY KEY,hash TEXT NOT NULL,state TEXT NOT NULL,receipt TEXT,seq INTEGER NOT NULL DEFAULT 0)");
        db.execSQL("CREATE TABLE revoked(session TEXT PRIMARY KEY,fence INTEGER NOT NULL)");
        db.execSQL("CREATE TABLE cancelled(id TEXT PRIMARY KEY,at_ms INTEGER NOT NULL)");
    }
    public void onUpgrade(SQLiteDatabase db,int old,int version) { if(old==1&&version==2) { db.execSQL("CREATE TABLE IF NOT EXISTS cancelled(id TEXT PRIMARY KEY,at_ms INTEGER NOT NULL)");return; }throw new IllegalStateException("Unsupported relay DB migration"); }
    synchronized String installId() { String id=meta("install_id",null);if(id==null) { id=UUID.randomUUID().toString();set("install_id",id); }return id; }
    synchronized String meta(String key,String fallback) { try(Cursor c=getReadableDatabase().rawQuery("SELECT v FROM meta WHERE k=?",new String[]{key})) { return c.moveToFirst()?c.getString(0):fallback; } }
    synchronized void set(String key,String value) { ContentValues v=new ContentValues();v.put("k",key);v.put("v",value);getWritableDatabase().insertWithOnConflict("meta",null,v,SQLiteDatabase.CONFLICT_REPLACE); }
    synchronized long nextEpoch() { long epoch=Long.parseLong(meta("execution_epoch","0"))+1;set("execution_epoch",Long.toString(epoch));return epoch; }
    synchronized long maxFence() { return Long.parseLong(meta("max_fence","0")); }
    synchronized void maxFence(long fence) { set("max_fence",Long.toString(fence)); }
    synchronized void revoke(String session,long fence) { ContentValues v=new ContentValues();v.put("session",session);v.put("fence",fence);getWritableDatabase().insertWithOnConflict("revoked",null,v,SQLiteDatabase.CONFLICT_REPLACE); }
    synchronized boolean revoked(String session) { try(Cursor c=getReadableDatabase().rawQuery("SELECT session FROM revoked WHERE session=?",new String[]{session})) { return c.moveToFirst(); } }
    synchronized void cancel(String id) {
        SQLiteDatabase db=getWritableDatabase();db.delete("cancelled","at_ms<?",new String[]{Long.toString(System.currentTimeMillis()-86400000L)});
        if(android.database.DatabaseUtils.longForQuery(db,"SELECT COUNT(*) FROM cancelled",null)>=10000)throw new IllegalStateException("Cancellation ledger full");
        ContentValues v=new ContentValues();v.put("id",id);v.put("at_ms",System.currentTimeMillis());db.insertWithOnConflict("cancelled",null,v,SQLiteDatabase.CONFLICT_IGNORE);
    }
    synchronized boolean cancelled(String id) { try(Cursor c=getReadableDatabase().rawQuery("SELECT id FROM cancelled WHERE id=?",new String[]{id})) { return c.moveToFirst(); } }
    synchronized String binding() { return "true".equals(meta("binding_active","false"))?meta("binding_id",null):null; }
    synchronized boolean bindingValid(String expected) { return RelayBindingPolicy.publish(expected,binding()); }
    synchronized String beginPairing() { resetPairing();String ticket=UUID.randomUUID().toString();set("pairing_ticket",ticket);return ticket; }
    synchronized boolean pairingCurrent(String ticket) { return RelayBindingPolicy.activate(ticket,meta("pairing_ticket",null),binding()!=null); }
    synchronized boolean activatePairing(String ticket,String device) { if(!pairingCurrent(ticket))return false;set("binding_id",ticket);set("paired_device",device);set("binding_active","true");return true; }
    synchronized void append(String expectedBinding,JSONObject raw) throws Exception {
        if(!bindingValid(expectedBinding))return;
        if(raw.toString().getBytes(StandardCharsets.UTF_8).length>262144)throw new IllegalArgumentException("Notification event too large");
        try(Cursor c=getReadableDatabase().rawQuery("SELECT event_id FROM events WHERE event_id=?",new String[]{raw.getString("event_id")})) { if(c.moveToFirst())return; }
        if(android.database.DatabaseUtils.longForQuery(getReadableDatabase(),"SELECT COUNT(*) FROM events",null)>=10000) { set("storage_error","outbox_full");throw new IllegalStateException("Outbox full; capture paused until ACK"); }
        ContentValues v=new ContentValues();v.put("event_id",raw.getString("event_id"));v.put("raw",raw.toString());getWritableDatabase().insertOrThrow("events",null,v);
    }
    synchronized JSONArray batch() throws Exception {
        JSONArray result=new JSONArray();int size=0;try(Cursor c=getReadableDatabase().rawQuery("SELECT seq,event_id,raw FROM events ORDER BY seq LIMIT 32",null)) { while(c.moveToNext()) { String raw=c.getString(2);int bytes=raw.getBytes(StandardCharsets.UTF_8).length;if(size+bytes>800000)break;result.put(Json.obj("event_id",c.getString(1),"local_seq",c.getLong(0),"raw",RelayJson.parse(raw)));size+=bytes; } }return result;
    }
    synchronized void ack(String expectedBinding,long seq) {
        if(!bindingValid(expectedBinding))return;
        long previous=Long.parseLong(meta("acked_seq","0"));if(seq<previous)return;long max=android.database.DatabaseUtils.longForQuery(getReadableDatabase(),"SELECT COALESCE(MAX(seq),0) FROM events",null);
        if(seq>max&&seq>previous)throw new IllegalArgumentException("ACK exceeds sent outbox");getWritableDatabase().beginTransaction();try { getWritableDatabase().delete("events","seq<=?",new String[]{Long.toString(seq)});set("acked_seq",Long.toString(seq));getWritableDatabase().setTransactionSuccessful(); }finally { getWritableDatabase().endTransaction(); }
    }
    synchronized JSONObject reserve(String expectedBinding,JSONObject command,JSONObject initial) throws Exception {
        if(!bindingValid(expectedBinding))throw new IllegalStateException("Transport binding changed");
        String id=command.getString("command_id"),hash=PageRules.hash(RelayJson.canonical(command).getBytes(StandardCharsets.UTF_8));
        try(Cursor c=getReadableDatabase().rawQuery("SELECT hash,receipt FROM commands WHERE id=?",new String[]{id})) { if(c.moveToFirst()) { if(!hash.equals(c.getString(0)))throw new IllegalArgumentException("command_id content conflict");return c.isNull(1)?Json.obj("pending",true):RelayJson.parse(c.getString(1)); } }
        initial.put("receipt_seq",1);ContentValues v=new ContentValues();v.put("id",id);v.put("hash",hash);v.put("state","accepted");v.put("receipt",initial.toString());v.put("seq",1);getWritableDatabase().insertOrThrow("commands",null,v);return null;
    }
    synchronized JSONObject receipt(String id) throws Exception { try(Cursor c=getReadableDatabase().rawQuery("SELECT receipt FROM commands WHERE id=?",new String[]{id})) { return c.moveToFirst()&&!c.isNull(0)?RelayJson.parse(c.getString(0)):null; } }
    synchronized void save(JSONObject receipt) throws Exception {
        String id=receipt.getString("command_id"),state=receipt.getString("execution_status");JSONObject prior=receipt(id);
        if(prior!=null&&terminal(prior.getString("execution_status")))return;
        long seq=prior==null?1:prior.optLong("receipt_seq",0)+1;receipt.put("receipt_seq",seq);ContentValues v=new ContentValues();v.put("state",state);v.put("receipt",receipt.toString());v.put("seq",seq);getWritableDatabase().update("commands",v,"id=?",new String[]{id});
    }
    synchronized void recover() throws Exception {
        try(Cursor c=getReadableDatabase().rawQuery("SELECT id,receipt FROM commands WHERE state NOT IN ('executed','failed','expired','cancelled','unknown')",null)) {
            while(c.moveToNext()) { JSONObject r=c.isNull(1)?null:RelayJson.parse(c.getString(1));if(r!=null) { r.put("execution_status","unknown");r.put("error",Json.obj("code","effect_unknown","message","设备进程中断；未重放原动作","retryable",false));save(r); }else { ContentValues v=new ContentValues();v.put("state","unknown");getWritableDatabase().update("commands",v,"id=?",new String[]{c.getString(0)}); } }
        }
    }
    static boolean terminal(String state) { return Arrays.asList("executed","failed","expired","cancelled","unknown").contains(state); }
    synchronized String recentSummary() throws Exception {
        StringBuilder text=new StringBuilder();try(Cursor c=getReadableDatabase().rawQuery("SELECT state,receipt FROM commands ORDER BY rowid DESC LIMIT 6",null)) {
            while(c.moveToNext()) { String state=c.getString(0);String label="executed".equals(state)?"操作已完成":"failed".equals(state)?"操作未完成":"cancelled".equals(state)?"操作已取消":"unknown".equals(state)?"操作结果待核对":"expired".equals(state)?"操作已过期":"正在处理操作";JSONObject receipt=c.isNull(1)?null:RelayJson.parse(c.getString(1));long at=receipt==null?0:receipt.optLong("device_time_ms");if(text.length()>0)text.append('\n');text.append(label);if(at>0)text.append(" · ").append(new java.text.SimpleDateFormat("MM-dd HH:mm",java.util.Locale.CHINA).format(new Date(at))); }
        }return text.length()==0?"还没有执行活动":text.toString();
    }
    synchronized void resetPairing() {
        SQLiteDatabase db=getWritableDatabase();db.beginTransaction();try {
            db.delete("events",null,null);db.delete("commands",null,null);db.delete("revoked",null,null);db.delete("cancelled",null,null);db.execSQL("DELETE FROM sqlite_sequence WHERE name='events'");set("install_id",UUID.randomUUID().toString());set("acked_seq","0");set("max_fence","0");set("storage_error","无");set("binding_active","false");set("binding_id",UUID.randomUUID().toString());set("pairing_ticket",UUID.randomUUID().toString());set("paired_device","");nextEpoch();db.setTransactionSuccessful();
        }finally { db.endTransaction(); }
    }
}
