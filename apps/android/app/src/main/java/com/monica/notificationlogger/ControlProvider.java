package com.monica.notificationlogger;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.database.Cursor;
import android.net.Uri;
import android.os.Binder;
import android.os.Bundle;
import android.os.Process;
import org.json.JSONArray;
import org.json.JSONObject;

/** ADB shell entry point. No SQL database or unauthenticated network control port. */
public final class ControlProvider extends ContentProvider {
    @Override public boolean onCreate() { return true; }

    private void enforceCaller() {
        int uid = Binder.getCallingUid();
        if (uid != Process.myUid() && uid != 2000 && uid != 0)
            throw new SecurityException("Monica control is restricted to ADB shell, root and the App itself");
    }

    @Override public Bundle call(String method, String argument, Bundle extras) {
        enforceCaller();
        long identity = Binder.clearCallingIdentity();
        JSONObject result = new JSONObject();
        try {
            result.put("api_version", 1);
            result.put("command", method);
            switch (method) {
                case "status": break;
                case "apps": result.put("apps", MonitorController.apps(getContext(), argument)); break;
                case "packages_set": case "packages_add": case "packages_remove":
                    MonitorController.changePackages(getContext(), method, argument); break;
                case "service_start": MonitorController.setServiceEnabled(getContext(), true); break;
                case "service_stop": MonitorController.setServiceEnabled(getContext(), false); break;
                case "recording_pause": MonitorController.setRecording(getContext(), false); break;
                case "recording_resume": MonitorController.setRecording(getContext(), true); break;
                case "content_on": MonitorController.setContent(getContext(), true); break;
                case "content_off": MonitorController.setContent(getContext(), false); break;
                case "events_since":
                    long after=Long.parseLong(argument);
                    if(after<0)throw new IllegalArgumentException("Invalid event cursor");
                    result.put("events",EventLog.since(getContext(),after));break;
                case "notification_open": NotificationCaptureService.openNotification(argument);break;
                case "input": result.put("input",AssistantInputService.call(argument));break;
                case "calendar":
                    JSONObject range=new JSONObject(argument);long begin=range.getLong("begin_ms"),end=range.getLong("end_ms");
                    if(begin<0||end<=begin||end-begin>31L*86400000)throw new IllegalArgumentException("Calendar range must be 1 ms to 31 days");
                    android.net.Uri.Builder builder=android.provider.CalendarContract.Instances.CONTENT_URI.buildUpon();
                    android.content.ContentUris.appendId(builder,begin);android.content.ContentUris.appendId(builder,end);
                    JSONArray rows=new JSONArray();
                    try(Cursor cursor=getContext().getContentResolver().query(builder.build(),new String[]{"title","begin","end","allDay","eventLocation"},
                            "visible=1",null,"begin ASC")) {
                        if(cursor!=null)while(cursor.moveToNext()&&rows.length()<200)rows.put(new JSONObject()
                            .put("title",cursor.getString(0)).put("begin_ms",cursor.getLong(1)).put("end_ms",cursor.getLong(2))
                            .put("all_day",cursor.getInt(3)!=0).put("location",cursor.getString(4)));
                    }
                    result.put("calendar",rows);break;
                case "help":
                    result.put("methods", new JSONArray(new String[]{"status", "apps", "packages_set", "packages_add",
                            "packages_remove", "service_start", "service_stop", "recording_pause", "recording_resume",
                            "content_on", "content_off", "events_since", "notification_open", "input", "calendar", "help"}));
                    result.put("permission_note", "Notification access must be granted by the user or adb shell cmd notification allow_listener.");
                    break;
                default: throw new IllegalArgumentException("Unknown command: " + method);
            }
            result.put("ok", true);
            result.put("status", MonitorController.status(getContext()));
            EventLog.notifyChanged();
        } catch (Exception error) {
            try { result.put("ok", false); result.put("error", error.getMessage() == null ? error.toString() : error.getMessage()); }
            catch (Exception ignored) {}
        } finally { Binder.restoreCallingIdentity(identity); }
        Bundle bundle = new Bundle();
        bundle.putString("result", result.toString());
        return bundle;
    }

    private UnsupportedOperationException unsupported() { enforceCaller(); return new UnsupportedOperationException("Use content call; SQL/CRUD is not exposed"); }
    @Override public String getType(Uri uri) { enforceCaller(); return "application/json"; }
    @Override public Cursor query(Uri uri, String[] projection, String selection, String[] args, String sort) { throw unsupported(); }
    @Override public Uri insert(Uri uri, ContentValues values) { throw unsupported(); }
    @Override public int update(Uri uri, ContentValues values, String selection, String[] args) { throw unsupported(); }
    @Override public int delete(Uri uri, String selection, String[] args) { throw unsupported(); }
}
