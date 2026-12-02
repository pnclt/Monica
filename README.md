# Monica

Monica 连接 Agent、私有云工作台和 Android 手机执行器。Agent 可以是在服务器上配置模型与角色的托管助手，也可以是通过 Skill 独立运行的外部 Agent。工作台管理账号、权限、通知与执行记录；手机负责通知采集、OCR/OpenCV 感知及原生操作，不运行模型或任务规划。

## 从这里开始

**[打开手机工作台](http://8.136.210.17/monica/)**，首次使用通过管理员私下提供的一次性初始化链接设置账号。登录后添加手机、查看在线状态与真实屏幕，再在“Agent 接入”下载 Skill 和专属邀请。普通用户不需要从脚本、接口 JSON 或调试面板开始。

使用步骤见 **[用户入门](docs/consumer-quickstart.md)**。手机产品界面和签名 APK 说明见[手机端](apps/mobile-agent/README.md)，外部 Agent 的独立初始化见[Skill](integrations/phone-executor/SKILL.md)，维护与账号恢复见[ECS 部署](deploy/phone-relay/deploy.README.md)。

实际交付与边界见[0.7.0 产品验收](docs/consumer-delivery-validation.md)，其中区分公网真机结果、软件回归及尚未验证的项目。

本轮源码新增**托管通知 Agent 与网页实时接管**，设计见[Agent 接管与网页手机控制](docs/agent-takeover-and-web-control.md)。截至本次说明更新，新代码尚未部署到 ECS，真实手机持续投屏及本轮托管通知闭环仍待验收；已有 0.7.0 验收不能代替这些新功能的交付证据。

- 托管 Agent 在“Agent 接入”配置角色、手机、应用、细分权限、触发条件与模型，默认关闭，保存后需要明确启用。支持 OpenAI 兼容、千问原生和 Codex Bot 三类接口。角色不能扩大执行权限；模型配置已填写也不等于接口已验证。
- 外部 Skill Agent 保留独立 RSA 身份及可编辑授权，由自己的运行环境处理规划、记忆和调度。“已授权”不等于进程在线；托管助手也需要服务器 worker 实际在线。
- 新通知诊断显示 worker 心跳、最近已授权应用通知的时间/留存计数及任务失败原因。仅符合启用时间与触发规则的新系统通知生成任务；处理反馈保存在运行记录，微信自动发送需要另外授权并完成页面核验。
- 网页实时接管需手机通过 MediaProjection 系统授权，与 Agent 共用独占租约，不能抢占。停止采集后新会话需重新授权。720 像素宽、8 fps 是默认配置上限，实际帧率和操作延迟尚未完成真机测量。

Codex Bot 推荐选择“已授权的 Codex Bot”：运行环境使用已有 RSA 身份主动连接工作台领取模型任务，无需向公网开放本机端口，也无需填写模型接口密钥。只列出权限覆盖目标手机和所选读取范围的外部身份，选择它不会扩大授权。Bot 最近轮询时间与模型实际调用结果分别显示；电脑上的 Bot 需要电脑保持在线，以后可以搬到独立登录的云端环境。

在“Agent 接入”的配置旁或接入包区域点击“下载 Codex Bot”，解压后按包内说明启动，无需克隆工程。运行环境需要安装并登录官方 Codex CLI；运行包不含账号、RSA 私钥或登录凭据，不需要把现有登录复制给服务器。

“接口桥接（高级）”保留原有 HTTP 兼容桥。Codex Bot 均使用独立的官方 Codex CLI 运行环境，不是当前桌面聊天，不复制 OAuth 凭据到 ECS。本机 HTTP 桥已完成真实模型合成请求验证；新增主动领取模式及云端闭环仍待分别验收。

0.7.0 产品接入使用 RSA 初始化：手机私钥在 Android Keystore 中生成，Agent 私钥留在自己的环境；固定服务器指纹后验证请求、响应和 WebSocket 消息。产品部署关闭旧 Bearer 配对入口。协议见[RSA 与产品接口](contracts/phone-executor/PRODUCT_AUTH_V2.md)。

本次 ECS 按所有者要求继续使用 **HTTP/WS**。RSA 验证身份和完整性，**业务内容、网页登录及会话仍以明文传输**；HTTP 网页代码也不受 RSA 保护。服务器内部 TLS 与公网 HTTP 分段独立。默认 HTTPS 接入仍受支持。

## 工程与历史验证

以下保留前阶段 0.6.1 的工程验收及历史原型。当前消费者入口、账号初始化和 RSA 接入以上方 0.7.0 说明为准。

0.6.1 历史方向为 **外部 Agent → 私有云 Relay → Android 手机执行器**。该阶段 Relay 只转发、不运行模型或任务 worker；本轮源码已扩展为托管 worker 与外部 Skill 并存。手机仍只负责通知/页面数据采集、OCR/OpenCV和原生操作，主动联网，日常执行不经 ADB。默认使用 HTTPS/WSS；用户指定的 HTTP/WS 入口需要部署、手机和客户端分别显式启用，数据无传输加密。

历史版本0.6.1，**该阶段首版功能闭环已完成**。Pixel 6 经 ECS `/monica` 跑通真实微信通知上行、外部 Agent 读取、通知入口打开与聊天页/首页 OCR 观察；8 项声明命令、重复/冲突/过期/旧帧拒绝、取消/停止后新租约恢复，以及同绑定正常重启连接后的事件游标/去重均通过。本机开发 Relay 已停，手机仍在线并留在执行器首页，验收租约已释放。USB 仍物理连接，不宣称拔线公网验收；没有通过执行器发送微信消息。该阶段未验收长时运行、第二台真机、云端 worker/调度和页面规则网络导入；本轮新增 worker 的状态以上文为准。

此前0.6.0在真实 PostgreSQL＋LAN TLS/WSS 上跑通微信首页/聊天页只读识别、旧帧拒绝和停止后新租约恢复；合成 Android 通知的断线缓存与重连去重也通过。双模拟设备的实际 TLS 并发尚非双真机。具体证据和边界见[Relay 联调验收记录](docs/phone-executor-relay-validation.md)。迁移分工见[执行器方案](docs/cloud-agent-phone-executor-plan.md)、[模块实现计划](docs/phone-executor-detailed-implementation-plan.md)和[鉴权设计](docs/phone-executor-auth-design.md)。此前[手机自主Agent规划](docs/mobile-agent-implementation-plan.md)和[案例对比](docs/mobile-agent-open-source-comparison.md)保留为历史与技术参考；历史计划中的“尚未实现”以本次验收记录为准。

## 开发与接入入口

| 组件 | 入口 | 职责 |
|---|---|---|
| 私有云 Relay | [服务端部署与测试](services/phone-relay/README.md) | 账号、授权、租约、事件与命令转发；本轮新增托管通知 worker 和网页接管 |
| Android 执行器 | [手机端说明](apps/mobile-agent/README.md#060-relay-integration) | 主动联网、端侧感知、原生执行、停止及持久化回执 |
| 外部 Agent 接入 | [phone-executor Skill](integrations/phone-executor/SKILL.md)、[调用流程](integrations/phone-executor/references/workflow.md) | 发现能力、取得租约、观察页面、提交单条命令与查询结果 |
| 统一协议 | [v1 契约](contracts/phone-executor/v1/CONTRACT.md)、[命令 Schema](contracts/phone-executor/v1/command.schema.json)、[协议 Schema](contracts/phone-executor/v1/protocol.json) | 冻结 `monica.executor.v1` 线格式、权限与状态含义 |
| 验收边界 | [本轮验证记录](docs/phone-executor-relay-validation.md) | 区分单元/契约测试、模拟设备和真机证据 |

先部署 Relay 并创建限定权限的配对信息，再在手机上配对、开启连接；外部 Agent 使用自己的凭据通过 Skill 调用。默认 TLS，HTTP 测试配置见各组件说明。截图/操作需要有效租约和当前页面证据。已入队或已提交 Android 不等于业务成功，超时后查询原命令，不自动重复点击。公网链路、长时后台运行和真实新微信通知的实际验收状态见[验证记录](docs/phone-executor-relay-validation.md)；外部 Agent 及长期业务调度仍需自己的运行环境；托管通知 worker 的配置与诊断见本轮说明。

## 目录

```text
Monica/
├── apps/
│   ├── android/           # Android App：系统通知监听、本地日志和导出
│   ├── device-bridge/     # Monica 设备桥：UiAutomation 状态、事件与系统层控制
│   ├── mobile-agent/      # 手机执行器：原生控制、OCR/CV、规则库和已合并通知采集
│   └── vision-benchmark/  # 端侧 OpenCV / OCR 基线验证（已冻结）
├── services/
│   ├── phone-relay/      # 私有工作台、Relay、托管通知 worker 与 PostgreSQL
│   ├── codex-bot/        # 可选独立 Codex CLI 对话桥，需另外部署登录
│   └── visual-agent/     # 页面学习库 / CLI、Codex 多轮会话测试服务
├── integrations/
│   └── phone-executor/   # 外部 Agent Skill、RSA HTTP 客户端与契约测试
├── contracts/
│   └── phone-executor/   # 冻结的 v1 命令与 REST/WSS 协议
├── tools/
│   └── monica.py          # 模型可调用的 ADB CLI，输出 JSON
└── docs/
    └── architecture.md   # 当前边界及后续架构方向
```

手机 App 内的通知监听服务是 Android 组件；后端 Relay 位于 `services/phone-relay/`，两者分别维护。

## 历史组件与原型

0.6.1执行器已合并通知采集、视觉/控制和 Relay 网络通道，外部Agent接入包见[phone-executor Skill](integrations/phone-executor/SKILL.md)。以下保留已有组件能力和历史原型记录；电脑版助手及0.2–0.4手机任务循环不在当前手机执行路径中。各阶段历史结果不代替[本轮联网验收](docs/phone-executor-relay-validation.md)。

- 选择要监控的 Android App，通过系统通知回调接收事件。
- 记录本地 JSONL 日志，可选择是否包含通知标题和正文。
- 暂停记录、查看最近事件、日志轮转和导出。
- 明确开启 / 停止监听服务、停止并退出，停止后重开界面不会自动启动。
- 通过 ADB CLI 授予通知使用权、查找 App、修改名单和控制监听。
- 包含 PowerShell 离线构建脚本、ADB 取日志脚本和实机验证入口。
- Monica Device Bridge 提供界面控件树、截图、有限会话的事件观察，以及桌面、通知栏、快捷设置等系统层操作。
- 通用页面学习核心提供规则 Schema、提示词、提案校验、原图模板裁剪和候选版本库；可用合成示例离线运行。
- 本机会话测试接口处理多轮文字与 PNG，保存各自历史并支持重启后继续；新增 OpenAI Chat Completions 兼容子集，可配置切换 Codex 测试后端与兼容模型 API。
- 微信助手原型通过 ADB 接收通知增量，调用模型后执行文字回复、手机日历查询和每周原生接龙；支持任务去重、执行校验与持久化。
- 本机调用查看页显示请求、回复、耗时、手机执行步骤和定时触发结果。
- 新增独立手机 Agent P0 APK：截图、点击、滑动、中文输入均由手机原生服务执行；Pixel 6连接状态与物理拔线自测均通过，真实App适配已完成连接状态检查。
- 手机Agent已接入P1原型：可配置兼容模型API，手机持有目标与上下文，逐步执行并重新截图；测试页真实模型联调与模拟协议验证已完成，多个真实App和独立网络任务尚未验收。见[P1运行时](docs/mobile-agent-runtime.md)。
- P2已将OCR/OpenCV接入手机：微信首页／聊天页的三模式对比各3次，本地读取工具使规划调用3→2，总耗时中位数32.625→28.144秒；只换OCR/CV未减少规划调用。未知页原图兜底与识别中停止已验证。见[实测报告](docs/pixel6-vision-fast-path-validation.md)。
- 0.4.0跑通微信首页／聊天页的模型页面学习、候选验证、发布／回滚，以及关闭人工模板后的原生只读操作；未知页原图兜底、学习中停止、息屏取消与显式恢复均有实机记录。11个正负及布局变体样本手机回放通过。见[视觉与控制闭环验收](docs/mobile-agent-visual-control-acceptance.md)。

开始使用、编译及测试请看 [Android App 说明](apps/android/README.md)。模型控制见 [ADB CLI 与控制接口](docs/control-api.md)，设计方向见 [架构说明](docs/architecture.md)。

手机原生控制通道见 [手机执行器说明](apps/mobile-agent/README.md) 和 [Pixel 6原生控制验证](docs/pixel6-native-control-validation.md)。历史版本实现过单App规划循环和微信两类页面的视觉学习闭环；当前手机停用本地规划，服务器托管通知助手与外部 Agent 共享执行能力；通用长期记忆和业务调度仍交由相应 Agent 运行环境，网络链路按本轮记录单独验收。

设备状态和系统界面控制见 [Monica Device Bridge 使用说明](apps/device-bridge/README.md)。设备桥是独立的调试 APK，通过 ADB 启动 Instrumentation；当前没有手机端操作界面，也尚未集成 App 内部视觉识别。独立基线结果见 [Pixel 6 视觉实测](docs/pixel6-vision-validation.md)。

历史本机会话接口及 [调用查看页](docs/call-inspector.md)使用 `http://127.0.0.1:8765/`，它是推理测试接口，不是 Relay 控制地址；管理用法见 [会话测试服务](docs/local-session-test-service.md)，可替换模型的调用方式见 [API 兼容与配置](docs/model-api-compatibility.md)。该原型推理沿用现有 Codex 登录，没有部署本地模型权重。微信助手的历史运行条件、已验证范围与待验收项目见 [最小闭环说明](docs/wechat-assistant-runtime.md)。页面学习核心见 [实施计划](docs/visual-agent-implementation-plan.md)；当前 Relay 尚未发布规则网络导入能力。

## 本地文件

编译产物、手机通知日志、截图、本机 SDK 配置和签名文件不入库。`artifacts/` 可用于本地保存 APK 和取出的日志；各组件的构建产物保存在自己的 `build/` 下。

## 开源协议

除另有说明外，本仓库的代码和文档均采用 **GNU General Public License v3.0 only（GPL-3.0-only）**，仅限第 3 版。完整条款见 [LICENSE](LICENSE)。

你可以在该协议约定下使用、修改和分发本项目，包括商业用途。分发本项目或其衍生作品时，须遵守 GPL 3.0 关于许可证保留、修改说明及相应源码提供等要求。

本项目按“现状”提供，不附带任何明示或默示的担保，具体以许可证条款为准。
