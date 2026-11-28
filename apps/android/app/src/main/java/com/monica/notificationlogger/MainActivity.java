package com.monica.notificationlogger;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.ComponentName;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.service.notification.NotificationListenerService;
import android.text.Editable;
import android.text.TextWatcher;
import android.view.View;
import android.view.ViewGroup;
import android.widget.*;
import java.text.Collator;
import java.text.SimpleDateFormat;
import java.util.*;

public final class MainActivity extends Activity {
    private static final int EXPORT = 101;
    private static final int INK = Color.rgb(24, 34, 55);
    private static final int MUTED = Color.rgb(100, 113, 137);
    private static final int BLUE = Color.rgb(49, 91, 232);
    private MonitorSettings settings;
    private TextView status, selected, preview;
    private Button accessButton, startButton, stopButton;
    private Switch recordingSwitch, contentSwitch;
    private boolean updatingControls;
    private final Handler handler = new Handler(Looper.getMainLooper());
    private final Runnable logChanged = this::scheduleRefresh;
    private final Runnable refreshLogs = this::loadLogs;
    private int previewGeneration;

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        settings = new MonitorSettings(this);
        buildInterface();
    }

    @Override protected void onResume() {
        super.onResume();
        EventLog.observe(logChanged);
        updateStatus();
        updateSelected();
        loadLogs();
        if (settings.isServiceEnabled() && MonitorController.componentEnabled(this)
                && hasAccess() && !NotificationCaptureService.isConnected()) {
            try { NotificationListenerService.requestRebind(new ComponentName(this, NotificationCaptureService.class)); }
            catch (Exception ignored) { /* The status card continues to show disconnected. */ }
        }
    }

    @Override protected void onPause() {
        EventLog.stopObserving(logChanged);
        handler.removeCallbacks(refreshLogs);
        previewGeneration++;
        super.onPause();
    }

    private void buildInterface() {
        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        LinearLayout page = column();
        page.setPadding(dp(22), dp(20), dp(22), dp(28));
        scroll.addView(page);
        setContentView(scroll);

        TextView eyebrow = text("MONICA  /  DEVICE TOOLS", 11, BLUE);
        eyebrow.setLetterSpacing(0.12f);
        page.addView(eyebrow);
        TextView title = text("通知日志", 30, INK);
        title.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        marginTop(page, title, 10);
        marginTop(page, text("让系统通知成为事件入口。", 15, MUTED), 6);

        LinearLayout stateCard = card(page, 22);
        stateCard.addView(section("01  监听状态"));
        status = text("正在检查…", 15, INK);
        marginTop(stateCard, status, 12);
        accessButton = button("授权通知使用权", true, this::openAccess);
        marginTop(stateCard, accessButton, 14);
        LinearLayout serviceActions = new LinearLayout(this);
        startButton = button("开启监听服务", true, () -> runControl(() -> {
            MonitorController.setServiceEnabled(this, true);
            if (!hasAccess()) openAccess();
        }));
        stopButton = button("停止监听服务", false, () -> runControl(() -> MonitorController.setServiceEnabled(this, false)));
        serviceActions.addView(startButton, new LinearLayout.LayoutParams(0, dp(50), 1));
        LinearLayout.LayoutParams stopParams = new LinearLayout.LayoutParams(0, dp(50), 1);
        stopParams.setMarginStart(dp(10));
        serviceActions.addView(stopButton, stopParams);
        marginTop(stateCard, serviceActions, 12);
        marginTop(stateCard, button("停止监听并退出", false, () -> runControl(() -> {
            MonitorController.setServiceEnabled(this, false);
            finishAndRemoveTask();
        })), 10);
        marginTop(stateCard, text("返回桌面会继续监听；停止服务会断开系统监听，重新打开界面也不会自动开启。", 12, MUTED), 10);

        LinearLayout appsCard = card(page, 14);
        appsCard.addView(section("02  监控哪些 App"));
        selected = text("尚未选择 App", 14, INK);
        marginTop(appsCard, selected, 12);
        marginTop(appsCard, button("选择 App", false, this::chooseApps), 12);
        marginTop(appsCard, text("只记录选中 App 的通知。未选择时不记录任何消息。", 12, MUTED), 8);

        LinearLayout optionsCard = card(page, 14);
        optionsCard.addView(section("03  记录设置"));
        Switch enabled = new Switch(this);
        recordingSwitch = enabled;
        enabled.setText("记录通知事件");
        enabled.setTextSize(15);
        enabled.setTextColor(INK);
        enabled.setPadding(0, dp(12), 0, dp(12));
        enabled.setChecked(settings.isEnabled());
        enabled.setOnCheckedChangeListener((view, value) -> {
            if (!updatingControls) runControl(() -> MonitorController.setRecording(this, value));
        });
        marginTop(optionsCard, enabled, 8);
        Switch content = new Switch(this);
        contentSwitch = content;
        content.setText("同时记录标题和正文");
        content.setTextSize(15);
        content.setTextColor(INK);
        content.setPadding(0, dp(8), 0, dp(12));
        content.setChecked(settings.includesContent());
        content.setOnCheckedChangeListener((view, value) -> {
            if (!updatingControls) runControl(() -> MonitorController.setContent(this, value));
        });
        optionsCard.addView(content);
        optionsCard.addView(text("关闭记录开关只暂停写入通知，停止监听请用上方服务按钮。正文默认关闭；开启后可能包含聊天内容，日志仅存本机。", 12, MUTED));

        LinearLayout logsCard = card(page, 14);
        logsCard.addView(section("04  本地事件日志"));
        LinearLayout actions = new LinearLayout(this);
        actions.setOrientation(LinearLayout.HORIZONTAL);
        Button export = button("导出日志", true, this::exportLogs);
        Button refresh = button("刷新", false, this::loadLogs);
        actions.addView(export, new LinearLayout.LayoutParams(0, dp(48), 2));
        LinearLayout.LayoutParams refreshParams = new LinearLayout.LayoutParams(0, dp(48), 1);
        refreshParams.setMarginStart(dp(10));
        actions.addView(refresh, refreshParams);
        marginTop(logsCard, actions, 14);
        preview = text("正在读取日志…", 12, MUTED);
        preview.setTypeface(Typeface.MONOSPACE);
        preview.setTextIsSelectable(true);
        marginTop(logsCard, preview, 16);
        marginTop(logsCard, button("清空本地日志", false, () -> new AlertDialog.Builder(this)
                .setTitle("清空日志？")
                .setMessage("删除本机保留的所有日志文件。已导出的文件不会删除。")
                .setNegativeButton("取消", null)
                .setPositiveButton("清空", (dialog, which) -> EventLog.clear(this, (value, failure) -> {
                    if (failure != null) toast("清空失败：" + failure.getMessage());
                    else { toast("已清空日志"); loadLogs(); }
                })).show()), 6);
        marginTop(logsCard, text("展示最近 30 条，最新在前。文件按时间顺序导出为 JSONL；最多保留约 8 MB，超出后覆盖最早日志。", 12, MUTED), 8);
        marginTop(page, text("v0.2.0 · Android 8.0+\n支持 ADB CLI 控制。记录通知发布与更新，不代表消息条数。", 12, MUTED), 18);
    }

    private boolean hasAccess() {
        return MonitorController.hasAccess(this);
    }

    private void updateStatus() {
        if (EventLog.lastError() != null) {
            status.setText("日志写入失败\n" + EventLog.lastError());
            status.setTextColor(Color.rgb(185, 65, 50));
        } else if (!settings.isServiceEnabled() || !MonitorController.componentEnabled(this)) {
            status.setText(NotificationCaptureService.isConnected() ? "● 正在停止监听…" : "● 监听服务已停止\n点击“开启监听服务”后才会重新监听。");
            status.setTextColor(MUTED);
        } else if (!hasAccess()) {
            status.setText("● 等待授权\n请先开启 Monica 的通知使用权。");
            status.setTextColor(MUTED);
        } else if (!settings.isEnabled()) {
            status.setText("● 已暂停\n通知事件暂不写入日志。");
            status.setTextColor(MUTED);
        } else if (settings.packages().isEmpty()) {
            status.setText("● 等待选择 App\n授权已开启，请选择需要记录的 App。");
            status.setTextColor(MUTED);
        } else if (!NotificationCaptureService.isConnected()) {
            status.setText("● 等待系统连接\n若一直未连接，可在设置里关闭再开启通知使用权。");
            status.setTextColor(MUTED);
        } else {
            status.setText("● 正在监听\n将记录所选 App 新发布或更新的通知。");
            status.setTextColor(Color.rgb(22, 125, 85));
        }
        accessButton.setText(hasAccess() ? "管理通知使用权" : "授权通知使用权");
        startButton.setEnabled(!settings.isServiceEnabled() || !NotificationCaptureService.isConnected());
        stopButton.setEnabled(settings.isServiceEnabled() || NotificationCaptureService.isConnected());
        startButton.setAlpha(startButton.isEnabled() ? 1f : 0.45f);
        stopButton.setAlpha(stopButton.isEnabled() ? 1f : 0.45f);
        updatingControls = true;
        recordingSwitch.setChecked(settings.isEnabled());
        contentSwitch.setChecked(settings.includesContent());
        updatingControls = false;
    }

    private void updateSelected() {
        Set<String> packages = settings.packages();
        if (packages.isEmpty()) { selected.setText("尚未选择 App"); return; }
        List<String> names = new ArrayList<>();
        PackageManager pm = getPackageManager();
        for (String pkg : packages) {
            try { names.add(pm.getApplicationLabel(pm.getApplicationInfo(pkg, 0)) + "\n" + pkg); }
            catch (PackageManager.NameNotFoundException e) { names.add(pkg + "（未安装或不可见）"); }
        }
        Collections.sort(names, Collator.getInstance(Locale.CHINA));
        selected.setText("已选择 " + names.size() + " 个 App\n\n" + android.text.TextUtils.join("\n\n", names));
    }

    private void openAccess() {
        try {
            Intent intent = new Intent(Settings.ACTION_NOTIFICATION_LISTENER_DETAIL_SETTINGS);
            intent.putExtra(Settings.EXTRA_NOTIFICATION_LISTENER_COMPONENT_NAME,
                    new ComponentName(this, NotificationCaptureService.class).flattenToString());
            startActivity(intent);
        } catch (Exception e) {
            try { startActivity(new Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS)); }
            catch (Exception ignored) { toast("请在系统设置中搜索“通知使用权”并开启 Monica。"); }
        }
    }

    private void chooseApps() {
        toast("正在读取 App 列表…");
        new Thread(() -> {
            PackageManager pm = getPackageManager();
            Intent launcher = new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER);
            Map<String, AppItem> byPackage = new HashMap<>();
            for (ResolveInfo item : pm.queryIntentActivities(launcher, 0)) {
                String pkg = item.activityInfo.packageName;
                if (!getPackageName().equals(pkg)) byPackage.put(pkg, new AppItem(pkg, item.loadLabel(pm).toString()));
            }
            for (String pkg : settings.packages()) if (!byPackage.containsKey(pkg)) byPackage.put(pkg, new AppItem(pkg, pkg));
            List<AppItem> apps = new ArrayList<>(byPackage.values());
            Collator collator = Collator.getInstance(Locale.CHINA);
            Collections.sort(apps, (a, b) -> collator.compare(a.label, b.label));
            runOnUiThread(() -> { if (!isFinishing() && !isDestroyed()) showAppPicker(apps); });
        }, "app-picker").start();
    }

    private void showAppPicker(List<AppItem> apps) {
        Set<String> chosen = settings.packages();
        List<AppItem> visible = new ArrayList<>(apps);
        LinearLayout content = column();
        content.setPadding(dp(16), dp(8), dp(16), 0);
        EditText search = new EditText(this);
        search.setHint("搜索 App 名称或包名");
        search.setSingleLine(true);
        search.setTextSize(14);
        content.addView(search);
        ListView list = new ListView(this);
        list.setChoiceMode(ListView.CHOICE_MODE_MULTIPLE);
        ArrayAdapter<AppItem> adapter = new ArrayAdapter<>(this, android.R.layout.simple_list_item_multiple_choice, visible);
        list.setAdapter(adapter);
        content.addView(list, new LinearLayout.LayoutParams(-1, dp(350)));
        Runnable updateChecks = () -> {
            list.clearChoices();
            for (int i = 0; i < visible.size(); i++) list.setItemChecked(i, chosen.contains(visible.get(i).pkg));
        };
        updateChecks.run();
        list.setOnItemClickListener((parent, view, position, id) -> {
            String pkg = visible.get(position).pkg;
            if (list.isItemChecked(position)) chosen.add(pkg); else chosen.remove(pkg);
        });
        search.addTextChangedListener(new TextWatcher() {
            @Override public void beforeTextChanged(CharSequence s, int start, int count, int after) {}
            @Override public void onTextChanged(CharSequence s, int start, int before, int count) {
                String term = s.toString().toLowerCase(Locale.ROOT);
                visible.clear();
                for (AppItem app : apps) if (app.toString().toLowerCase(Locale.ROOT).contains(term)) visible.add(app);
                adapter.notifyDataSetChanged();
                updateChecks.run();
            }
            @Override public void afterTextChanged(Editable s) {}
        });
        new AlertDialog.Builder(this).setTitle("选择需要记录的 App").setView(content)
                .setNegativeButton("取消", null)
                .setNeutralButton("手动输入包名", (dialog, which) -> manualPackages(chosen))
                .setPositiveButton("保存", (dialog, which) -> savePackages(chosen)).show();
    }

    private void manualPackages(Set<String> chosen) {
        EditText input = new EditText(this);
        input.setHint("每行一个，例如 com.tencent.mm");
        input.setText(android.text.TextUtils.join("\n", new TreeSet<>(chosen)));
        input.setMinLines(4);
        input.setGravity(android.view.Gravity.TOP);
        LinearLayout wrapper = column();
        wrapper.setPadding(dp(22), dp(8), dp(22), 0);
        wrapper.addView(input);
        AlertDialog dialog = new AlertDialog.Builder(this).setTitle("手动设置监控包名")
                .setView(wrapper).setNegativeButton("取消", null).setPositiveButton("保存", null).create();
        dialog.setOnShowListener(ignored -> dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(view -> {
            Set<String> packages = new HashSet<>();
            String raw = input.getText().toString().trim();
            if (!raw.isEmpty()) for (String pkg : raw.split("[\\s,;，；]+")) {
                if (!pkg.matches("[A-Za-z_][A-Za-z0-9_]*(\\.[A-Za-z_][A-Za-z0-9_]*)+")) {
                    input.setError("包名格式不正确：" + pkg); return;
                }
                packages.add(pkg);
            }
            savePackages(packages);
            dialog.dismiss();
        }));
        dialog.show();
    }

    private void savePackages(Set<String> packages) {
        runControl(() -> MonitorController.changePackages(this, "packages_set", android.text.TextUtils.join(",", packages)));
    }

    private void scheduleRefresh() {
        updateStatus();
        updateSelected();
        handler.removeCallbacks(refreshLogs);
        handler.postDelayed(refreshLogs, 350); // Coalesce UI updates only; never polls notifications.
    }

    private void loadLogs() {
        final int generation = ++previewGeneration;
        EventLog.preview(this, (value, failure) -> {
            if (isDestroyed() || generation != previewGeneration) return;
            preview.setText(failure == null ? value : "读取失败：" + failure.getMessage());
            updateStatus();
        });
    }

    private void exportLogs() {
        Intent intent = new Intent(Intent.ACTION_CREATE_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE);
        intent.setType("application/octet-stream");
        intent.putExtra(Intent.EXTRA_TITLE, "monica-notifications-"
                + new SimpleDateFormat("yyyyMMdd-HHmmss", Locale.US).format(new Date()) + ".jsonl");
        try { startActivityForResult(intent, EXPORT); }
        catch (Exception e) { toast("没有可用的文件保存工具：" + e.getMessage()); }
    }

    @Override protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode == EXPORT && resultCode == RESULT_OK && data != null) {
            Uri uri = data.getData();
            if (uri != null) EventLog.export(this, uri, (count, failure) ->
                    toast(failure == null ? "日志已导出" : "导出失败：" + failure.getMessage()));
        }
    }

    private LinearLayout column() { LinearLayout view = new LinearLayout(this); view.setOrientation(LinearLayout.VERTICAL); return view; }
    private TextView text(String value, int sp, int color) {
        TextView view = new TextView(this);
        view.setText(value); view.setTextSize(sp); view.setTextColor(color);
        view.setLineSpacing(dp(3), 1.0f);
        return view;
    }
    private TextView section(String label) { TextView view = text(label, 13, INK); view.setTypeface(Typeface.DEFAULT, Typeface.BOLD); return view; }
    private LinearLayout card(LinearLayout parent, int top) {
        LinearLayout card = column();
        card.setPadding(dp(18), dp(18), dp(18), dp(18));
        card.setBackground(background(Color.WHITE, 18));
        marginTop(parent, card, top);
        return card;
    }
    private Button button(String label, boolean primary, Runnable action) {
        Button button = new Button(this);
        button.setText(label); button.setAllCaps(false); button.setTextSize(14);
        button.setTextColor(primary ? Color.WHITE : BLUE);
        button.setBackground(background(primary ? BLUE : Color.rgb(237, 242, 255), 12));
        button.setMinHeight(dp(46)); button.setMinimumHeight(dp(46));
        button.setPadding(dp(12), dp(8), dp(12), dp(8));
        button.setOnClickListener(view -> action.run());
        return button;
    }
    private GradientDrawable background(int color, int radius) {
        GradientDrawable drawable = new GradientDrawable();
        drawable.setColor(color); drawable.setCornerRadius(dp(radius)); return drawable;
    }
    private void marginTop(LinearLayout parent, View child, int margin) {
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        params.topMargin = dp(margin); parent.addView(child, params);
    }
    private int dp(int value) { return Math.round(value * getResources().getDisplayMetrics().density); }
    private void toast(String message) { Toast.makeText(this, message, Toast.LENGTH_LONG).show(); }

    private interface ControlAction { void run() throws Exception; }
    private void runControl(ControlAction action) {
        try { action.run(); }
        catch (Exception e) { toast("操作失败：" + e.getMessage()); }
        updateStatus();
        updateSelected();
    }

    private static final class AppItem {
        final String pkg, label;
        AppItem(String pkg, String label) { this.pkg = pkg; this.label = label; }
        @Override public String toString() { return label + "\n" + pkg; }
    }
}
