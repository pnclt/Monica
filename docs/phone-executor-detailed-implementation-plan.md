# 手机执行器：模块实现方案与并行拆分

日期：2026-11-30。状态：**用户已批准，首轮并行实施完成，进入集成验收**。主Agent统一契约，服务端、手机端和Skill三个子Agent分别实施；实际结果见[首轮验收](phone-executor-relay-validation.md)。

总方向见[架构规划](cloud-agent-phone-executor-plan.md)，鉴权独立详见[鉴权与权限设计](phone-executor-auth-design.md)。0.6.0已实现Relay、设备网络控制与真实API的Skill客户端；云端自主Agent worker和任务调度仍属后续阶段。下文是实施基线及后续拆分，字段/状态与[冻结契约](../contracts/phone-executor/v1/CONTRACT.md)冲突时以契约为准。

0.6.1 增加用户明确选择的 HTTP/WS 测试连接：ECS `/monica` 路由、手机绑定和客户端均需显式配置。默认仍为 HTTPS/WSS；公网 HTTP 段无传输加密，内部代理到 Relay 保留 TLS。当前部署和真机结果见验收记录，不能把下文后续阶段视为已经完成。

## 1. 本轮设计决策

| 项目 | 采用方案 |
|---|---|
| 手机角色 | 采集、确定性感知、规则校验和单条指令执行；没有任务规划或模型调用 |
| Agent入口 | 先REST＋Skill/CLI；远程MCP作为同一服务的后续适配 |
| 手机网络 | 主动连接私有云WSS；截图等大对象走认证HTTPS上传/下载 |
| Relay | Python ASGI服务，模块化单体；PostgreSQL持久化；TLS反向代理；先不引入Redis |
| 鉴权 | 设备配对、Agent/Device独立凭据、grant、撤销、设备租约及手机二次校验 |
| 并发 | 多设备独立并行；每台设备一个UI控制持有者；事件、网络、推理可并行 |
| 交付顺序 | 先冻结契约，再并行开发，随后分层集成；公网控制必须先通过鉴权用例 |

这些是建议采用的实现基线，不把依赖版本或第三方客户端兼容性当成已确定事实。版本、传递依赖、镜像摘要和许可证在各模块实施时锁定。

## 2. 四条并行工作线（总共四个Agent，含主Agent）

| 工作线 | 主要负责 | 文件归属 | 首轮交付 |
|---|---|---|---|
| A：主Agent | 契约、鉴权规范、跨模块集成及验收 | `docs/`、计划中的 `contracts/phone-executor/v1/`、公共验收工具 | Schema/错误码/示例、授权矩阵、集成测试与验收报告 |
| B：服务端Agent | Relay及服务端鉴权实现 | 计划中的 `services/phone-relay/` | REST/WSS、数据库迁移、鉴权、事件/命令/租约/图片服务 |
| C：手机端Agent | 执行器联网和可靠执行 | `apps/mobile-agent/` | 配对/凭据、连接、outbox、dispatcher、ledger、原生适配 |
| D：Agent接入Agent | 工具、调用流程和云端worker适配 | `integrations/phone-executor/`；后续单独的worker目录 | Skill/HTTP客户端对真实API、通知触发编排；第二阶段云端调度 |

A先定义接口最小集合和鉴权约束；B/C/D基于同一契约并行。B实现认证服务，C实现设备认证客户端，D实现Agent认证客户端；鉴权不会变成串行等待的第五条工作线。各线只修改自己归属文件，跨模块变更交由A整合。

允许假设备、假Relay、假模型用于单模块开发，但结果必须标明模拟。集成门槛使用真实PostgreSQL、真实网络连接及Pixel 6；不能拿SQLite或模拟回执替代并发/实机结论。

## 3. 共同契约：先对齐再开工

拟新增Schema：Identity/Capabilities、Command、DeliveryEnvelope、ExecutionReceipt、Observation、NotificationEvent、Artifact、Lease、Grant/Error。规则提案继续复用 `page-proposal-v1`，不再设计另一套视觉规则。

所有对象关联 `account/device/install/connection_generation`、必要时 `principal/job/session/lease`。账号和授权由服务端身份派生，不能从模型输出直接采纳。坐标始终属于原始全屏截图，保留frame ID/SHA/几何/前台包名/时间/来源；图片用artifact引用。

### 命令与状态

保留已设计的 `monica.executor.v1` 命令体：command_id、device_id、session_id、issued/expires、name、parameters、preconditions。UI指令还需由服务端加入当前租约与单调fencing token；不能让Agent任意声明一个更大的fence取得控制权。手机核对可信连接传来的租约证据。

**传输状态与执行状态分开**，避免“发到网络上”被当成“Android已经操作”：

| 维度 | 状态 | 含义 |
|---|---|---|
| delivery_status | queued / sent / acknowledged | Relay入队、发往连接、设备确认收到 |
| execution_status | accepted / prepared / dispatched / executed | 设备接受、持久化准备、提交Android、原语完成 |
| execution_status终态 | failed / expired / cancelled / unknown | 失败、过期、未提交前取消、效果不确定 |

`dispatched`专指Android提交，不用于WSS发送。`executed`不代表业务成功。客户端仍需观察聊天对象、输入内容或发送后页面等业务证据。

错误至少包含：unauthenticated、forbidden、device_offline、lease_conflict、stale_fence、policy_changed、expired、clock_skew、frame_stale、page_changed、wrong_foreground、permission_required、screen_locked、existing_draft、unsupported、effect_unknown。每个错误声明是否可重观察/重试；有副作用的指令不能仅凭HTTP超时自动重做。

## 4. 服务端 Relay 实现

采用模块化单体，初版一个ASGI进程也可通过异步I/O服务多台手机，不为每台设备部署一套服务。首版并行能力来自独立设备通道和调度，不依赖把进程数量加大。

| 模块 | 实现内容 |
|---|---|
| `auth/` | 配对码认领、凭据摘要、短期device token、Agent key、grant、到期/撤销、审计 |
| `devices/` | 设备注册、install身份、连接代次、在线状态、权限/能力快照 |
| `connections/` | WSS握手、协议版本、心跳、旧连接淘汰、消息大小/流量控制 |
| `events/` | 持久化后ACK、按账号/设备cursor读取、缺口标记、重复事件抑制 |
| `commands/` | 入队/出队双重校验、command ID去重、结果查询、取消、过期清理 |
| `leases/` | 每设备排他控制、持有者/任务绑定、续期、公平排队、fencing token |
| `artifacts/` | 上传登记、大小/hash/类型检查、认证下载、保留期限与清理 |
| `audit/` | 身份、授权和控制链路审计，正文/图片与普通日志分离 |

API handler完成鉴权和数据库事务后返回accepted，不在HTTP请求中等待模型或等待整段手机任务。后台dispatcher逐设备送达。API成功提交与实际Android执行有独立状态。

### 数据表

| 表 | 必要字段/约束 |
|---|---|
| `accounts`, `principals` | owner及Agent/worker身份、状态、撤销版本 |
| `credentials`, `enrollment_codes`, `grants` | 摘要、用途、归属、期限、能力/App范围；配对码事务内一次性消费 |
| `devices`, `device_connections` | 账号、安装ID、当前连接代次、能力、last_seen |
| `device_leases` | device唯一行、holder principal/job、lease ID、expiry、单调fence |
| `commands`, `command_receipts` | device+command ID唯一、内容哈希、授权快照、租约、两个状态轴、回执序号 |
| `device_events` | device+event_id唯一，installation+local_seq；服务端cursor及raw payload |
| `artifacts` | account/device/source_frame、hash、长度、存储位置、到期时间 |
| `audit_events` | 身份、命令、授权/租约版本和判定，不写明文凭据 |

租约获取/更新使用设备行的事务锁与唯一约束；fence持久化递增，不能用“先查空闲、再写入”竞态流程。PostgreSQL行锁机制参考[官方文档](https://www.postgresql.org/docs/current/explicit-locking.html)。

初版只有当前进程持有WSS对象；不能随意开多个ASGI worker后继续假设内存字典全局共享。扩展到多进程时，数据库保存连接所属node，dispatcher按所有权取队列；LISTEN/NOTIFY只做唤醒提示，持久命令仍从数据库读取。Redis可后加，不能承担唯一命令真相。

## 5. 手机执行器实现

沿用当前Java工程与原生控制，不因联网重写整个App。新增接口隔离传输与本地执行，便于使用假连接测试；网络客户端选成熟OkHttp实现，先核对当前离线构建脚本、JAR传递依赖和打包方式。

| 类/模块 | 具体职责 |
|---|---|
| `DeviceEnrollment` / `DeviceCredentials` | HTTPS配对、设备token获取、Keystore封装、轮换/解绑、无凭据进入未配对状态 |
| `RelayConnectionService` | 用户启用连接、可见状态、网络变化、WSS/心跳/重连，不做业务规划 |
| `RelayProtocol` | 长度/版本/Schema检查，控制消息与大图上传分离 |
| `EventOutbox` | SQLite持久事件队列、local_seq、ACK水位、批量/重传与gap |
| `CommandLedger` | command ID/hash/状态/回执、崩溃恢复，避免重复操作 |
| `ExecutorSession` | 本地允许范围、租约/fence、execution_epoch、到期/停止/撤权 |
| `CommandDispatcher` | 收取一条声明式命令，校验、调用适配器、返回回执；不决定下一任务 |
| `ObservationAdapter` | PhoneController截图＋VisionWorker识别，输出结构化结果及未知原图引用 |
| `RuleImportAdapter` | 对本机现存来源帧导入外部提案；复用PageRules校验、裁图和规则管理 |

本地SQLite可先用Android自带SQLiteOpenHelper和明确事务；是否迁移Room另作工程决策，不将引入Kotlin/Gradle重构作为首轮联网前提。现有JSONL继续作为调试日志，可靠上行以outbox为准。

### 执行线程

- 系统通知回调只做筛选/有界解析，快速提交outbox；网络与磁盘在独立worker执行。
- UI控制和InputConnection在主线程串行，沿用现有控制器。
- OCR/OpenCV沿用有界串行视觉worker；不能让多个Agent无限并发推理导致手机CPU和内存失控。
- 网络命令先经过鉴权上下文、会话和幂等检查，再投递主线程。停止更新epoch；所有异步回调检查原epoch。
- 不持有每张原图的Bitmap常驻内存；保留受限PNG文件，按来源帧索引和期限清理。

现有PhoneController只有一个scope/record，不能为第二个观察者再次调用arm并覆盖当前控制会话。新增截图适配层统一排队：有UI持有者时在原语间隙取只读快照；无持有者时允许只读捕获scope，但不给动作权限。Reader快照不能直接充当另一个新租约的动作来源帧。

`app.open`只接收grant允许的包名，不接收任意Intent URI。App切换要更新当前scope、使旧来源帧失效，并核对实际前台包；跨App任务由外部Agent逐步编排。将当前单包控制器适配成允许集合内的显式切换，不通过放宽所有前台检查实现。

网络连接的后台运行方式必须按目标Android版本验证，延续[架构规划中的前台服务限制](cloud-agent-phone-executor-plan.md)。不借无障碍服务做无关保活，不宣称永久在线。上线TLS配置关闭明文控制传输；调试例外不进入正式部署配置。

## 6. 通知数据链路

现有四个通知核心类已经合并。下一步将 `EventLog.append` 旁的事件产出接到统一事件仓库，由outbox事务分配seq并保存；调试日志从该已保存事件派生。不能先写日志后写outbox、却没有记录中间失败。

事件格式保留原始通知信息及 `event_id/install_id/local_seq`。重连只补未ACK事件，不把系统当前通知当“新到消息”。如果需要当前通知快照，单独用 `notification_snapshot` 类型，外部Agent不得直接当新消息触发。

Relay存储后ACK，手机只删除已被连续确认的队列区间；出现序号缺口不能仅取最大序号确认。上报正文开关、App白名单和暂停状态作为能力快照；外部grant不能强行开启用户关闭的采集。

手机传输ACK与各Agent消费cursor独立：Relay存好即可ACK，某个Agent离线不影响其他Agent读取。事件API按grant筛选，cursor代表已扫描进度；正常权限过滤不标成数据丢失。超额或保留期清理造成真实缺口时返回明确gap；磁盘写入失败进入storage_error，不能继续报告“完整缓存”。

通知语义归Agent：聚合更新、分组摘要、联系人同名、正文截断等独立判断。微信没有公开稳定消息ID时，用去重窗口与实际聊天观察降低重复，不声称严格恢复全部消息；没有通知不代表没有聊天消息。

## 7. 单台手机可靠执行与多设备并行

单台手机的租约覆盖一段连续操作：观察→模型思考→动作→结果复核。只给每一条点击加互斥锁不够，否则Agent A打开聊天甲后，B切到聊天乙，A会在错误上下文输入。

租约绑定principal和job；Agent持有者续期，设备网络心跳不能替Agent永久续租。超过最长占用片段后在明确检查点释放，排队任务随后重新观察。优先级任务不能在另一任务已经提交发送操作的中间强行接管。

租约过期/换手时先禁止旧会话的新提交，等待当前原语完成或明确返回unknown；控制器忙时新持有者不能跳过该隔离。新租约的首个动作依据必须来自新的观察。旧回调可补记旧命令结果，但不能改变新会话、继续下一步或恢复旧租约。

同设备：通知/状态/上传/外部推理可并行；有UI控制权的任务只有一个。无控制权的Reader只能使用其授权的观察数据，不可拿另一会话的frame绕过租约。不同设备：各自连接、租约、队列、视觉worker和任务上下文，互不阻塞。

| 故障 | 确定的处理 |
|---|---|
| 重复投递同ID同内容 | 返回账本中已有回执，不重复操作 |
| 同ID不同内容 | conflict，审计并拒绝 |
| Relay断网/手机离线 | 保留事件；不排队补执行过期UI动作 |
| 设备重连/进程重启 | 新连接代次与epoch；旧租约失效，旧prepared/dispatched命令标unknown或保留已知终态 |
| 点击已提交、回执丢失 | 查询原command ID；无法证明则unknown，重新观察 |
| 来源帧在云端思考后过期 | 用现有新截图复核/连续性检查；变化则拒绝并返回新的观察依据 |
| 取到新租约但收到旧Agent在途命令 | 手机拒绝旧fence/session，不依赖服务器取消消息一定先到 |
| 本地停止、锁屏、权限撤销 | 禁止后续UI提交；采集是否继续由独立设置决定 |

初版容量目标是证明多个设备有重叠执行时间，而不是总队列串行。建议先用Pixel 6＋两个模拟设备做隔离/并发测试，再加第二台真实手机证明多机控制；模拟设备不能替代跨手机兼容性结论。

## 8. Agent工具与常驻worker

Skill只描述工具使用；客户端只提交和查询命令。D线先把已有 `phone.py` 对接真实API、凭据、租约及artifact，所有HTTP失败明确区分未提交和不确定，禁止自动重做副作用。

Agent编排：事件入任务 → 判定触发范围 → 获取设备控制租约 → observe → 已知页用结构化观察，未知页读图 → 发单指令 → 查回执和复核 → 释放租约。页面学习推理在外部完成，手机负责导入、校验、裁图、样本验证和发布；不把微信多步读取宏重新放回手机。

若使用云端常驻worker，新增独立运行模块和模型适配器，维护 task/checkpoint/message-context。每设备UI任务受租约约束，每账号模型推理有并发预算，其他任务仍可处理通知和推理。任务/记忆状态不能仅存在桌面聊天窗口里。

### 云端定时

`schedules` 保存时区/规则/next_due、target_device、授权grant引用和错过执行策略；`task_occurrences` 用schedule_id+计划触发时刻唯一，防止重复创建同一次任务。到期由数据库事务领取并创建任务，不把旧坐标存在定时表。

设备离线、锁屏或授权过期时进入waiting/expired，按截止时间和用户政策处理；收到通知不自动扩大已有授权。时区测试使用明确的IANA时区，例如Asia/Shanghai，不以服务器默认时区推断用户时间。

电脑关机验收同时要求：Relay在私有云、Agent worker独立运行、手机经网络连接。仅提供Skill、MCP或Relay并不构成常驻Agent。

## 9. API分组与实现优先级

| 优先级 | 接口/能力 | 依赖 |
|---|---|---|
| P0 | enrollment/claim、device/token、Agent凭据与grant管理 | 管理面、凭据/配对表 |
| P0 | devices、capabilities、WSS握手/心跳 | 鉴权、设备注册 |
| P0 | leases.acquire/renew/release | grant、事务锁、fence |
| P0 | commands.submit/get/cancel、observe/capture | 账本、会话、设备通道 |
| P0 | tap/swipe/back/input_text/app.open | 现有原生控制适配、App/帧检查 |
| P0 | events/ACK、artifact上传下载 | outbox、归属检查、配额 |
| P1 | notification.open、rules.import/validate/publish/rollback | 当前通知/来源帧索引、外部提案 |
| P1 | worker任务与通知触发 | 已可用的控制工具及明确授权 |
| P2 | schedules、长期checkpoint、MCP/OAuth适配 | 常驻worker、目标客户端接入确认 |

接口路径和请求字段在A线契约冻结时与现有 `relay-api.md`、客户端统一；本次文档细化不把这些接口标成已实现。

## 10. 可调整的初始限制

| 参数 | 初始建议 | 目的 |
|---|---|---|
| 控制消息上限 | 256 KiB | 有界解析；不承载全量图片 |
| 事件批次 | 最多64条且总量不超过1 MiB | 控制上行内存和ACK粒度 |
| 图片上限 | 32 MiB/张；检查实际PNG尺寸和像素数 | 复用既有截图边界，拒绝伪造大图 |
| 心跳/离线判定 | 约25秒/约75秒未响应 | 初始工程值，后台网络实测后调整 |
| UI指令TTL | 建议15秒，统一上限120秒 | 不重连补点旧坐标 |
| 设备租约 | 90秒，每30秒由持有者续租 | 覆盖模型思考；及时回收失联持有者 |
| 重连退避 | 带抖动、逐步增长，上限约60秒 | 避免多设备一起重连打满服务器 |
| 截图/事件保留 | 由owner设置且有配额；初期只保留验收所需 | 不无限存私人通知和截图 |

这些数值是配置起点，不是性能承诺。控制消息、心跳/取消和事件ACK优先于大图；不能用上传一张大图把停止指令堵在同一个大帧后面。

## 11. 集成阶段与完成标准

1. **契约评审**：鉴权/归属/命令/回执/租约/事件/图片Schema及错误码对齐，示例能互相解析。
2. **并行单模块**：B假设备、C假Relay、D假服务各自通过；模拟结果单列。
3. **真实链路**：真实数据库和Pixel 6，经局域网无USB完成事件→观察→单条操作→回执；这只算联网开发验收。
4. **鉴权与故障**：通过[鉴权用例](phone-executor-auth-design.md)、重复/过期/取消、崩溃不确定、断网ACK与新旧租约竞态。
5. **外部Agent与多设备**：通知触发任务，设备间有并发；同设备无跨聊天串操作；未知页规则导入不越过验证。
6. **私有云独立运行**：手机切移动网络，拔USB、电脑关机；云端worker处理授权消息及定时任务。第二台真实手机和跨夜稳定性另记录。

首轮联网最小交付必须包含鉴权、排他租约、幂等、过期、停止和真实回执，不将这些列为“演示通过后再补”。完整记忆产品、更多手机适配和远程MCP可后置。

每阶段记录源码/版本、连接方式、实际操作、设备/Agent ID、关键时序、回执、失败与限制。`accepted`、假服务通过或模型完成声明均不能替代实机业务结果。

## 12. 开工前仍需用户确定的部署信息

后续实施可先在开发环境完成，不要求现在提供密钥。部署前需确认VPS/域名与接入方式、第一版外部Agent运行时、是否要求从第一轮就电脑关机运行，以及是否有第二台真实手机。未确认的部分保留明确边界，不以桌面Codex自动冒充已部署云端worker。
