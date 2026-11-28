# Monica Device Bridge · Monica 设备桥

获取手机当前状态、观察界面行为，并执行有限的系统层控制。名字中的 **Bridge** 表示它连接电脑端工具与手机端的观察、操作能力，后续也能承接其他识别方式。

这是从本仓库的 Pixel 6 实机探针整理出的 **v0.1 调试原型**：一个 Android APK 加一个电脑端 Python 客户端。APK 内使用 Android `Instrumentation` / `UiAutomation`，即 UI Automator 使用的底层系统自动化通道；目前没有依赖 AndroidX UI Automator 或 Python `uiautomator2`。

**它没有可点击打开的手机界面，也不是安装后自动运行的常驻服务。** 安装后，通过已授权的 ADB 启动一次有限时长的会话；每次会话完成后退出。直接在桌面寻找 App 图标打不开它，属于正常情况。

## 当前范围

| 能力 | 当前实现 |
|---|---|
| 获取状态 | 当前窗口控件树、其他可访问窗口、文字/描述、类型、坐标、资源 ID、父子层级、可见性、点击/滚动/选中等属性 |
| 获取画面 | 截图 PNG，可关闭；系统保护或遮挡内容不保证可截取 |
| 观察行为 | 1–60 秒内的无障碍事件元数据，包括窗口变化、滚动、内容变化、选中及焦点等 |
| 系统控制 | Home、Back、最近任务、通知栏/快捷设置展开收起，以及限定在系统窗口的点击、滑动和节点滚动 |
| 结果导出 | 电脑端 UTF-8 JSON、PNG、Instrumentation 输出 |
| 未实现 | OCR、图标检测、图像语义理解、App 内通用控制、常驻远程服务、网络 API、Agent 调度和跨帧稳定 ID |

`snapshot` 可以读取当前应用向系统暴露的树，不保证内容完整。`click`、`tap`、`swipe`、节点滚动当前只接受系统默认桌面、`com.android.systemui`、`com.android.settings` 为活动窗口。Home / Back / 最近任务等全局导航不受此限制，便于返回系统界面。这是当前功能边界，不是面向敌对并发输入的隔离机制。

同一仓库的 [`apps/android/`](../android/README.md) 是另一个 APK，用 `NotificationListenerService` 持续收集系统通知。它与本模块分别构建；设备桥观察的是有限会话内的界面/窗口事件，不能替代持续通知监听，也不是后端服务。

## 准备环境

- Android 8.0 / API 26 及以上设备；目前实际验证为 Pixel 6 / Android 13 / Pixel Launcher。
- 手机开启开发者选项与 USB 调试，解锁屏幕，并在手机上允许这台电脑调试。
- 电脑安装 Android SDK Platform Tools，`adb devices -l` 中设备状态应为 `device`。
- 编译需要 Windows PowerShell、JDK 11+、Android SDK Platform 34、Build Tools 34.0.0。
- 客户端需要 Python 3.7+，仅使用标准库，没有 pip 依赖。

未验证其他厂商桌面、折叠屏、多显示器、工作资料或锁屏场景。不能把 Pixel 的表现当成所有手机的保证。

## 编译与安装

以下命令从仓库根目录执行；把 `YOUR_DEVICE_ID` 换成 `adb devices` 列出的序列号。

```powershell
cd apps\device-bridge
.\build.ps1

# SDK/JDK 不在默认位置时：
.\build.ps1 -SdkRoot C:\Android\Sdk -JdkRoot C:\Java\jdk-17

adb devices -l
adb -s YOUR_DEVICE_ID install -r .\build\outputs\monica-device-bridge-debug.apk
```

构建脚本离线调用 SDK 的 javac、d8、aapt2、zipalign、apksigner，不需要 Gradle 或下载依赖。APK 位于 `build/outputs/`；调试签名首次生成在 `build/debug.keystore`。保留该签名才能覆盖安装；仓库不包含签名和 APK。当前没有 Gradle / Android Studio 工程入口。

应用包名是 `com.monica.devicebridge`，Instrumentation 入口是 `com.monica.devicebridge.DeviceBridgeInstrumentation`。应用没有互联网权限、网络监听端口、后台服务或普通启动 Activity。

## 第一次使用：读当前界面

```powershell
python .\bridge.py --device YOUR_DEVICE_ID snapshot

# 只输出结构，不取截图：
python .\bridge.py --device YOUR_DEVICE_ID snapshot --no-screenshot

# 明确指定电脑端输出目录：
python .\bridge.py --device YOUR_DEVICE_ID --output .\output\first-run snapshot
```

**全局选项 `--device`、`--adb`、`--output` 放在子命令前面。** 如果只有一台已授权设备，`--device` 可省略；存在多台设备时必须指定。ADB 不在 PATH 时，使用 `--adb C:\Android\Sdk\platform-tools\adb.exe`。

每次操作创建独立的会话目录，默认在本模块 `output/时间/会话ID/`：

```text
result.json           # 成功/错误、设备、控件、窗口、事件、计时
screen.png            # 截图，关闭截图或系统不提供画面时没有此文件
instrumentation.txt   # 原始 Android 测试入口输出
```

手机端保存在 APK 私有目录 `files/result.json`、`files/screen.png`，下一次会话会覆盖；电脑端按会话保留。客户端校验会话 ID，避免把上一次结果误当成本次结果。**同一设备的请求应串行执行**，不支持多个调用方同时启动会话。

默认还会在同一进程内重复读取两次并记录计时，`--samples 1` 可以关闭重复采样，最多 10 次。重复读取可能命中无障碍缓存，不能直接换算为动态 FPS。

## 观察界面变化

```powershell
python .\bridge.py --device YOUR_DEVICE_ID observe --seconds 10
```

在这 10 秒内手动翻页或展开系统面板，会话结束后从 `result.json` 的 `events` 查看记录。`before` 与 `snapshot` 分别是开始和结束时的状态，**不是每个事件发生时的完整控件树**。此模式不主动改变画面，不保证所有触摸或业务行为都会产生事件。

事件只存类型、来源包/类、滚动位置、列表索引及时间等元数据，不额外复制事件正文。控件树和截图本身仍可能含通知及界面文字。单次最多保留 2048 条事件，超出数量记录在 `dropped_events`。

## 系统层控制

```powershell
python .\bridge.py --device YOUR_DEVICE_ID control home
python .\bridge.py --device YOUR_DEVICE_ID control back
python .\bridge.py --device YOUR_DEVICE_ID control recents
python .\bridge.py --device YOUR_DEVICE_ID control notifications
python .\bridge.py --device YOUR_DEVICE_ID control quick-settings
python .\bridge.py --device YOUR_DEVICE_ID control collapse
```

按当前系统界面中的**精确文字或 content description** 查找控件；下面的“设置”示例要求桌面上确实有该标签：

```powershell
python .\bridge.py --device YOUR_DEVICE_ID control home
python .\bridge.py --device YOUR_DEVICE_ID control click --text 设置
python .\bridge.py --device YOUR_DEVICE_ID control home
```

也可用 `--resource-id`，或同时提供文字和 ID 缩小范围。找不到或匹配到多个节点时会报错，不会任选一个。文字节点不可点击时，尝试向上寻找可点击父节点。资源 ID 不一定唯一，快照内的 `index` 也不是跨页稳定标识。

当前界面只有一个可见、可用的滚动控件时：

```powershell
python .\bridge.py --device YOUR_DEVICE_ID control scroll-forward
python .\bridge.py --device YOUR_DEVICE_ID control scroll-backward
# 多个滚动控件时，用 --resource-id 精确指定。
```

需要坐标时，使用快照 `device.width/height` 对应的屏幕像素。以下仅是 1080×2400 的示例，不要直接套用其他尺寸：

```powershell
python .\bridge.py --device YOUR_DEVICE_ID control swipe --x1 900 --y1 1200 --x2 180 --y2 1200 --duration-ms 350
python .\bridge.py --device YOUR_DEVICE_ID control tap --x 540 --y 1200
```

`control` 默认在操作后等待 900 毫秒再取结果，可用 `--settle-ms 1200` 调整，范围 0–5000。等待时间不代表动画一定结束。点击和滑动会真正操作手机，请针对预期目标使用；本模块没有撤销操作。

按标签点击及滚动通过节点 `performAction` 执行；坐标点击和滑动通过 UiAutomation 调用经过数值校验的固定 `input tap/swipe` 命令。没有开放任意 shell 命令入口。

结果中 `action.accepted` 只表示输入/节点动作被接受，或系统面板命令已发出，**不证明目标已经完成**。需要检查 `before`、`snapshot`、事件或截图。实机测试发现：桌面边界的滚动动作也可能返回 true，但没有翻页。

## 复现系统分页巡检

```powershell
python .\bridge.py --device YOUR_DEVICE_ID --output .\output\survey survey
```

这个命令会实际导航手机：桌面左右滑动、打开抽屉并滚动、打开最近任务并滑动、打开并滚动通知栏、切换快捷设置页面，最后收起面板回到桌面。不会卸载 APK，也不恢复开始时的 App 页面。每个阶段保存结果，汇总在 `survey.json`；中途异常也会尝试收起面板并回桌面。

`survey` 是针对本次 **Pixel 风格布局** 的示例：手势按屏幕比例生成，快捷设置尝试三页。其他机型可能页数、方向、布局或滚动节点不同，需要先 snapshot 再调整 `bridge.py` 的巡检步骤。它不是通用机型兼容性测试，也不会仅凭 accepted 就宣布每页切换成功。不同品牌的系统设置包名也可能需要后续适配。

## 不经过 Python 的底层用法

```powershell
adb -s YOUR_DEVICE_ID shell am instrument -w -e mode snapshot -e run_id manual-001 com.monica.devicebridge/com.monica.devicebridge.DeviceBridgeInstrumentation

# 按原始字节保存 UTF-8 JSON，避免经过 PowerShell 的文本解码和重定向：
python -c "import pathlib,subprocess; pathlib.Path('output-result.json').write_bytes(subprocess.check_output(['adb','-s','YOUR_DEVICE_ID','exec-out','run-as','com.monica.devicebridge','cat','files/result.json']))"
```

成功输出应包含 `DEVICE_BRIDGE_OK`，并且 JSON 的 `ok` 为 true。ADB 退出码本身不能判断 Instrumentation 成功。截图是二进制文件，建议用 Python 客户端提取，避免文本重定向破坏 PNG。

如果看到 `UiAutomationService ... already registered`，说明自动化通道可能被其他 Instrumentation/测试会话占用。等该会话正常结束后重试，并确保同一设备的请求串行执行；客户端不会强行终止其他测试。

卸载：

```powershell
adb -s YOUR_DEVICE_ID uninstall com.monica.devicebridge
```

## 结果字段与限制

- `backend: android.uiautomation` 标识实际数据来源；schema 版本目前为 1。
- `snapshot.nodes` 是活动窗口的树；`windows` 单独列出系统开放的其他窗口，可能再次包含活动窗口，统计时不要重复相加。
- `visible_in_screen` 结合系统可见属性和有效屏幕边界，不能证明没有被其他窗口遮挡。
- 单棵树最多 3000 个节点、深度 70，截断时标记 `truncated`。树和截图不是同一个原子帧，动画中可能不完全一致。
- 容器、屏外节点、重复文字都可能存在；节点数量不是视觉元素数量或识别准确率。
- `read_ms` 是进程内读活动根节点并遍历的时间，不包含启动、等待、截图、多窗口枚举和传输。当前 Python 客户端每条命令启动一次会话，不是低延迟常驻 RPC。
- Android 无障碍会缓存节点，变化后读取通常比静态重复读取慢。系统事件时间到回调的延迟也不是完整控制链路延迟。
- 这是调试签名 APK，依赖已授权的 ADB、Instrumentation 与 `run-as`；尚未验证发布签名、长期驻留或后台重连。

## App 内部识别与后续扩展

当前重点是系统层；后续再按具体 App 决定内部读取、定位和操作方案。

能否取得控件树，取决于 App 是否向 Android 暴露有用的无障碍语义。不是原生组件也可能提供可访问节点，原生页面也可能隐藏信息。Canvas、自绘界面、游戏、部分 WebView 或缺失语义的跨平台界面，可能只有空根节点或不完整树。

本次 Pixel 6 上的微信通讯录页，旧探针通过 UI Automator 命令行和底层接口反复读取时都只取得一个空根节点。这个结果仅限当时的设备、版本、页面及测试配置，不代表整个微信或所有非原生 App 都不可读取。

后续可讨论：

1. 先使用系统控件树，对暴露良好语义的 App 做适配。
2. 对树缺失的区域补充 OCR、图标检测、模板匹配或界面视觉模型。
3. 用变化区域检测和跨帧匹配复用识别结果，处理滚动、动画和列表复用。
4. 为不同来源保留来源字段、坐标、时间和置信度，避免把视觉推测当成系统声明。
5. 需要时再设计与通知日志模块、设备事件流、Agent 以及服务端的集成；当前没有实现这些接口。

不要为了拿到内部树而假定所有 App 必须采用同一种技术，也不要在节点为空时编造控件。

## 实机验证记录

整理前已在 Pixel 6 / Android 13 上验证桌面两页、抽屉上下部、最近任务、通知栏滚动、快捷设置三页；共采集 27 个阶段快照。桌面可见节点为 38 / 30，抽屉为 51 / 49，快捷设置三页为 109 / 107 / 67。这些是当时界面状态下的结果，安装内容、通知和布局变化都会影响数量。

本模块的构建和运行结果另见 [验证记录](VALIDATION.md)。本地实机截图、控件原文、通知内容、构建产物和签名不提交 Git；`output/`、`build/` 已忽略。

复现实机基础检查（已安装 APK；会展开通知栏，结束回桌面）：

```powershell
python .\tests\smoke.py --device YOUR_DEVICE_ID
```

该入口验证桌面读取、多窗口、PNG、重复计时、无效坐标/选择器拒绝、事件观察及返回桌面，不要求特定桌面应用名称。

针对本次中文 Pixel 6 配置，还可检查快捷设置真实页码依次为 1 → 2 → 3 → 2 → 1，并在桌面按坐标点击“设置”图标：

```powershell
python .\tests\pixel_paging.py --device YOUR_DEVICE_ID
```

这个检查要求默认桌面存在“设置”图标，不能直接作为其他机型/语言的通用测试。

平台参考：[UiAutomation](https://developer.android.com/reference/android/app/UiAutomation)、[UI Automator](https://developer.android.com/training/testing/other-components/ui-automator)、[AccessibilityNodeInfo](https://developer.android.com/reference/android/view/accessibility/AccessibilityNodeInfo)。
