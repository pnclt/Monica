# 手机执行器与私有云 Relay 联调验收

日期：2026-11-30。协议：`monica.executor.v1`，integration baseline 1。当前状态：**Pixel 6 的 LAN 视觉与控制链路已通过，ECS `/monica` 部署进行中**。真实新微信通知、长时后台和公网链路仍待验收。

本轮已实现服务端、手机网络执行器和外部 Agent Skill，不再只是规划。开发 Relay 使用真实 PostgreSQL 17.12 和私有网络 HTTPS/WSS，客户端显式信任开发 CA，并继续校验证书与主机名。没有使用 SQLite 代替服务端数据库，也没有将模拟设备回执计为手机操作成功。

## 1. 实际链路与职责

```mermaid
flowchart LR
    A[外部 Agent：模型、规划、记忆、调度] -->|HTTPS：事件读取、租约、单条命令| R[私有云 Relay：鉴权、队列、回执、图片]
    P[Android 执行器：通知、OCR/CV、原生控制] -->|主动建立 HTTPS/WSS| R
    R -->|已鉴权的 WSS 命令| P
    P -->|事件、原图、执行回执| R
    R -->|观察结果与命令状态| A
```

| 部分 | 本轮实现 | 运行边界 |
|---|---|---|
| 外部 Agent 接入 | Skill、标准库 HTTP 客户端、能力发现、事件游标、租约、命令构建/等待/取消、认证图片下载 | 模型、规划及业务调度由调用方负责；本轮不提供常驻 Agent worker |
| Relay | REST/WSS、一次性配对、Agent/Device 独立身份、App/能力授权、租约/fence、PostgreSQL 命令与事件、图片访问控制 | 当前一个 ASGI 进程；不执行模型、不通过 ADB 控制手机 |
| Android 执行器 | 用户启动的出站连接、加密凭据、通知 outbox、命令 ledger、OCR/OpenCV、原生截图/手势/输入、停止与失效检查 | 不运行模型或任务规划；权限、解锁与本地 App 范围仍约束执行 |

统一依据为 [v1 契约](../contracts/phone-executor/v1/CONTRACT.md)、[命令 Schema](../contracts/phone-executor/v1/command.schema.json) 和 [协议 Schema](../contracts/phone-executor/v1/protocol.json)。手机实际声明的 `commands` 再与 Agent 授权相交；不能把代码中存在的名称当成在线设备已支持的能力。页面规则网络导入目前未加入手机声明的能力。

## 2. 已完成验证

以下计数是各自测试集的结果，覆盖范围存在交集，不能相加理解为真机用例数量。

| 层级 | 结果 | 覆盖与证据边界 |
|---|---|---|
| Relay 服务端回归 | 14 项通过 | 真实 PostgreSQL 隔离测试 schema；认证/授权、并发租约、重复与过期命令、回执、事件 ACK/游标、图片与权限缩减等。模块内 HTTP/WS 测试不等于真实 TLS 或手机效果 |
| Skill HTTP 客户端 | 20 项通过 | 冻结契约、观察来源与租约、严格 JSON、单次提交、仅 GET 等待、错误脱敏、身份/CA/主机名校验；覆盖 `/monica` 前缀的全部 REST/图片路由、拒绝重定向及冲突错误码保留。前缀 harness 不等于 ECS 实测 |
| Skill 官方校验 | 通过 | `skill-creator` 的 `quick_validate.py` 校验包结构与元数据；不是部署验收 |
| 根目录工具/契约回归 | 25 项通过 | 协议与客户端等跨模块工具检查；不是 25 次 Android 操作 |
| 手机 host 回归 | 通过 | 12 项严格 JSON/规范化、19 项并发/停止/绑定/清理检查；另有根地址、HTTP/WSS 前缀保留和 14 种非法地址拒绝检查。不是 Android 系统回调实测 |
| 历史视觉回归 | 59 项通过 | 既有视觉组件兼容性检查，不代替本轮真机或公网验证 |
| 真实 TLS 客户端发现 | 通过 | 使用 Skill 客户端与可信开发 CA 请求真实 Relay 的设备和能力接口；设备离线时返回 `online=false`、空命令列表，没有虚构能力 |
| 双模拟设备网络并发 | 通过 | 两个模拟设备连接实际 TLS Relay 与 PostgreSQL，验证独立设备通道、并发及身份隔离；**不是两台真实手机并发** |
| Pixel 6 LAN 视觉与控制 | 通过 | 真实设备经 TLS/WSS 接受指令，截图、fixture 原生操作、微信只读识别及失效/恢复均有回读证据，具体见第 3 节 |

开发网络的手机到 Relay TCP 连通检查已成功，约 141 ms；这个单次结果不是 HTTPS 请求、OCR、原生操作或端到端任务耗时。当前没有据此宣称模型调用次数减少或总体性能提升。

## 3. Pixel 6 LAN 实机结果

验收 APK：0.6.0，SHA256 `9ced009de05b00470197eb31abe230085ca3b37d08b2ed88e32c86b5b149d1cc`。原生执行记录 `native-run.json` 的 run ID 为 `ef787338-c3cf-44d5-8d39-be7018e85691`。记录与截图保留在本机私密证据中，本报告只列非私密统计，不公开微信原文、聊天对象或截图。

命令实际经过 **LAN HTTPS/WSS**。ADB 仅用于安装、权限初始化、准备测试页、提供停止测试刺激及读取证据；没有使用 ADB 执行被测网络点击/滑动/输入。**USB 全程仍物理连接，本轮不能称为拔线验收。**

| 验收项目 | 当前记录 |
|---|---|
| HTTPS/WSS 配对、在线与能力发现 | 通过；使用真实设备声明的能力 |
| `app.open`、`capture/observe` 与认证图片下载 | 通过；下载的 1080×2400 PNG 与回执 SHA256 一致。独立复核 initial、clean-initial、两份恢复截图及微信两页共 6 份 PNG，均匹配 |
| 自有测试页原生点击/输入/滑动 | 点击计数 1；中文＋emoji 输入读回与命令一致，`input_verified=true`；滚动位置 1056 px |
| 重复、冲突和过期命令 | 已执行命令在原请求过期后用同 ID 再提交，仍返回 `executed`，未重复点击；同 ID 不同内容 HTTP 409；新的已过期命令 HTTP 422 |
| 旧截图拒绝 | 页面变化后旧来源帧被拒绝，错误 `page_changed` |
| 取消与恢复 | 取消后取得新租约，重新 capture 执行成功 |
| 本地停止与恢复 | 停止后旧 session 请求 HTTP 409 / `stale_fence`；新租约 capture 执行成功。此前 TLS 连接池主线程清理崩溃已修复 |
| 微信聊天页/首页只读识别 | 分别返回 `wechat.chat` / `wechat.home`，均 `trustworthy=true`；返回首页后重新观察确认 |
| 通知离线缓存与重连去重 | Android shell 产生的合成通知在断线时缓存，重连后该标记事件从 0 增为 1，`gap=false`；不是新微信真人通知 |
| 真实新微信通知 → outbox → Relay → Agent 事件读取 | **未验收** |

可核对的初始截图 SHA256：`c5ce7f02f754ed74ac5de638a27596ec2126d649e4d9a1fb2a67d3e322339232`。上述摘要来自已保存的命令回执、原生 fixture 日志和原图哈希，不仅依赖 HTTP 成功状态。

当前验收没有向其他人发送微信消息。Reader/跨身份拒绝另由真实 PostgreSQL 与模拟设备网络用例覆盖。旧版本的拔线测试不代替这次网络链路验收，参见 [P0 原生控制](pixel6-native-control-validation.md)、[OCR/CV 快路径](pixel6-vision-fast-path-validation.md)及[视觉与控制闭环](mobile-agent-visual-control-acceptance.md)。

## 4. 已修复的跨模块问题

联调中对以下路径补了实现或回归。这里记录修复范围，Android 系统上的最终效果仍以第 3 节为准。

- **历史回执权限缩减**：Agent 的 App 范围缩减后，读取旧观察回执、同 ID 重复提交及取消响应都重新核对原租约 App 的当前授权，避免旧 OCR 内容绕过新范围。真实 PostgreSQL 回归含合成私密 OCR。
- **停止与取消的异步窗口**：命令异步落盘后入队前检查接收代次；取消 ID 持久化，并在回调、出队及执行期间复核；上传工作注册可取消任务，停止后阻止旧队列继续启动。
- **原生操作交接**：逻辑会话停止不代表 Android 已撤回手势。保留独立物理操作门闩，旧原语结算前拒绝下一操作；系统手势回调永久丢失时保持拒绝执行，需要恢复进程/服务并重新观察，不能用超时重放不确定动作。
- **配对绑定隔离**：旧绑定/未配对期间的通知只保留本地日志；传输队列、迟到配对回复、旧 ACK、命令落盘和回执写入按绑定代次校验，解除配对清理旧传输状态。
- **本地数据库升级**：SQLite v2 对 v1 增加取消记录表的迁移，避免升级安装只能靠清数据恢复。
- **TLS 停止清理**：连接池清理移到独立清理线程，避免停止时在主线程关闭 TLS socket 引发崩溃；LAN 真机停止及新租约恢复已复验。

## 5. 开发部署与复验入口

服务端安装、真实 PostgreSQL、TLS、管理员配对/撤销和 Linux VPS 的具体命令见 [Relay README](../services/phone-relay/README.md)。依赖使用锁定文件；管理员生成的配对码、Agent key、DSN 和私钥只写私密配置，不放源码、终端日志或公开附件。本报告不链接本机私密证据目录。

ECS 部署已获授权并正在实施：已检查 2 核／2 GB 机器上的现有 Docker 与 80/443 服务，正在核对容器 Nginx，将 Relay 接入 `/monica`。这是部署进度，尚不是公网链路验收结果；后续由主集成 Agent 更新。

手机编译、初始化权限与 0.6.0 配对界面见 [Android 执行器说明](../apps/mobile-agent/README.md#060-relay-integration)。运行时使用手机主动连接，无手机入站 HTTP 控制接口。ADB 可用于开发安装/回读证据，不属于在线命令的执行链路。

调用方按 [Skill](../integrations/phone-executor/SKILL.md) 和[完整调用示例](../integrations/phone-executor/references/workflow.md)配置：

```text
MONICA_RELAY_URL=https://your-relay.example.com/monica
MONICA_DEVICE_ID=your-device-id
MONICA_RELAY_AGENT_TOKEN_FILE=/private/agent-key.json
MONICA_RELAY_CA_FILE=/private/owner-ca.pem
```

这些是环境配置示意；无反向代理前缀时使用 HTTPS 根地址，有前缀时不额外添加 `/v1`。文件中保管实际密钥，不把密钥写进命令参数。使用公网可信 CA 时可省略 `MONICA_RELAY_CA_FILE`，不得关闭证书或主机名验证。首次调用先执行 `devices` 和 `capabilities`，再取得目标 App 租约、观察、构建并保存单条命令、提交一次、查询同 ID 回执。续租只能延长仍有效的租约；过期后必须重新取得租约和页面证据。

可重复的模块检查入口：

```text
python -m unittest discover -s services/phone-relay/tests -v
python -m unittest discover -s integrations/phone-executor/tests -p test_client.py
```

服务端测试须先按其 README 配置真实 PostgreSQL，使用专门生成的测试 schema。手机 host 检查从 PowerShell 运行：

```powershell
& apps/mobile-agent/test_relay.ps1
```

`accepted` 只表示接受入队；`dispatched` 表示已交给 Android；`executed` 是执行回执，业务结果还需新观察验证。网络超时、断线或 `unknown` 后保留原 command ID 查询状态，不补发同一点击，也不恢复旧坐标队列。

## 6. 尚未验收与后续工作

- ECS `/monica` 部署和公网验收进行中；仍需核对容器 Nginx 转发、证书、鉴权及手机跨网络链路，不能以 LAN 结果替代。
- Pixel 6 之外的机型、厂商后台限制、长时熄屏/后台/网络切换和重启存活。当前锁屏时拒绝 UI 操作。
- 真实新微信通知的完整传输和业务触发；既有消息/通知更新不得当成新消息重放。
- 外部 Agent 常驻 worker、模型接入、长期记忆、业务规划和定时任务调度。Relay 与桌面对话本身不提供无人值守业务执行。
- 页面学习提案的网络导入、验证/发布命令；目前未向 Agent 宣称手机已支持。
- 多 ASGI 进程的连接路由、物理图片清理、可配置保留策略/配额与生产运维。当前图片读取到期不等于磁盘文件已自动删除。

完整实施分工见[模块计划](phone-executor-detailed-implementation-plan.md)，安全边界见[鉴权设计](phone-executor-auth-design.md)。后续结论按实际证据更新本报告，不用历史原型或模拟结果替代真机验收。
