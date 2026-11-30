# 手机执行器与私有云 Relay 联调验收

日期：2026-11-30。协议：`monica.executor.v1`，integration baseline 1。当前状态：**首版功能闭环已完成**：真实微信通知 → ECS 外部 Agent 读取 → 通知入口打开 → OCR 观察与操作回执；8 项手机声明命令均已走公网执行，重复/过期/旧帧拒绝、停止恢复及同一绑定正常重连后的游标/去重检查通过。长时运行、物理拔线公网及第二台真机等边界见第 7 节。此前 LAN/TLS 结果和 443 诊断保留为独立历史记录。

本轮已实现服务端、手机网络执行器和外部 Agent Skill，不再只是规划。开发 Relay 使用真实 PostgreSQL 17.12 和私有网络 HTTPS/WSS，客户端显式信任开发 CA，并继续校验证书与主机名。没有使用 SQLite 代替服务端数据库，也没有将模拟设备回执计为手机操作成功。

## 1. 实际链路与职责

下图为默认 HTTPS/WSS 路径；本次 ECS 的显式 HTTP/WS 配置与明文边界见第 6 节。默认 TLS 行为没有被取消。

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
| Relay | REST/WS(S)、一次性配对、Agent/Device 独立身份、App/能力授权、租约/fence、PostgreSQL 命令与事件、图片访问控制 | 当前一个 ASGI 进程；不执行模型、不通过 ADB 控制手机 |
| Android 执行器 | 用户启动的出站连接、加密凭据、通知 outbox、命令 ledger、OCR/OpenCV、原生截图/手势/输入、停止与失效检查 | 不运行模型或任务规划；权限、解锁与本地 App 范围仍约束执行 |

统一依据为 [v1 契约](../contracts/phone-executor/v1/CONTRACT.md)、[命令 Schema](../contracts/phone-executor/v1/command.schema.json) 和 [协议 Schema](../contracts/phone-executor/v1/protocol.json)。手机实际声明的 `commands` 再与 Agent 授权相交；不能把代码中存在的名称当成在线设备已支持的能力。页面规则网络导入目前未加入手机声明的能力。

## 2. 已完成验证

以下计数是各自测试集的结果，覆盖范围存在交集，不能相加理解为真机用例数量。

| 层级 | 结果 | 覆盖与证据边界 |
|---|---|---|
| Relay 服务端回归 | 14 项通过 | 真实 PostgreSQL 隔离测试 schema；认证/授权、并发租约、重复与过期命令、回执、事件 ACK/游标、图片与权限缩减等。模块内 HTTP/WS 测试不等于真实 TLS 或手机效果 |
| Skill HTTP 客户端 | 23 项通过 | 冻结契约、来源与租约、单次提交、错误脱敏、TLS 校验；覆盖 `/monica` 全部 REST/图片路由、冲突码、显式 HTTP opt-in/默认拒绝、HTTP 与 CA 冲突、拒绝重定向及不重试。前缀 harness 不等于 ECS 实测 |
| Skill 官方校验 | 通过 | `skill-creator` 的 `quick_validate.py` 校验包结构与元数据；不是部署验收 |
| 根目录工具/契约回归 | 25 项通过 | 协议与客户端等跨模块工具检查；不是 25 次 Android 操作 |
| 手机 host 回归 | 通过 | 12 项严格 JSON/规范化、19 项并发/停止/绑定/清理检查；另有根地址、HTTP/WS 与 HTTPS/WSS 前缀保留和 23 种非法端点案例。不是 Android 系统回调实测 |
| 历史视觉回归 | 59 项通过 | 既有视觉组件兼容性检查，不代替本轮真机或公网验证 |
| 真实 TLS 客户端发现 | 通过 | 使用 Skill 客户端与可信开发 CA 请求真实 Relay 的设备和能力接口；设备离线时返回 `online=false`、空命令列表，没有虚构能力 |
| 双模拟设备网络并发 | 通过 | 两个模拟设备连接实际 TLS Relay 与 PostgreSQL，验证独立设备通道、并发及身份隔离；**不是两台真实手机并发** |
| Pixel 6 LAN 视觉与控制 | 通过 | 真实设备经 TLS/WSS 接受指令，截图、fixture 原生操作、微信只读识别及失效/恢复均有回读证据，具体见第 3 节 |
| Pixel 6 ECS 公网功能闭环 | 通过 | 0.6.1 的 8 项声明命令、真实微信通知/入口/OCR、旧帧拒绝、停止恢复及同绑定重启连接后的游标/去重均已实测，见第 4 节 |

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
| 真实新微信通知 → outbox → Relay → Agent 事件读取 | 此 LAN 批次未验收；后续公网实测见第 4 节 |

可核对的初始截图 SHA256：`c5ce7f02f754ed74ac5de638a27596ec2126d649e4d9a1fb2a67d3e322339232`。上述摘要来自已保存的命令回执、原生 fixture 日志和原图哈希，不仅依赖 HTTP 成功状态。

当前验收没有向其他人发送微信消息。Reader/跨身份拒绝另由真实 PostgreSQL 与模拟设备网络用例覆盖。旧版本的拔线测试不代替这次网络链路验收，参见 [P0 原生控制](pixel6-native-control-validation.md)、[OCR/CV 快路径](pixel6-vision-fast-path-validation.md)及[视觉与控制闭环](mobile-agent-visual-control-acceptance.md)。

## 4. Pixel 6 ECS 公网真机结果

2026-11-30 晚用户确认手机已连接 Wi-Fi 后，使用 [fresh bootstrap workflow 46450927620](https://github.com/pnclt/Monica/actions/runs/46450927620) 直接 `workflow_dispatch` 成功生成 HTTP 元数据与 CMS 加密配对交付，随后通过手机 UI 完成公网配对。入口为 HTTP `/monica`，手机明确启用 HTTP 模式；真实设备在线并声明 8 项能力：`app.open`、`capture`、`observe`、`tap`、`swipe`、`back`、`input_text`、`notification.open`。

验收 APK 为 **0.6.1 / code 7**，SHA256 `48bbb0ef65c21eacdd9ad6e7499788914a4d9460fc28b23dd000f2d2ed80c6ee`。独立原生记录 run ID `83bd4853-957c-4d60-9c38-1e6e32f5fc6f`，`mode=remote_executor`、`uses_model_network=false`。截图、原生日志和命令回执留在私密证据中，不公开聊天对象、通知原文或截图。

| 验收项目 | 实际结果 |
|---|---|
| HTTP 配对、WS 在线与能力发现 | 通过；公网真实手机在线，8 项能力可见 |
| `capture/observe` 与认证 PNG 下载 | 14 个不同命令帧的 PNG 均存在，独立复核 SHA256 和 PNG 尺寸与回执一致；别名回执去重后无描述冲突 |
| 真实按钮点击 | 命令 wall 耗时 844 ms，原生 fixture 计数 0→1 |
| 中文＋emoji 输入 | 命令 wall 耗时 969 ms；`Monica 云端执行验证：你好🙂` 读回完全一致，`input_verified=true` |
| 原生滑动 | 命令 wall 耗时 1438 ms；fixture `scroll_y=1056` px |
| 同 ID 重复提交 | 原 tap 请求过期后，再次提交同 ID 返回已保存的 `executed`；独立原生日志和截图仍为点击计数 1，未再次点击 |
| 同 ID 不同参数 | HTTP 409 / `command_conflict` |
| 新的已过期命令 | HTTP 422 / `expired`；负向脚本直接请求服务端以验证拒绝，正式客户端的本地过期检查未放宽 |
| 真实新微信通知上行 | 用户从另号发送后，ECS events 读取到 `com.tencent.mm` 的 `notification_posted`，含指定测试标记；匹配 1 条，`gap=false` |
| 通知入口打开 | 使用该真实事件的 key 提交 `notification.open`，953 ms、`executed`、`effect_verified=true`；没有用 ADB 打开微信 |
| 微信聊天页 observe | 4015 ms，`wechat.chat`、`trustworthy=true`，OCR 含相同指定测试标记 |
| 聊天标题读取 | 本例 OCR 标题与对应微信通知标题一致；不公开标题，不推断其他联系人或布局的准确率 |
| 返回与微信首页 observe | back 1109 ms、`executed`；随后 observe 5453 ms，`wechat.home`、`trustworthy=true` |
| 跨页旧来源帧拒绝 | 聊天页旧帧用于首页 back，875 ms 返回 `failed` / `page_changed`，未执行旧动作 |
| 取消与新租约恢复 | capture 取消终态 `cancelled`；新租约 capture 813 ms 执行成功 |
| 本地停止与新租约恢复 | 旧 session HTTP 409 / `stale_fence`；新租约 capture 797 ms 执行成功 |
| 同一绑定停止/重启云连接 | 停止后 API 确认 offline，重启后 online；连接代次从 3→4 |
| 重启后的事件游标/去重 | full events 中原微信通知 ID 仍仅 1 次，`gap=false`；用重启前 cursor 查询 tail 为 0 条，再用其 next cursor 查询仍为 0 条 |
| 重连后的新租约 | capture 968 ms、`executed` |
| 最后恢复执行器首页 | ECS `app.open com.monica.agent` 672 ms、`effect_verified=true`；随后 capture 829 ms。手机留在执行器首页并在线 |
| 验收控制权释放 | 验收租约已 release，返回 `closed`，不占用后续控制权 |

按交付配置加载私密 token 文件后，直接运行 Skill 的 CLI `devices` / `capabilities` 也返回 Pixel 6 在线及相同 8 项命令；未依赖本机开发 Relay。另由独立只读审计核对上述图片、原生效果和正负回执，未发现证据缺失；审计未重放动作。

首轮真实通知采样返回的事件总数为 5，其中包括 `executor_control_stopped` 等控制事件，**不是 5 条微信消息**。指定测试标记只匹配到 1 条真实微信通知；不公开标记原文、通知 key 或联系人。

重连证据 `reconnect-summary.json` 对应**同一绑定正常断开/重新启动**的正向路径，没有模拟丢 ACK，也没有在此次公网离线期间制造新的真实微信消息。LAN 合成通知离线缓存和服务端 PostgreSQL ACK/去重测试仍按各自证据单独记录。本轮 8 项声明命令均已真实走公网执行，其中微信 `notification.open` 仅用于只读观察，没有发送消息。

本轮 12 次成功 `capture` 的客户端 wall 耗时为 **672–1078 ms**；测量范围为提交命令至取得终态回执，不含随后原图下载或外部模型决策。`observe` 的两次结果另列上表。以上是少量验收样本，不能据此宣称稳定性能基准或模型调用减少。

本机开发 Relay 已停，云端 API 和上述真实手机操作仍正常。被测 capture/tap/swipe/back/input/notification.open 通过 ECS 转发，不经 ADB；ADB 用于 UI 配置、准备 fixture、回读私密证据，以及点击自有 fixture 停止按钮提供本地停止测试刺激，该刺激不是被测网络操作。**USB 仍物理连接，不是拔线验收。**当前没有通过执行器发送微信消息。

## 5. 已修复的跨模块问题

联调中对以下路径补了实现或回归。Android 实测分别以第 3 节 LAN 和第 4 节公网结果为准，不能相互替代剩余用例。

- **历史回执权限缩减**：Agent 的 App 范围缩减后，读取旧观察回执、同 ID 重复提交及取消响应都重新核对原租约 App 的当前授权，避免旧 OCR 内容绕过新范围。真实 PostgreSQL 回归含合成私密 OCR。
- **停止与取消的异步窗口**：命令异步落盘后入队前检查接收代次；取消 ID 持久化，并在回调、出队及执行期间复核；上传工作注册可取消任务，停止后阻止旧队列继续启动。
- **原生操作交接**：逻辑会话停止不代表 Android 已撤回手势。保留独立物理操作门闩，旧原语结算前拒绝下一操作；系统手势回调永久丢失时保持拒绝执行，需要恢复进程/服务并重新观察，不能用超时重放不确定动作。
- **配对绑定隔离**：旧绑定/未配对期间的通知只保留本地日志；传输队列、迟到配对回复、旧 ACK、命令落盘和回执写入按绑定代次校验，解除配对清理旧传输状态。
- **本地数据库升级**：SQLite v2 对 v1 增加取消记录表的迁移，避免升级安装只能靠清数据恢复。
- **TLS 停止清理**：连接池清理移到独立清理线程，避免停止时在主线程关闭 TLS socket 引发崩溃；LAN 真机停止及新租约恢复已复验。

## 6. 开发部署与复验入口

服务端安装、真实 PostgreSQL、TLS、管理员配对/撤销和 Linux VPS 的具体命令见 [Relay README](../services/phone-relay/README.md)。依赖使用锁定文件；管理员生成的配对码、Agent key、DSN 和私钥只写私密配置，不放源码、终端日志或公开附件。本报告不链接本机私密证据目录。

### ECS HTTP/WS 部署与公共入口

用户明确选择本次公网使用 HTTP/WS。[HTTP 部署 workflow 46334675694](https://github.com/pnclt/Monica/actions/runs/46334675694)已成功，源 commit 为 `458e4e4879bd9977ba79468d8b70a6f6651663a7`。公网 `GET /monica/health` 返回 HTTP 200 与正确协议；有效 Agent key 可以读取 devices/capabilities，无凭据和错误 key 均返回 HTTP 401。手机尚未云配对时曾如实显示 `online=false`、`commands=[]`；晚间连网后已成功配对上线，见第 4 节。

服务端部署配置为 `MONICA_PUBLIC_SCHEME=http`；手机勾选允许 HTTP 明文连接；客户端设置 `MONICA_ALLOW_INSECURE_HTTP=1`（或 `--allow-insecure-http`）并清除 CA 配置。[配对交付 workflow 46335116036](https://github.com/pnclt/Monica/actions/runs/46335116036)也已成功，生成 HTTP 元数据与 CMS 加密配对交付；不在报告公开配对明文。

最新[部署 workflow 46337504454](https://github.com/pnclt/Monica/actions/runs/46337504454)成功，已部署源 `185285158fe9edaa21cecd85c5ec5a936f6c4c9b`。真实核对了三镜像的配置摘要、linux/amd64 与 rootfs、PostgreSQL 应用角色、非 root Relay 原生 TLS 和 Nginx HTTP 入口；交付元数据确认 `public_scheme=http`、`tls_mode=plaintext-development`，保留原 CA 和既有 Agent 身份。随后再次通过公网 HTTP 健康与鉴权检查。

此前[部署 workflow 46335522846](https://github.com/pnclt/Monica/actions/runs/46335522846)在整包镜像传输期间达到 25 分钟上限而取消，尚未进入远端配置阶段；原服务保持可用。现已加入基础镜像精确缓存校验，只有 Python/PostgreSQL 两者的摘要、架构、OS 和 rootfs 全部匹配才传普通 Relay-only 归档，异常则回退完整包，最终仍校验三镜像。本轮真实缓存命中：完整归档 187,421,892 bytes，实际传输 53,007,470 bytes，减少约 71.7%；开始传输至远端最终镜像校验约 50 秒。归档仍含 Relay 所需基础层；该单次结果不代表稳定网络吞吐，也不是手机操作耗时。8 项相关本地缓存回归覆盖失配、缺失、大小限制和最终校验竞态；ECS 真实验证覆盖此次命中路径。

电脑上的本地开发 Relay 已关闭，随后公网 HTTP 查询与鉴权仍正常。公网 `/monica/v1/device/connect` 的实际 WS 握手在缺少设备凭据、错误设备凭据、Agent key 错用于设备通道时均返回 HTTP 401。拒绝路径与第 4 节的真实手机 WS 成功分别记录。

本次配置链路为外部 Agent/手机 → **公网 HTTP/WS** → 容器 Nginx `/monica` → **独立可信内部 TLS** → Relay/PostgreSQL 17。HTTP/WS 公网段会明文传输凭据、通知、指令与图片；Nginx 到 Relay 的内部 TLS 不加密公网这一段。HTTPS/WSS 仍是默认值，只有各组件显式启用 HTTP 才接受该例外。

手机已安装 HTTP 适配 APK **0.6.1 / code 7**，读取手机实际 APK 后的 SHA256 与第 4 节构建哈希一致；此版本已完成公网配对及基础操作。第 3 节 LAN 结果仍对应其记录的 0.6.0 APK。

早先一次 UI 配对失败时，Wi-Fi 开关虽开启但系统没有默认网络，`nc` 返回 `Network is unreachable`；这不作为 HTTP 实现失败的证据。晚间用户连接 Wi-Fi 后，云配对与基础操作已经通过，相关网络前置条件已解除。

历史内部测试：[TLS 部署 workflow 46293532114](https://github.com/pnclt/Monica/actions/runs/46293532114)基于 `2eab7fabecae92c4a26edb4fee4b97ed2e654ce2` 成功，在 2 核／2 GB ECS 上验证了 PostgreSQL 17、内部 TLS、私有 CA/SAN、Nginx `/monica` 及 WSS 配置与本机探测；当时的 HTTP 80 前缀阻断属于旧 TLS 模式。[诊断 workflow 46294370046](https://github.com/pnclt/Monica/actions/runs/46294370046)也成功，当时外部 80 可达而 443 超时，未据此确定安全组是原因。**443 不再是本次 HTTP/WS 验收的前置条件**。

| 公共入口验收项 | 当前结果 |
|---|---|
| HTTP 部署与最终镜像验证 | `46337504454` 成功，源 `1852851`；此前整包更新超时另列记录 |
| 公网 `GET /monica/health` | HTTP 200，协议正确 |
| 公网 Agent devices/capabilities 与鉴权 | 有效 key 读取成功；无凭据/错误 key 均 HTTP 401 |
| HTTP 配对元数据与加密交付 | `46335116036` 和晚间 fresh bootstrap `46450927620` 成功；配对内容未公开 |
| 公网 WS 认证拒绝路径 | 缺少/错误设备凭据、Agent key 错用于设备通道均 HTTP 401 |
| `/monica` WS 升级与手机连接 | 通过；真实手机经公网连接，8 项能力可见 |
| 0.6.1 手机显式 HTTP 配置与云配对 | 通过；使用新的配对交付、HTTP 模式和 `/monica` 前缀 |
| 公网截图与 fixture 原生操作 | capture/点击/中文输入/滑动及结果核对通过，见第 4 节 |
| 公网微信观察、取消/停止恢复、真实通知上行 | 已通过，具体回执和效果摘要见第 4 节 |
| 同绑定 WS 重启连接与事件游标/去重 | 通过；代次 3→4，原通知仅 1 次，重启前 cursor 及后续 cursor 的 tail 均为 0 条 |

手机编译、初始化权限与配对界面见 [Android 执行器说明](../apps/mobile-agent/README.md)。运行时使用手机主动连接，无手机入站 HTTP 控制接口。ADB 可用于开发安装/回读证据，不属于在线命令的执行链路。

调用方按 [Skill](../integrations/phone-executor/SKILL.md) 和[完整调用示例](../integrations/phone-executor/references/workflow.md)配置：

```text
MONICA_RELAY_URL=http://your-relay.example.com/monica
MONICA_DEVICE_ID=your-device-id
MONICA_RELAY_AGENT_TOKEN_FILE=/private/agent-key.json
MONICA_ALLOW_INSECURE_HTTP=1
```

以上为本次 HTTP 测试配置示意：必须清除 `MONICA_RELAY_CA_FILE` 和 `--ca-file`，客户端会拒绝 HTTP 与 CA 混用。环境开关只接受精确值 `1`，或在子命令前加 `--allow-insecure-http`；没有显式开启时仍拒绝 HTTP。默认 HTTPS 部署保留证书/主机名校验，可使用可信公共 CA 或显式私有 CA，不能关闭验证来代替选定传输模式。

有部署前缀时不额外添加 `/v1`。文件中保管实际密钥，不把密钥写进命令参数。首次调用先执行 `devices` 和 `capabilities`，再取得目标 App 租约、观察、构建并保存单条命令、提交一次、查询同 ID 回执。续租只能延长仍有效的租约；过期后必须重新取得租约和页面证据。两种传输都不跟随重定向或自动重试有副作用指令。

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

## 7. 尚未验收与后续工作

- 首版功能闭环已通过；公网真实离线新微信消息缓存、丢 ACK 等故障注入仍未实测，不能由同绑定正常重启结果推断。
- 物理拔线后的公网全链路、第二台真实手机并发、Pixel 6 之外的机型、厂商后台限制、长时熄屏/后台/网络切换和重启存活仍待验证。当前锁屏时拒绝 UI 操作；双模拟设备不是双真机。
- 真实新微信通知上行与只读观察已验证；常驻业务触发和长时重复处理策略仍待扩展，既有消息/通知更新不得当成新消息重放。
- 外部 Agent 常驻 worker、模型接入、长期记忆、业务规划和定时任务调度。Relay 与桌面对话本身不提供无人值守业务执行。
- 页面学习提案的网络导入、验证/发布命令；目前未向 Agent 宣称手机已支持。
- 多 ASGI 进程的连接路由、物理图片清理、可配置保留策略/配额与生产运维。当前图片读取到期不等于磁盘文件已自动删除。

完整实施分工见[模块计划](phone-executor-detailed-implementation-plan.md)，安全边界见[鉴权设计](phone-executor-auth-design.md)。后续结论按实际证据更新本报告，不用历史原型或模拟结果替代真机验收。
