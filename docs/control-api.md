# 手机端控制接口 · v1

适用于 Monica Android App v0.2.0+。模型可通过已授权的 ADB 连接配置 App，无需逐个点击界面，也不需要直接修改 SharedPreferences 或执行 SQL。

## 前提和权限边界

- 手机上安装 Monica，电脑上有 ADB 和 Python 3.7+；CLI 仅使用 Python 标准库。
- 手机必须先允许这台电脑进行 ADB 调试。ADB 配对 / USB 调试的首次设备授权仍由用户完成。
- 当前需要配置的是 **通知使用权**，属于特殊访问权限。CLI 使用系统的 `cmd notification allow_listener` / `disallow_listener`，不是 `pm grant`。
- 普通 App 自己执行一个 CLI 或 SQL 不会获得 ADB shell 权限，也不能自行授予这项访问权。部分厂商 / 管理策略可能限制 ADB 授权，此时 CLI 会返回失败，仍可使用系统设置。
- 本接口仅面向本机 ADB shell、root 和 App 自身。Provider 同时受系统 `DUMP` 权限及调用 UID 检查保护；普通第三方 App 无权配置它。没有新增 HTTP 端口。

## 模型常用流程

在仓库根目录执行；多台手机时指定 `--device`。全局选项放在子命令前。

```powershell
# 查看当前配置和实际连接状态
python tools/monica.py --device YOUR_DEVICE_ID status

# 根据用户给出的名称找到实际包名
python tools/monica.py --device YOUR_DEVICE_ID apps list --search 微信
python tools/monica.py --device YOUR_DEVICE_ID apps list --search 飞书

# 用户要“监听微信”：授权、设置名单、恢复记录、开启监听
# setup 会替换名单；保留其他监听对象时使用 apps add。
python tools/monica.py --device YOUR_DEVICE_ID setup --packages com.tencent.mm --content off

# 用户要“再监听飞书”，保留已经选择的 App
python tools/monica.py --device YOUR_DEVICE_ID apps add com.ss.android.lark

# 用户要“别监听微信了”，保留其他 App
python tools/monica.py --device YOUR_DEVICE_ID apps remove com.tencent.mm

# 用户要“停止监听” / “重新开启”
python tools/monica.py --device YOUR_DEVICE_ID service stop
python tools/monica.py --device YOUR_DEVICE_ID service start
```

模型应先按名称查候选，使用明确的包名修改；重名或多个候选时结合用户上下文选择。这里监控的是这些包名发布的通知，不是轮询这些 App 的进程。

## 命令

| CLI | 效果 |
| --- | --- |
| `status` | 读取权限、服务、实际连接、记录开关及名单 |
| `apps list --search 名称或包名` | 搜索可启动 App 及已选择的包名，返回 `label` / `package` / `selected` |
| `apps set 包名1 包名2` | 替换整个监控名单 |
| `apps add 包名1 包名2` | 增加监听对象，不改其他对象 |
| `apps remove 包名1 包名2` | 移除指定对象 |
| `apps clear` | 清空名单，不再记录任何 App 的通知 |
| `permission grant` | 用 ADB 开启通知使用权，并核验状态 |
| `permission revoke` | 用 ADB 关闭通知使用权，并核验状态 |
| `service start` | 持久化开启状态、启用组件并请求系统绑定；缺少权限会报错 |
| `service stop` | 持久化停止状态、请求解绑并禁用监听组件；等待连接断开 |
| `recording pause` / `recording resume` | 暂停 / 恢复通知日志；不会替代服务启停 |
| `content on` / `content off` | 控制后续事件是否包含标题和正文，不删除已有内容 |
| `setup --packages ... [--content on或off]` | 授权、替换名单、可选配置正文、恢复记录并开启服务 |
| `api-help` | 返回 App 原始控制方法列表 |

`setup` 的正文开关省略时保留原设置。`service start` 保留记录开关，若此前暂停了记录，开启服务后仍为暂停状态。

`--adb` 可指定 ADB 路径；`--user` 可指定 Android 用户 ID，默认查询当前用户；`--wait` 可指定状态确认超时（默认 8 秒，最多 60 秒）。状态确认仅发生在命令执行期间，不用于轮询消息。

所有成功输出均为 JSON，退出码为 `0`；命令失败输出 `ok: false` 和原因，退出码为 `1`。参数用法错误由 argparse 报告，退出码为 `2`。

典型状态：

```json
{
  "api_version": 1,
  "command": "status",
  "ok": true,
  "status": {
    "state": "listening",
    "permission_granted": true,
    "service_enabled": true,
    "component_enabled": true,
    "listener_connected": true,
    "recording_enabled": true,
    "content_enabled": false,
    "selected_packages": ["com.tencent.mm"],
    "storage_error": null
  }
}
```

`state` 可为 `stopped`、`stopping`、`permission_required`、`waiting_connection`、`paused`、`no_apps_selected` 或 `listening`。`storage_error` 独立表示最近一次日志写入错误。

`service_enabled` 是用户希望的开关，`listener_connected` 是系统当前实际连接；调用端应检查实际状态，不能只看开关。原始 API 的启停响应可能是过渡状态，CLI 会等待确认；超时不会冒充已成功。

## 原始 ADB 接口

不经过 Python 也可以调用。下列命令默认针对当前用户；多用户场景使用 CLI，或为命令显式指定相同用户 ID。

```sh
adb shell cmd notification allow_listener com.monica.notificationlogger/.NotificationCaptureService
adb shell content call --uri content://com.monica.notificationlogger.control --method status
adb shell content call --uri content://com.monica.notificationlogger.control --method apps --arg 微信
adb shell content call --uri content://com.monica.notificationlogger.control --method packages_set --arg com.tencent.mm,com.ss.android.lark
adb shell content call --uri content://com.monica.notificationlogger.control --method service_start
adb shell content call --uri content://com.monica.notificationlogger.control --method service_stop
adb shell cmd notification disallow_listener com.monica.notificationlogger/.NotificationCaptureService
```

Provider 的 `call()` 返回 Bundle 中的 `result` 字符串，内容为 JSON。配置方法为 `packages_set` / `packages_add` / `packages_remove`、`service_start` / `service_stop`、`recording_pause` / `recording_resume`、`content_on` / `content_off`，读取方法为 `status` / `apps` / `help`。

包名参数接受逗号、空白或分号分隔，最多 256 个；非法包名导致整次修改被拒绝。`packages_set` 可省略参数以清空名单，增删操作必须提供包名。接口不执行 shell 文本或 SQL，命令中的数据仍应按调用端 shell 正确转义；提供的 CLI 已处理远端 shell 参数转义。

## 界面与启停语义

后续助手调试扩展仍使用同一个受保护的 Provider，`api_version` 保持1以兼容原命令：

| 原始方法 | 参数与结果 |
|---|---|
| `events_since` | 参数为接收毫秒时间戳，返回不早于游标的至多200条通知记录；读取与写入使用同一串行 I/O 队列 |
| `notification_open` | 参数为仍有效的微信通知 key，通过其 contentIntent 打开原会话；通知消失时返回错误 |
| `input` | 无参数读取当前微信编辑器；JSON 参数 `text`、`replace` 用于调试输入法提交文字。仅支持微信焦点，拒绝密码字段，限制8000字符 |
| `calendar` | JSON 参数 `begin_ms`、`end_ms`，读取至多31天、200个可见手机日历实例；需另外授予 READ_CALENDAR |

调试输入法组件为 `com.monica.notificationlogger/.AssistantInputService`，通过系统 BIND_INPUT_METHOD 绑定；电脑执行器临时切入、读回确认并恢复先前输入法。仅有输入接口不会自动点击发送，聊天标题、已有草稿、点击和后置校验由电脑执行器负责。新增日历权限不包含写日历。完整联调命令和数据流见 [微信助手运行说明](wechat-assistant-runtime.md)。

App 使用同一个 `MonitorController` 实现界面和 API，CLI 修改后界面会刷新配置。

- **开启监听服务**：启用监听组件。界面缺权限时引导用户去系统设置；CLI 可先用 ADB 授权。
- **停止监听服务**：请求系统解绑，并禁用本 App 的监听组件。保留名单、日志和通知使用权，方便下次显式开启。
- **停止监听并退出**：停止监听，然后关闭 App 的界面任务。Android 可能缓存 App 进程，或因控制接口查询而启动进程；这不表示监听服务仍在工作。
- **记录通知事件**：仅控制通知日志写入。连接和配置变更日志仍可能写入。

停止状态会持久保存，重新打开界面不会自动开启；启停无须反复开关系统授权。新装及从 v0.1.0 升级时，默认服务开关保持开启，但未授权或名单为空时不会记录消息。强行停止整个 App 后，部分系统可能需要先手动打开 App 才允许控制接口工作。

## 验证

```powershell
# 无手机的 CLI 检查
python -m unittest discover -s tools/tests -v

# App 的 Instrumentation（先按 Android 说明编译并安装 App 和测试 APK）
adb shell am instrument -w com.monica.notificationlogger.tests/com.monica.notificationlogger.LoggerInstrumentation

# 明确指定测试手机，验证真实 ADB 授权、启停及跨 App 访问拒绝
python tools/tests/run_device_smoke.py --device YOUR_DEVICE_ID
```

实机测试使用合成通知及 `com.android.shell`，结束时恢复原配置。ADB 验证入口还需要安装测试 APK，以便用另一个 App UID 验证访问拒绝；不要在测试期间同时编辑监听配置。
