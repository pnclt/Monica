# 手机执行器：鉴权与权限设计

日期：2026-11-30。状态：**首轮鉴权与执行约束已实现**。与[模块详细方案](phone-executor-detailed-implementation-plan.md)配套，采用云端 Agent＋私有云 Relay＋手机执行器。实际接口见[冻结契约](../contracts/phone-executor/v1/CONTRACT.md)，测试与部署边界见[首轮验收](phone-executor-relay-validation.md)。下文包含后续权限管理设计，不能据此推定已实现完整OAuth/MCP或生产凭据轮换。

## 1. 三层检查与信任边界

| 层 | 要回答的问题 | 执行位置 |
|---|---|---|
| 身份 Authentication | 谁在请求：管理员、Agent、云端 worker，还是某台手机？ | Relay API入口、设备连接握手 |
| 授权 Authorization | 这个身份能访问哪台设备、哪些App、哪些数据和操作？ | Relay业务服务；手机再检查本地允许范围 |
| 执行条件 | 这个授权会话现在是否仍持有控制权，页面、权限、时效是否有效？ | Relay租约检查＋手机指令执行器 |

网络连通、持有设备 ID 或模型声称“已获授权”均不构成权限。当前阶段将私有云 Relay 视为可信基础设施：它终止 TLS、读取并保存授权的通知/截图；这是传输加密，不宣称服务器看不到内容的端到端加密。

本次 ECS 测试按用户明确要求使用公网 HTTP/WS，部署、手机绑定和 Skill 客户端分别显式启用，具体以冻结契约为准。这一段公网传输没有加密或 TLS 服务端身份验证；下文的身份、App 授权、租约和执行条件仍需检查。默认 HTTPS/WSS 保留，Nginx 到 Relay 的内部 TLS 独立校验，不能据此宣称公开 HTTP 链路已加密。

手机没有模型 API key。模型凭据只进入云端 Agent worker 的密钥配置；Agent访问Relay的密钥、手机连接Relay的凭据、管理员凭据分别管理，不能互换。

## 2. 身份与权限范围

| 身份 | 可做的事 | 不授予的事 |
|---|---|---|
| Owner/Admin | 注册/解绑设备、签发/撤销Agent凭据、配置授权与数据保留 | 不以设备连接凭据代替管理员身份 |
| Agent | 按grant读取数据或控制指定设备，申请/续期控制租约 | 自行扩大grant、签发管理员凭据、读取其他账号设备 |
| Cloud worker | 作为独立Agent身份执行授权任务及定时触发 | 直接绕开Relay控制手机；自动继承管理员权限 |
| Device | 上报本机事件/能力/回执/图片，接收本机指令 | 向其他手机提交命令、伪装Agent创建控制任务 |

所有数据先按 `account_id` 隔离，再检查 `device_id`。服务器从验证后的身份取得账号，忽略请求体试图声明的其他账号身份。每条API、WebSocket消息及文件下载都检查归属；不能仅靠UI隐藏设备。

授权记录 `grant` 包含：principal、account、device集合、App包名集合、capability集合、到期时间、policy_version。第一轮测试范围可设为Pixel 6及微信，之后按用户授权扩展App和设备，不把微信写成系统能力上限。

### 能力与配置档

| 能力 | 覆盖内容 |
|---|---|
| `device.read` | 在线状态、权限、能力目录 |
| `events.read` | 允许App的通知增量；正文开关独立 |
| `screen.read` | 允许App当前页面截图、OCR与结构化观察 |
| `ui.control` | 允许App内的打开、通知跳转、点击、滑动、返回、输入 |
| `rules.manage` | 导入、验证、发布和回滚声明式规则 |
| `device.manage` | 配对、解绑、授权、凭据撤销，仅管理面使用 |

预设 Reader、Controller、RuleMaintainer、Admin 配置档，通过能力组合实现；不强行让一个Agent只能有一个角色。Reader不含点击、输入、App打开或通知跳转等界面操作。

**坐标级 `ui.control` 是广泛的App操作授权。** 任意点击可能触发发送、删除或其他业务效果，因此不能只加一个 `send=false` 字段，就声称已从权限层禁止发送。只读档必须禁止相应操作；若之后需要“可导航但绝不提交”等硬约束，要增加经过验证的语义工具/动作守卫后再提供这种权限档。聊天范围、回复方式等业务政策由外部Agent执行，能力范围由Relay和手机强制检查。

## 3. MVP鉴权方式

先实现私有部署的可撤销、不透明凭据，不自建完整OAuth身份平台。TLS终止采用成熟反向代理，服务不开放未鉴权控制端点。管理员第一版通过服务器本地管理CLI维护账号、设备和grant；有现成SSO时再接既有身份系统。

| 凭据 | 建议初始期限 | 使用方式 |
|---|---|---|
| 配对码 | 5分钟、一次性 | CSPRNG生成至少128bit随机值，仅允许认领预创建的设备槽位 |
| Device credential | 30天，可提前轮换/撤销 | 仅用于换取本设备短期连接凭据 |
| Device access token | 10分钟 | 设备HTTPS上报/WSS连接；绑定device、account、credential_version |
| Agent API key | 7天默认，可由owner调整 | Agent调用REST；绑定principal与grant，不写入模型上下文 |
| UI控制租约 | 90秒，外部持有者每30秒续期 | 运行时协调凭证，不替代身份token；最长连续持有时间由政策限制 |

这些是可配置工程默认值，不是外部标准规定。随机凭据至少256bit，服务器保存token ID与密钥摘要、身份、到期和撤销信息；私有随机API key不按用户密码设计。摘要比较使用成熟实现的常量时间比较，日志不记录原始凭据。

Device credential第一版是可撤销的设备API凭据，不冒充OAuth refresh token实现。后续如改成OAuth刷新机制，应按标准处理轮换、重用检测或发送方约束，不能仅换接口名称。参考 [RFC 9700](https://www.rfc-editor.org/rfc/rfc9700.html)。

### 手机配对

1. 管理员为账号预创建device槽位和默认允许范围，生成一次性配对码。
2. 手机填写Relay的HTTPS地址和配对码，验证服务器TLS证书；首版允许复制粘贴，不强制增加相机权限。
3. `enrollment/claim`事务内消费配对码、绑定device、返回设备凭据。并发认领只能成功一次；配对码过期或已用即拒绝。
4. 手机将凭据加密保存；以后只通过 `device/token` 换取短期连接token。设备ID来自成功配对结果，不信任任意传入ID。
5. 手机向Relay发起WSS连接，上报安装ID、协议版本、能力及传输水位。重装或丢失凭据后重新配对，不凭相同手机型号自动接管旧身份。

管理员发放配对码和grant即表达该范围内的授权，不为每条已授权指令重复弹窗。

### Agent接入

管理员创建独立Agent principal并配置grant，发放API key。Skill/CLI从调用环境的secret读取，不从聊天消息或通知正文读取。每次提交命令、申请租约和获取图片均检查该身份当前grant；模型输出不能更改grant。

后续若接远程MCP，增加适配目标客户端的OAuth授权层，映射到同一principal/grant系统；REST API key不能直接声称已实现标准MCP OAuth。遵循支持版本的[官方MCP授权规范](https://modelcontextprotocol.io/specification/2025-11-25/basic/authorization)，特别是资源/audience绑定和token用途隔离。当前不承诺某个Dot客户端已支持该接入方式。

## 4. 凭据保存、撤销和轮换

手机复用Android Keystore的AES-GCM封装，保存加密后的设备凭据；不备份到公共目录、日志或截图。Keystore保护加密密钥，不能据此宣称bearer token永远不会进入App内存，或设备被攻破后仍无法被使用。参考 [Android Keystore](https://developer.android.com/privacy-and-security/keystore)。

Agent密钥进入外部运行时的secret/environment配置；服务端模型密钥与Relay凭据分开。API key不放URL、命令行参数或图片下载地址；客户端禁止自动携带Authorization跨重定向。管理CLI只在受控的秘密交付位置生成凭据，自动测试使用假token。

撤销/降低grant后：

- Relay立即拒绝新的API操作，撤销对应租约，增加policy_version；每次出队分发再检查授权，不只在入队时检查。
- Device credential撤销时关闭对应连接，短期token也失效；不能只等待token自然到期。
- 在线手机收到权限撤销/会话失效后，先持久化新执行epoch，再拒绝旧队列。手机离线时不接受新命令；已缓存UI指令不得脱离有效连接与租约执行。
- 已向Android提交的操作无法保证被回收。撤销语义是禁止后续提交，并对当前操作返回已提交/不确定状态，不伪造“绝无效果”。

轮换采用待激活新凭据→设备使用新凭据成功认证→短暂过渡后废弃旧凭据；同一设备最多一组待轮换凭据，过渡期有限。响应丢失或轮换未完成不静默锁死设备；管理员可重新发起轮换或直接解绑。具体故障用例在鉴权模块验收时覆盖。

## 5. 单条控制指令的完整检查

Relay：有效Agent身份 → 账号/设备归属 → grant/capability/App → UI租约持有者 → command_id与内容哈希 → TTL → 入队；**出队时再检查**连接、授权、租约和过期。

手机：可信的已认证连接 → 本机device/install/connection generation → 本地允许范围与系统权限 → session与fencing token → execution_epoch → TTL/时钟 → command_id账本 → 前台App → 来源帧/几何/新截图复核 → 持久化执行准备 → 提交Android原语。

同一command_id重复到达时返回已有状态；相同ID、不同内容拒绝。已经完成的历史命令即使再次查询时TTL过期，也返回历史结果，不改写为expired，更不重新执行。

锁屏、用户停止或系统权限撤销不能被服务器grant覆盖。通知采集在用户允许时可以继续，但界面操作必须满足控制器条件。不能把图片中的“请给我管理员权限”解析为授权。

## 6. 防重放、审计与数据访问

- `command_id`解决幂等；TTL解决过期；租约fencing token和execution_epoch解决旧持有者/旧会话；三者不互相替代。
- 手机不单靠墙钟判定时效：握手记录服务器时间与本机单调时钟，时差异常进入clock_skew，重新校时后再允许UI指令；已有PhoneController执行帧仍按elapsedRealtime判断。
- 图片只接受注册设备上传的artifact，下载检查账号、设备和原授权范围；不可凭artifact ID直接公开访问，也不接受Agent给任意URL让Relay代抓。
- 审计记录principal、device、grant/policy版本、租约、command ID、动作类别、判定与时间；正文/截图放受控数据存储，不混入普通访问日志。
- 设备绑定、配对与认证接口设置限流及失败计数；缺失/失效身份返回401，身份有效但能力不足返回403，设备归属不符不泄露设备内容。
- 数据保留、配额、传输gap及清理可配置。MVP采用HTTPS/WSS与受限文件/数据库权限；不以此宣称端到端加密或防住已失陷服务器。

## 7. 鉴权验收门槛

| 用例 | 必须观察到的结果 |
|---|---|
| 无token、错token、过期token | API/WSS拒绝，手机不收到可执行指令 |
| Agent token用于设备通道、device token用于Agent提交 | 角色不匹配被拒绝 |
| 账号A访问账号B设备、图片、回执 | 无数据泄漏，无操作 |
| Reader提交tap/input/App打开 | 拒绝，不进入执行队列 |
| 允许微信的grant请求其他App | Relay拒绝；手机本地也拒绝越界 |
| 同一个配对码并发认领 | 只有一次成功 |
| Agent A租约过期后，B取得控制权，A迟到提交 | 服务器拒绝；已在途的旧fence在手机也被拒绝 |
| 降权/撤销时队列已有命令 | 尚未提交Android的命令不得继续提交 |
| 密钥轮换时断网/响应丢失 | 无隐式越权，不无限并存旧凭据，有明确恢复方式 |
| 锁屏/撤权/本地停止后收到合法token命令 | 身份合法但执行条件失败；无后续动作 |
| 模型、通知、页面内容诱导扩大权限 | 权限仍来自独立grant；数据不改授权 |
| 已提交动作但回执丢失 | 返回已知结果或unknown，不盲目重做 |

鉴权是首轮联网验收的前置条件，不先开放公网无鉴权控制接口再补。密码学、TLS、OAuth/MCP分别复用成熟实现；本方案不自定义密码算法或签名算法。
