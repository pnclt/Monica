package com.monica.agent;

import android.content.Context;
import android.os.Handler;
import android.os.Looper;
import android.util.Log;
import org.json.JSONObject;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.text.SimpleDateFormat;
import java.util.*;
import java.util.concurrent.CopyOnWriteArraySet;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** All disk operations share a serial executor, including export, rotation and clearing. */
final class EventLog {
    static final String TAG = "MonicaNotify";
    static final long MAX_FILE_BYTES = 2L * 1024 * 1024;
    static final int ARCHIVES = 3;
    private static final ExecutorService IO = Executors.newSingleThreadExecutor();
    private static final Handler MAIN = new Handler(Looper.getMainLooper());
    private static final Set<Runnable> OBSERVERS = new CopyOnWriteArraySet<>();
    private static volatile String error;

    interface Result<T> { void complete(T value, Exception failure); }

    static JSONObject event(String type) {
        JSONObject object = new JSONObject();
        try {
            long now = System.currentTimeMillis();
            object.put("schema_version", 1);
            object.put("event_id", UUID.randomUUID().toString());
            object.put("event", type);
            object.put("received_at_ms", now);
            object.put("received_at", new SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss.SSSXXX", Locale.US).format(new Date(now)));
        } catch (Exception e) { Log.e(TAG, "Cannot create event", e); }
        return object;
    }

    static void lifecycle(Context context, String type) { append(context, event(type)); }

    static void append(Context context, JSONObject object) {
        final Context app = context.getApplicationContext();
        final String line = object.toString();
        // Capture at event production, not when the asynchronous disk worker eventually runs.
        final String expectedBinding=RelayStore.get(app).binding();
        // Full notification content stays in the private file; logcat only gets metadata.
        Log.i(TAG, object.optString("event") + " package=" + object.optString("package")
                + " event_id=" + object.optString("event_id"));
        IO.execute(() -> {
            try {
                // Outbox is the durable event truth; derive the debug journal after this commit.
                RelayStore.get(app).append(expectedBinding,RelayJson.parse(line));
                RelayConnectionService.eventsAvailable(app);
                File dir = directory(app);
                byte[] bytes = (line + "\n").getBytes(StandardCharsets.UTF_8);
                File current = new File(dir, "events.jsonl");
                if (current.length() + bytes.length > MAX_FILE_BYTES) rotate(dir);
                try (FileOutputStream stream = new FileOutputStream(current, true)) {
                    stream.write(bytes);
                    stream.getFD().sync();
                }
                error = null;
            } catch (Exception e) { fail(e); }
            notifyChanged();
        });
    }

    static void observe(Runnable observer) { OBSERVERS.add(observer); }
    static void stopObserving(Runnable observer) { OBSERVERS.remove(observer); }
    static String lastError() { return error; }
    static org.json.JSONArray since(Context context,long after) throws Exception {
        java.util.concurrent.CountDownLatch latch=new java.util.concurrent.CountDownLatch(1);
        org.json.JSONArray result=new org.json.JSONArray();
        java.util.concurrent.atomic.AtomicReference<Exception> failure=new java.util.concurrent.atomic.AtomicReference<>();
        IO.execute(()->{
            try {
                for(File file:files(context))try(BufferedReader reader=new BufferedReader(new InputStreamReader(new FileInputStream(file),StandardCharsets.UTF_8))) {
                    String line;while((line=reader.readLine())!=null) {
                        JSONObject value=new JSONObject(line);
                        if("notification_posted".equals(value.optString("event"))&&value.optLong("received_at_ms")>=after) {
                            result.put(value);if(result.length()>=200)break;
                        }
                    }
                    if(result.length()>=200)break;
                }
            } catch(Exception e) { failure.set(e); } finally { latch.countDown(); }
        });
        if(!latch.await(5,java.util.concurrent.TimeUnit.SECONDS))throw new IOException("Notification read timed out");
        if(failure.get()!=null)throw failure.get();return result;
    }
    static void notifyChanged() {
        MAIN.post(() -> { for (Runnable observer : OBSERVERS) observer.run(); });
    }

    static void preview(Context context, Result<String> result) {
        Context app = context.getApplicationContext();
        IO.execute(() -> {
            try {
                ArrayDeque<String> tail = new ArrayDeque<>();
                long count = 0;
                long size = 0;
                for (File file : files(app)) {
                    size += file.length();
                    try (BufferedReader reader = new BufferedReader(new InputStreamReader(new FileInputStream(file), StandardCharsets.UTF_8))) {
                        String line;
                        while ((line = reader.readLine()) != null) {
                            count++;
                            if (tail.size() >= 30) tail.removeFirst();
                            tail.addLast(line);
                        }
                    }
                }
                StringBuilder output = new StringBuilder("保留 " + count + " 条事件 · " + size / 1024 + " KB\n\n");
                Iterator<String> iterator = tail.descendingIterator();
                while (iterator.hasNext()) {
                    JSONObject item = new JSONObject(iterator.next());
                    output.append(item.optString("received_at")).append('\n');
                    output.append(item.optString("event"));
                    if (item.has("package")) output.append(" · ").append(item.optString("package"));
                    if (item.optBoolean("is_update_in_session")) output.append(" [通知更新]");
                    if (item.optBoolean("is_group_summary")) output.append(" [分组摘要]");
                    if (item.has("title")) output.append('\n').append(item.optString("title"));
                    if (item.has("text")) output.append('\n').append(item.optString("text"));
                    output.append("\n\n");
                }
                String value = output.toString();
                MAIN.post(() -> result.complete(value, null));
            } catch (Exception e) { MAIN.post(() -> result.complete(null, e)); }
        });
    }

    static void export(Context context, android.net.Uri uri, Result<Integer> result) {
        Context app = context.getApplicationContext();
        IO.execute(() -> {
            try {
                int count = 0;
                try (OutputStream output = app.getContentResolver().openOutputStream(uri, "wt")) {
                    if (output == null) throw new IOException("无法打开导出文件");
                    byte[] buffer = new byte[16384];
                    for (File file : files(app)) {
                        try (InputStream input = new FileInputStream(file)) {
                            int n;
                            while ((n = input.read(buffer)) != -1) { output.write(buffer, 0, n); }
                        }
                        count++;
                    }
                    output.flush();
                }
                final int value = count;
                MAIN.post(() -> result.complete(value, null));
            } catch (Exception e) { MAIN.post(() -> result.complete(null, e)); }
        });
    }

    static void clear(Context context, Result<Boolean> result) {
        Context app = context.getApplicationContext();
        IO.execute(() -> {
            try {
                for (File file : files(app)) if (!file.delete()) throw new IOException("无法删除 " + file.getName());
                error = null;
                MAIN.post(() -> result.complete(true, null));
                notifyChanged();
            } catch (Exception e) { fail(e); MAIN.post(() -> result.complete(false, e)); }
        });
    }

    private static File directory(Context context) throws IOException {
        File dir = new File(context.getFilesDir(), "notification-logs");
        if (!dir.isDirectory() && !dir.mkdirs()) throw new IOException("无法创建日志目录");
        return dir;
    }

    private static List<File> files(Context context) throws IOException {
        File dir = directory(context);
        List<File> result = new ArrayList<>();
        for (int i = ARCHIVES; i >= 0; i--) {
            File file = new File(dir, i == 0 ? "events.jsonl" : "events." + i + ".jsonl");
            if (file.isFile()) result.add(file);
        }
        return result;
    }

    private static void rotate(File dir) throws IOException {
        File oldest = new File(dir, "events." + ARCHIVES + ".jsonl");
        if (oldest.exists() && !oldest.delete()) throw new IOException("无法删除最早日志");
        for (int i = ARCHIVES - 1; i >= 0; i--) {
            File from = new File(dir, i == 0 ? "events.jsonl" : "events." + i + ".jsonl");
            File to = new File(dir, "events." + (i + 1) + ".jsonl");
            if (from.exists() && !from.renameTo(to)) throw new IOException("无法轮转日志");
        }
    }

    private static void fail(Exception e) { error = e.toString(); Log.e(TAG, "Log storage failed", e); }
}
