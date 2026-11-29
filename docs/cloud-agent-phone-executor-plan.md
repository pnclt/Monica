# 云端 Agent＋私有云中转＋手机执行器

2026-11-29，按用户最新决定替代“手机自主 Agent”作为后续产品方向。0.4.0 及此前的验收记录保留为历史证据。手机目录和包名暂不改，以便原位升级、保留已学习规则及控制授权；应用名改为“Monica 手机执行器”。

2026-11-30实施更新：已按[模块实现与四线并行方案](phone-executor-detailed-implementation-plan.md)完成契约、Relay、手机联网执行器和Skill。实际协议以[冻结契约](../contracts/phone-executor/v1/CONTRACT.md)为准，实施结果与未完成项见[首轮验收](phone-executor-relay-validation.md)。下文保留总体设计，包括尚待实现的云端worker、调度和规则导入，不代表这些能力已经交付。

## 1. 边界先确定

保留原汇报的 1–4：原生控制、OCR/OpenCV 快识别、声明式页面规则库、未知页原图输出。原来的手机任务循环、模型规划和任务恢复退出运行路径。页面“学习”拆成外部 Agent 生成提案、手机按来源帧校验/裁图/验证/发布；手机不再自己发起 VLM 请求。

| 模块 | 手机执行器 | 私有云中转 | 外部/云端 Agent |
|---|---|---|---|
| 通知 | 系统回调采集、原始事件、筛选、缓存 | 持久化、确认、去重、订阅路由 | 判断是否回应、合并上下文、生成任务 |
| 页面 | 原生截图、OCR/CV、规则匹配、未知时返回原图 | 传输及短期对象存储 | 看图、生成规则提案、决定下一步 |
| 操作 | 执行一条指令、检查前台/帧/权限、报告结果 | 校验身份、设备串行租约、命令状态 | 规划多步过程、检查业务结果、失败调整 |
| 会话/记忆 | 保留短期帧、执行日志和必要的传输状态 | 设备连接、命令和事件账本 | 目标、长上下文、任务、记忆、技能 |
| 定时任务 | 到达时执行有效命令 | 保存到期触发、唤醒云端 worker | 到期重新观察、规划和执行 |
| 停止 | 本地停止和单命令取消、撤销执行 epoch | 取消分发、连接状态 | 决定是否恢复任务；恢复前重新观察 |

手机保留执行幂等账本、网络重连/心跳、过期指令拒绝与急停，这些是执行可靠性，不是手机任务规划。停止已提交的 Android 手势只能撤销后续动作，不能保证回收已经发生的点击。

**中转服务器并不等于常驻 Agent。** 若只有桌面 Codex/Dot 作为调用者，电脑离线后手机可继续采集和缓存，但不会凭中转服务器自动产生智能决策。要实现电脑关闭仍自动处理消息/定时任务，Agent worker 本身也要部署在云端，或使用能在服务器执行的 Agent 运行时与模型 API。Codex/Dot可以作为另一种交互入口，不应成为唯一后台执行者。

## 2. 拓扑与协议选择

```mermaid
flowchart LR
    U[用户 / Codex / 支持工具的其他客户端] -->|Skill＋HTTPS API 或 MCP 适配| R[私有云 Relay]
    W[云端 Agent worker：规划/记忆/规则学习] <-->|事件与命令| R
    S[云端任务触发器] --> W
    R <-->|手机主动发起 WSS TLS连接| P[手机执行器]
    P --> N[NotificationListenerService / 私有事件缓存]
    P --> V[截图 / OCR / OpenCV / 页面规则库]
    P --> C[Accessibility / InputConnection 原生控制]
```

Agent 侧先实现普通 HTTPS JSON API，便于 Codex 通过 Skill 中的标准库 HTTP 客户端调用。MCP 是同一 API 的适配器，不再维护第二套控制逻辑。手机主动连服务器，避免移动网络 NAT、手机开放端口、USB和固定家庭IP依赖。

MCP 传输需要按目标客户端支持的规范版本协商，不能把一个普通 REST 地址声称为已兼容 MCP。已核对的正式参考是 [MCP 2025-11-25 传输规范](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)。本轮尚未实现 MCP server，也未确认用户提到的 Dot 产品实例如何配置工具；Skill 文件本身不会赋予客户端新的网络工具能力。

## 3. 手机代码改动

| 现有代码 | 本轮/后续处理 |
|---|---|
| `PhoneController`、`AgentInputMethodService`、`FrameComparison` | 复用截图、点击、滑动、返回、中文输入及帧连续性校验；后续由单指令 dispatcher 调用 |
| `VisionWorker`、`OcrEngine`、`AdaptiveMatcher`、`LearnedMatcher` | 保留本地快路径，统一输出带 frame_id/来源/置信度的 Observation；未知原图供外部 Agent 获取 |
| `PageRules`、`RuleSchema` | 保留协议/裁图/验证/发布/回滚；后续添加外部 proposal 导入及不含模型密钥的 provenance 入参 |
| `AgentRuntime`、`PageLearning`、`WechatReadOperation` | 旧源码作为历史保留，不创建手机规划器、不运行多步读聊天宏、不从手机请求模型；由外部 Agent 或外部技能编排 |
| `MainActivity`、视觉/规则界面 | 本轮切换为执行器面板，去掉目标输入、模型设置、任务启动和任务恢复入口 |
| 原通知工程 4 个核心类 | 本轮合并到同一 APK，保留原系统绑定监听和日志功能；旧工程及旧日志不改动 |
| 新增 `RelayConnectionService` | 后续实现用户启动的连接服务、WSS/鉴权/心跳/重连、能力状态，禁止借无障碍服务承担无关网络保活 |
| 新增 `CommandDispatcher` / `CommandLedger` / `EventOutbox` | 后续负责串行指令、持久化幂等、回执与按游标 ACK 的事件上行；不承载业务任务循环 |

暂保留 `apps/mobile-agent`、`com.monica.agent` 路径/包名。迁移时删除历史目录或换包名没有运行收益，反而会丢失原位升级和既有授权。

## 4. 通知合并的具体范围

从 `apps/android/.../notificationlogger/` 复用 `NotificationCaptureService`、`MonitorSettings`、`MonitorController`、`EventLog`，适配新包。新增执行器通知设置页，支持通知使用权、监听启停、App 名单、正文开关、日志查看和导出。另补 notification_removed 事件，为云端判断过期通知入口提供证据。

旧入口是 Android 系统绑定的 [NotificationListenerService](https://developer.android.com/reference/android/service/notification/NotificationListenerService)，不是对外广播。**不新增能泄露正文的公开广播，不复制旧 DUMP 调试 Provider，不把调试 Provider 当互联网控制接口。**

通知采集保留 title/text/big_text、text_lines、MessagingStyle messages、conversation_title、通知 key、posted_at、group_summary 与会话内 update 标记。监听重连不把现有通知回放成新消息。通知正文受系统和微信设置影响，可能隐藏或截断，不能等同完整聊天记录。

外部消息触发流程：

1. 手机收到 posted/removed → 原始事件入 outbox → 向 Relay 上传 event_id/device_id/local_seq/raw。
2. Relay 持久化再 ACK；重传相同 event_id 不重复触发。
3. 云端 Agent 处理分组摘要、同通知多次更新、短时间合并；notification update 本身不直接等于一条新消息。
4. Agent 按已授权的聊天/触发规则创建任务；需要确认时发 observe/notification.open 命令，检查聊天对象和实际页面。
5. Agent 决定读取、生成回复或执行其他任务，再下发单条动作；手机只返回执行回执。

当前合并版仍用原来的约 8 MiB 有界 JSONL 日志，并非云端可靠 outbox。正式联网前增加 SQLite outbox/ACK、水位及配额；满额时发出 gap 事件，不静默假装完整送达。旧通知日志不自动导入新流，避免重触发历史任务。

## 5. Relay MVP

首个单用户部署可用 Python ASGI 服务＋PostgreSQL＋TLS 反向代理；数据库同时承担事件、命令、设备租约和触发器状态，首版不必引入 Redis。图片可先短期私有磁盘，之后切对象存储。中转不跑视觉模型，无 GPU 需求；2 vCPU/2–4 GiB 可作为一个到少量设备的工程起配建议，容量需以截图频率和实测为准。

手机端先用成熟 Android WebSocket 客户端，例如 OkHttp（依赖版本、许可证和包体在实施时锁定），不自写 WebSocket 协议栈。网络连接与本地截图操作独立，通知与回执优先于大图传输。手机进程被系统杀死时服务器应标离线，不能保证永不掉线。

Android 后台连接需显式用户启动并提供可见状态；Android 14+要求合适的前台服务类型。不能用 dataSync 宣称永久在线：面向 Android 15+ 的该类型有 24 小时内 6 小时时限。类型选择、后台启动和分发方式在连接阶段单独验证，参考 [前台服务类型](https://developer.android.com/develop/background-work/services/fgs/service-types)及[超时限制](https://developer.android.com/develop/background-work/services/fgs/timeout)。通知监听为系统绑定服务，和额外的网络连接服务分开。

## 6. 外部工具与命令契约（设计稿，尚非运行服务）

Agent API 与手机传输共用版本 `monica.executor.v1`。Agent 和设备使用不同凭据，只能访问绑定的设备；手机没有模型 API 密钥职责。Agent API 必须检查设备归属，不以请求体的 device_id 作为授权依据。

| API | 用途 |
|---|---|
| `GET /v1/devices` | 列出本账号设备与在线状态 |
| `GET /v1/devices/{id}/capabilities` | 协议版本、实际可用命令、权限、连接状态 |
| `GET /v1/devices/{id}/events?after={cursor}` | 事件增量，返回不透明 next_cursor 和 gap 状态 |
| `POST /v1/devices/{id}/commands` | 提交一条声明式命令，返回 command_id/accepted |
| `GET /v1/devices/{id}/commands/{command_id}` | 查回执；重用 command_id 查询不重发动作 |
| `POST /v1/devices/{id}/commands/{command_id}/cancel` | 请求取消，不代表回收已发生的点击 |
| `GET /v1/devices/{id}/artifacts/{artifact_id}` | 获取授权帧/图片，设保留期限 |

能力命令拟包括：`session.open/close`、`app.open`、`observe`、`capture`、`tap`、`swipe`、`back`、`input_text`、`notification.open`、`rules.import_candidate/validate/publish/rollback`。控制台上的业务任务、学习推理和 schedule 都不下沉到手机。API 层可以提供云端 schedule/agent task 入口，它们最终仍通过同一命令流执行。

命令示例：

```json
{
  "protocol": "monica.executor.v1",
  "command_id": "a9efe523-1fee-4fb5-a9eb-4f4b9d7b6c3b",
  "device_id": "pixel6",
  "session_id": "c44523c2-3ce0-4210-a57f-c92a506631f5",
  "issued_at_ms": 1795940000000,
  "expires_at_ms": 1795940015000,
  "name": "tap",
  "parameters": {"x": 0.5, "y": 0.4},
  "preconditions": {
    "frame_id": "dfd397dc-1e9b-4980-800b-406b720b948d",
    "frame_sha256": "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
    "foreground_package": "com.tencent.mm",
    "execution_epoch": 12
  }
}
```

示例时间只是格式，发送前必须生成当前时间。协议还需 Schema 限制每种参数；禁止任意 shell、脚本和模型生成表达式。

### 指令可靠性

- 每设备一个控制租约、一个执行队列；新 epoch、锁屏、撤权和本地停止令旧队列失效。
- 带 UI 副作用的命令短 TTL，不把离线积压的旧点击在重连后补执行。到期任务由云端重新获取页面并生成新命令。
- 网络可能至少一次投递。手机先持久化 command_id/内容哈希再提交动作；同 ID/同内容返回已有状态，不同内容拒绝。
- 设备在“已提交 Android 操作、尚未保存完成回执”之间崩溃时，标为 unknown，禁止自动重放；云端重新观察。不能宣称跨 Android 手势和数据库事务的严格 exactly-once。
- 回执区分 accepted、dispatched、executed、failed、expired、cancelled、unknown。executed 只表示原语执行，不表示消息已发送/任务成功。模型完成与业务结果另核验。
- 云端推理耗时可能超过动作帧预算，执行器可按已声明指令重新截图做连续性检查，拒绝变化；不会因为旧帧过期就盲点。输入保留已有草稿及密码框限制。

## 7. 页面学习的新流程

云端 Agent 收到 unknown Observation → 获取来源原图 → 调用 VLM，复用现有 page-proposal-v1 Schema/提示词 → `rules.import_candidate` 引用**手机现存来源帧 ID/SHA**。手机验证身份和允许的规则、自己按原图裁图，不接受 Agent 提交任意路径。候选通过本地标注样本验证后由外部 Agent 请求发布；失败则继续使用原图，不修改阈值来凑通过。

手机原有两个已发布微信规则可直接复用。候选验证是本地确定性工具；验证样本标签与晋升策略由外部工作流管理。新 App 协议能力仍需扩展，现有学习 Schema 只覆盖微信首页和聊天页。

## 8. 定时与电脑离线

定时任务存在云端任务表，保存时区、下一触发点、目标设备、截止时间、重试政策及授权范围。到期触发 Agent worker，先看设备在线/解锁/前台能力，再规划；没有可用 Agent worker 时保持 pending，不由 Relay 编造动作。

手机只做网络重连、传输重试和执行超时，不使用手机日历/AlarmManager 保存业务定时任务。电脑关机验收必须同时证明手机通过公网连接私有云，以及云端 Agent worker 独立运行；仅把 USB reverse 换成服务器地址不足以完成目标。

## 9. 实施顺序和验收

| 阶段 | 内容 | 验收 |
|---|---|---|
| E0 本轮 | 执行器界面/关闭本地 Agent；通知核心合并；保留视觉控制；规划及 Skill 客户端 | 本机不再有任务入口/模型请求；系统通知回调、过滤/正文/暂停、视觉与原生控制回归 |
| E1 网络最小链路 | Relay、设备注册、TLS、主动连接、状态、事件 ACK、单命令 dispatcher | Wi-Fi/移动网络上行通知，外部 API 截图/点击/中文输入，无 USB |
| E2 可靠性 | 账本、租约、过期、取消、断网缓存、图片引用 | 断网/重连不重复点击；晚回执不重发；权限撤销和锁屏报告失败 |
| E3 外部 Agent | 让 Skill 客户端对接真实 Relay；页面学习导入；可选 MCP | 外部 Agent 收通知→观察→决策→单指令→复核；手机没有模型调用 |
| E4 云端常驻与调度 | Agent worker、任务/记忆、云端触发器 | 电脑关机、USB拔除后完成已授权测试；跨夜断线恢复另测 |

仓库 Skill 交付于 `integrations/phone-executor/`，未安装到全局 Codex 配置。客户端按上述 API 设计并做本地假服务契约测试，不代表 Relay 已上线。服务器实施时需要 VPS SSH/部署方式、域名/TLS方式及 Agent worker 的选择；当前不需要用户在聊天里提供密钥。
