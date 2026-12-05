package com.monica.agent;

import android.app.Notification;
import android.content.ComponentName;
import android.os.Bundle;
import android.service.notification.NotificationListenerService;
import android.service.notification.StatusBarNotification;
import android.util.Log;
import org.json.JSONArray;
import org.json.JSONObject;
import java.util.LinkedHashMap;

/** System-bound callback service. No polling, wake lock or foreground-service loop. */
public final class NotificationCaptureService extends NotificationListenerService {
    private static volatile boolean connected;
    private static volatile NotificationCaptureService instance;
    private final LinkedHashMap<String, Boolean> seen = new LinkedHashMap<>();

    static boolean isConnected() { return connected; }
    static void openNotification(String key) throws Exception {
        NotificationCaptureService service=instance;
        if(service==null||!connected)throw new IllegalStateException("Notification listener is not connected");
        for(StatusBarNotification item:service.getActiveNotifications()) {
            if(item.getKey().equals(key)&&"com.tencent.mm".equals(item.getPackageName())) {
                if(item.getNotification().contentIntent==null)throw new IllegalStateException("Notification has no content intent");
                item.getNotification().contentIntent.send();return;
            }
        }
        throw new IllegalArgumentException("WeChat notification is no longer active");
    }

    @Override public void onCreate() { super.onCreate(); instance = this; }

    static void unbindIfConnected() {
        NotificationCaptureService service = instance;
        if (service != null && connected) service.requestUnbind();
    }

    @Override public void onListenerConnected() {
        super.onListenerConnected();
        connected = true;
        seen.clear();
        if (!new MonitorSettings(this).isServiceEnabled()) { requestUnbind(); return; }
        EventLog.lifecycle(this, "listener_connected");
        // Do not replay existing notifications as newly received messages.
    }

    @Override public void onListenerDisconnected() {
        connected = false;
        EventLog.lifecycle(this, "listener_disconnected");
        try {
            if (new MonitorSettings(this).isServiceEnabled() && MonitorController.componentEnabled(this)
                    && MonitorController.hasAccess(this)) requestRebind(new ComponentName(this, NotificationCaptureService.class));
        }
        catch (Exception e) { Log.w(EventLog.TAG, "Rebind unavailable", e); }
        super.onListenerDisconnected();
    }

    @Override public void onDestroy() {
        connected = false;
        if (instance == this) instance = null;
        EventLog.notifyChanged();
        super.onDestroy();
    }

    @Override public void onNotificationPosted(StatusBarNotification sbn) {
        if (sbn == null) return;
        MonitorSettings settings = new MonitorSettings(this);
        if (!settings.accepts(sbn.getPackageName())) return;
        try {
            Notification notification = sbn.getNotification();
            JSONObject event = EventLog.event("notification_posted");
            event.put("package", sbn.getPackageName());
            event.put("notification_key", sbn.getKey());
            event.put("notification_id", sbn.getId());
            event.put("tag", sbn.getTag() == null ? JSONObject.NULL : sbn.getTag());
            String shortcut=notification.getShortcutId();if(shortcut!=null&&!shortcut.isEmpty())event.put("shortcut_id",shortcut);
            event.put("posted_at_ms", sbn.getPostTime());
            event.put("notification_when_ms", notification.when);
            event.put("user_handle", sbn.getUser().toString());
            event.put("channel_id", notification.getChannelId());
            event.put("category", notification.category == null ? JSONObject.NULL : notification.category);
            event.put("is_ongoing", sbn.isOngoing());
            event.put("is_group_summary", (notification.flags & Notification.FLAG_GROUP_SUMMARY) != 0);
            event.put("is_update_in_session", seen.containsKey(sbn.getKey()));
            event.put("content_included", settings.includesContent());
            if (settings.includesContent()) {
                try { addContent(event, notification); }
                catch (Exception e) {
                    event.put("content_parse_error", true);
                    Log.w(EventLog.TAG, "Cannot read notification extras; preserving metadata", e);
                }
            }
            seen.put(sbn.getKey(), true);
            if (seen.size() > 2048) seen.remove(seen.keySet().iterator().next());
            EventLog.append(this, event);
        } catch (Exception e) {
            Log.e(EventLog.TAG, "Cannot capture notification", e);
            EventLog.lifecycle(this, "notification_parse_error");
        }
    }

    @Override public void onNotificationRemoved(StatusBarNotification sbn) {
        removed(sbn,null);
    }

    @Override public void onNotificationRemoved(StatusBarNotification sbn, RankingMap rankingMap, int reason) {
        removed(sbn,reason);
    }

    private void removed(StatusBarNotification sbn,Integer reason) {
        if(sbn==null)return;seen.remove(sbn.getKey());
        if(!new MonitorSettings(this).accepts(sbn.getPackageName()))return;
        try {
            JSONObject event=EventLog.event("notification_removed");event.put("package",sbn.getPackageName());
            event.put("notification_key",sbn.getKey());event.put("notification_id",sbn.getId());
            if(reason!=null)event.put("removal_reason",reason);EventLog.append(this,event);
        }catch(Exception e) { EventLog.lifecycle(this,"notification_remove_parse_error"); }
    }

    private static void addContent(JSONObject event, Notification notification) throws Exception {
        Bundle extras = notification.extras;
        if (extras == null) return;
        putText(event, "title", extras.getCharSequence(Notification.EXTRA_TITLE));
        putText(event, "text", extras.getCharSequence(Notification.EXTRA_TEXT));
        putText(event, "big_text", extras.getCharSequence(Notification.EXTRA_BIG_TEXT));
        putText(event, "sub_text", extras.getCharSequence(Notification.EXTRA_SUB_TEXT));
        putText(event, "conversation_title", extras.getCharSequence(Notification.EXTRA_CONVERSATION_TITLE));
        event.put("is_group_conversation",extras.getBoolean("android.isGroupConversation",false));
        CharSequence[] lines = extras.getCharSequenceArray(Notification.EXTRA_TEXT_LINES);
        if (lines != null) {
            JSONArray array = new JSONArray();
            for (int i = 0; i < Math.min(lines.length, 20); i++) array.put(limit(lines[i]));
            event.put("text_lines", array);
        }
        // This parser became public in API 30; older devices still capture title/text/lines.
        if (android.os.Build.VERSION.SDK_INT < 30) return;
        java.util.List<Notification.MessagingStyle.Message> messages = Notification.MessagingStyle.Message
                .getMessagesFromBundleArray(extras.getParcelableArray(Notification.EXTRA_MESSAGES));
        if (messages != null && !messages.isEmpty()) {
            JSONArray array = new JSONArray();
            for (int i = Math.max(0, messages.size() - 20); i < messages.size(); i++) {
                Notification.MessagingStyle.Message message = messages.get(i);
                JSONObject item = new JSONObject();
                item.put("text", limit(message.getText()));
                item.put("timestamp_ms", message.getTimestamp());
                item.put("sender", limit(message.getSender()));
                android.app.Person sender=message.getSenderPerson();if(sender!=null&&sender.getKey()!=null&&!sender.getKey().isEmpty())item.put("sender_key",sender.getKey());
                array.put(item);
            }
            event.put("messages", array);
        }
    }

    private static void putText(JSONObject event, String key, CharSequence value) throws Exception {
        if (value != null) event.put(key, limit(value));
    }

    private static String limit(CharSequence value) {
        if (value == null) return "";
        String text = value.toString();
        return text.length() > 4096 ? text.substring(0, 4096) + "…[truncated]" : text;
    }
}
