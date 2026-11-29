# Monica 通知日志 · v0.2.0

一个可安装的 Android App，内部使用系统绑定的 `NotificationListenerService` 接收通知回调。第一版用于验证“指定 App 出现通知 → 本地写一条日志”，便于后续接入 Agent。

本组件位于整体仓库的 `apps/android/`。后端服务预留在仓库根目录 `services/`，参见 [项目说明](../../README.md) 和 [架构方向](../../docs/architecture.md)。下面的构建和测试命令均在 `apps/android/` 目录执行。

v0.2.0 增加了真正的监听服务启停、停止并退出，以及模型可调用的 ADB CLI。后续调试实现另增加受相同权限保护的通知增量读取、微信通知定位、Unicode 输入法和只读手机日历查询，为 [电脑端微信助手](../../docs/wechat-assistant-runtime.md)提供执行能力；手机 App 自身不调用模型。授权、查找 App、增删名单和状态 JSON 的完整用法见 [控制接口](../../docs/control-api.md)。

## 手机上怎么试

1. 安装 `build/outputs/monica-notification-logger-debug.apk`。Android 8.0 及以上可安装；目前实测为 Pixel 6 / Android 13。
2. 打开 **Monica 通知日志**，点 **授权通知使用权**，在系统页面开启 Monica 的权限。
3. 返回 App，点 **选择 App**，勾选需要监控的应用并保存。默认不选择任何 App，因此不会记录消息事件。
4. 点击 **开启监听服务**，保持 **记录通知事件** 开启。如果需要查看通知文字，再开启 **同时记录标题和正文**，默认关闭。
5. 返回桌面，让目标 App 真正产生一条新通知。再打开 Monica，查看 **本地事件日志**。
6. 点 **导出日志**，在系统文件保存页选择位置。导出文件为 UTF-8 的 `.jsonl`，每行一条 JSON。

日志中的 `notification_posted` 是通知发布或更新事件，不是聊天消息条数。同一条通知多次更新会有多条日志；`is_update_in_session` 帮助区分当前监听会话内已见过的通知。服务重连后该判断会重新开始，不能作为消息级去重依据。

**停止监听服务** 会解绑并禁用监听组件，保留授权、名单和日志；**停止监听并退出** 还会关闭界面任务。停止后再次打开界面不会自动启动，需点击开启。关闭 **记录通知事件** 只暂停写入通知日志，不关闭服务。

## 记录什么

- 通用字段：事件 ID、带时区的接收时间、毫秒时间戳、schema 版本。
- 通知字段：来源包名、通知 key / ID / tag、通知时间、channel、category、用户句柄、是否持续通知、是否分组摘要、是否当前会话内更新。
- 开启正文记录时：系统提供的标题、正文、展开正文、子标题、多行文本；Android 11+ 还尝试读取 MessagingStyle 消息。
- 连接 / 断开、服务启停请求、暂停 / 恢复、配置变更也有独立事件，便于排查。
- 每个文本字段最多 4096 字符；多行及 MessagingStyle 最多取 20 项。系统未提供的内容不会补造。

日志保存在 App 私有目录 `files/notification-logs/`。当前文件为 `events.jsonl`，每个文件约 2 MiB，最多保留当前文件及 3 个归档，超出后覆盖最早归档。导出按旧到新合并全部保留文件，界面显示最近 30 条。

没有互联网权限，不上传日志；Logcat 的 `MonicaNotify` 标签只打印事件类型、来源包名和事件 ID。标题和正文只写入本地文件。暂停开关仅控制通知事件，手动配置操作和服务连接事件仍会记录。

## 把日志拿到电脑

最简单的方式是在 App 中 **导出日志**。应用内导出与写入共用同一个串行队列，导出期间不会与日志轮转交错。

这个调试版也可使用 ADB 取出原始日志归档。建议先在 App 内暂停通知记录，以避免取出过程中恰好发生日志轮转：

```powershell
cd F:\Monica\apps\android
.\pull-logs.ps1 -DeviceId YOUR_DEVICE_ID
```

默认输出到仓库根目录 `artifacts/`，文件名为 `notification-logs-时间.tar`。脚本用二进制流保存，避免 Windows PowerShell 的文本重定向破坏归档。

实时看事件元数据：

```powershell
adb logcat -s MonicaNotify:I
```

## 编译

离线编译脚本不依赖 Gradle 下载。需要 Windows PowerShell、JDK 11+、Android SDK Platform 34 和 Build Tools 34.0.0：

```powershell
.\build.ps1
# 也可以明确指定：
.\build.ps1 -SdkRoot C:\Android\Sdk -JdkRoot C:\Java\jdk-17
```

输出在 `build/outputs/`。首次编译会在 `build/debug.keystore` 创建本机调试签名。保留该文件，后续 APK 才能覆盖安装；不同签名不能直接覆盖。此签名仅用于测试分发。

项目同时包含 Android Studio 的 Gradle 配置；使用该入口时需自行准备 Gradle 8.2+ 和 JDK 17，以及 AGP 8.2.2 对应依赖。仓库不包含 Gradle Wrapper，当前已验证的构建入口是 `build.ps1`。

## 实机验证

`tests/` 包含一个无第三方依赖的 Instrumentation 测试入口。测试只临时选择 `com.android.shell`，使用合成通知，不选择聊天 App；结束时恢复原有选择、正文开关、记录开关和通知使用权。测试会留下合成通知和合成事件日志。

```powershell
.\build.ps1 -IncludeTests
adb install -r .\build\outputs\monica-notification-logger-debug.apk
adb install -r .\build\outputs\monica-notification-logger-tests.apk
adb shell am instrument -w com.monica.notificationlogger.tests/com.monica.notificationlogger.LoggerInstrumentation
```

验证范围包括系统回调、中文内容、通知更新、暂停、来源过滤、空选择、关闭正文、监听重连、控制接口、服务停止与重启、停止后打开界面、JSONL 导出、日志轮转与清空。轮转和清空测试使用独立缓存目录，不删除已有事件日志。测试输出必须包含 `PASS`；ADB 命令的退出码本身不足以说明测试成功。

## 当前边界

- 只感知系统实际发布的通知；关闭通知、目标 App 不发通知等情况无法检测。
- 不读取历史聊天记录，不打开或操作目标 App，不接入大模型。
- 没有轮询、WakeLock 或额外的前台保活服务。日志写入、轮转、导出均异步执行；界面刷新由事件通知触发。
- 返回桌面后系统监听服务可以工作。强制停止、撤销权限、部分厂商后台限制仍可能中断；不能保证所有机型持续在线。状态卡及连接事件用于排查，未做长时间待机与重启验证。
- Android 或目标 App 可能隐藏通知正文，尤其是敏感信息；只能记录系统允许提供的字段。
- 单次监听会话会保留最多 2048 个通知 key 判断更新；调试版保留原始回调，不做消息级合并或幂等处理。

后续可在 `NotificationCaptureService.onNotificationPosted()` 生成标准事件后接入事件队列、传输和 Agent 调度，保留本地日志作为排障依据。

平台参考：[通知监听服务](https://developer.android.com/reference/android/service/notification/NotificationListenerService)、[系统文件导出](https://developer.android.com/training/data-storage/shared/documents-files)。
