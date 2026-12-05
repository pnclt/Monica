# Monica 手机连接 App · 0.8.3

手机端只负责通知采集、本地视觉与执行授权操作；任务规划、模型和调度由外部 Agent 负责。

从控制台添加手机，扫描二维码或粘贴 MONICA2 连接码，再按首页引导开启手机控制、通知访问和中文输入。首页显示连接状态、暂停/恢复、本机授权 App 与真实近期操作；视觉库、原生回归和手动控制入口保留在“高级”。不需要电脑、ADB或手机入站端口。

0.8.2默认网页画面使用既有无障碍截图能力：首次开启手机控制后，日常连接、截图、点击和中文输入无需再次确认。SDK30+按约600ms采样，目标约1–2fps，受命令优先级和实际截图耗时影响；操作开始、停止、失联、租约过期或窗口越界会丢弃迟到回调。不会绕过锁屏、系统安全截图限制或无障碍权限。高级中的MediaProjection保留为用户明确选择的模式，其逐次系统确认仍遵守Android要求。

新增`app.background`与返回操作使用同等新鲜帧前置条件及`ui.control`租约；仅执行一次系统HOME，核验实际默认Launcher前台后才返回`app_backgrounded:true`，不读取桌面画面。已提交但无法核验返回unknown，不自动重试。通知额外提供真实非空`shortcut_id`和MessagingStyle的`messages[].sender_key`；缺失时不虚构会话身份，群成员key不等于群会话ID。

当前支持 RSA3072 Android Keystore 非导出设备密钥、固定服务端 SPKI 身份、RSA-OAEP SHA256/MGF1-SHA256 邀请注册、RS256 REST 请求与响应验签、WebSocket 101 和所有文本帧验签、channel/replay 防护。没有 bearer/token 认证回退。注册回复丢失时，用户使用同一码重试会复用加密保存的注册原始字节与手机密钥；不会自动重试原生操作。

HTTP 是明确的产品传输选择：初始化时必须确认连接码的 HTTP 边界，界面并列显示“RSA身份已验证 · HTTP内容明文”。RSA验证真实性，不加密HTTP内容，也不能防止主动中间人替换HTTP网页代码、登录流量或下载的网页代码。HTTPS继续正常CA和hostname校验，无自动降级。

本机暂停独立持久化并撤销当前会话；云端不能覆盖。恢复要求新的连接、租约和观察，不重放不确定动作。授权App只能缩小控制台授予的范围。现有帧连续性、锁屏/草稿保护、取消/epoch/fence、原语交接、Outbox ACK与跨绑定隔离机制保留。

## 构建与验证

```powershell
python apps\vision-benchmark\prepare.py
python apps\mobile-agent\prepare_vision.py
python apps\mobile-agent\prepare_relay.py
& apps\mobile-agent\test_relay.ps1
& apps\mobile-agent\build.ps1
```

默认输出 `build/outputs/monica-mobile-agent-release.apk`，包名 `com.monica.agent`，versionCode 12 / versionName 0.8.3，不可调试。构建不安装、不卸载或清除手机数据。`-Debug`仅供开发，不用于消费者下载。

签名复用现已安装App的证书与私钥，`prepare_signing.ps1`将原签名身份导入私密 `build/private/product-signing.p12`，使用随机强密码和私密密码文件；证书DER指纹必须与原证书一致才继续。该目录被Git忽略；Windows设置仅当前用户访问。全新环境必须由所有者安全提供既有签名身份，不能通过生成新证书替代。产品消息签名密钥与APK签名完全独立。

依赖固定版本及SHA256；扫码复用ZXing core 3.5.3/Apache-2.0，许可证随包。发布包排除本地开发CA、测试向量和私钥。Host检查包含纯Java安全/停止回归、共享Python RSA/OAEP双向向量与二维码图像roundtrip；这些不能替代Pixel相机和控制实测。

协议：[PRODUCT_AUTH_V2](../../contracts/phone-executor/PRODUCT_AUTH_V2.md)。构建需要JDK11+、Android Platform34/BuildTools34.0.0；完整复用说明见[第三方说明](third_party/README.md)。

---

## 以下为0.5–0.6开发历史（入口/构建方式以以上0.7说明为准）
### 历史：手机执行器通知采集、视觉与原生控制

Android独立APK，包名`com.monica.agent`，API 30+、arm64-v8a。0.6.1阶段：手机作为私有云Agent的执行器，提供默认HTTPS/WSS及明确启用的HTTP/WS测试连接、配对凭据加密、通知Outbox/ACK和带租约的单命令执行；保留截图/手势/输入、OCR/OpenCV、已发布页面规则和确定性规则校验；合并原通知工程的系统通知采集、App名单、正文开关、更新/移除事件与私有日志。

手机不创建本地规划器或页面学习模型线程，ModelClient也拒绝模型请求。主界面移除模型设置、目标输入、任务启动和恢复。首次进入执行器模式清理旧模型配置与旧任务恢复检查点，原始证据与页面规则保留。旧规划代码保留为历史，不参与当前运行。

当前界面支持：私有云配对与连接；通知采集设置；不调用模型的微信当前页识别；冻结样本回放；本地规则验证、发布和回滚；手动原生控制；连接/拔线能力检查。新页面学习推理由外部Agent执行，提案网络导入尚待接入。

私有云Relay连接和手机命令dispatcher已实现。当前支持`app.open`、`capture`、`observe`、`tap`、`swipe`、`back`、`input_text`和`notification.open`（仅当前有效微信通知）；规则导入未实现，也不宣传该能力。Pixel 6 的0.6.1通过显式HTTP/WS连接ECS `/monica`，首版功能闭环已完成：8项声明命令、真实微信通知/入口/OCR观察、重复/冲突/过期/旧帧拒绝、取消/停止恢复及同绑定重启连接后的游标/去重均已实测。此前LAN TLS链路结果独立保留；USB仍连接，不宣称物理拔线公网验收。外部Agent承担规划、模型调用和业务调度，手机不运行本地Agent worker。实际结果见[Relay验收记录](../../docs/phone-executor-relay-validation.md)，完整分工见[执行器迁移方案](../../docs/cloud-agent-phone-executor-plan.md)，调用说明见[Skill](../../integrations/phone-executor/SKILL.md)。

控制使用`AccessibilityService.takeScreenshot`、`dispatchGesture`和用户选择的辅助输入法`InputConnection`，不通过shell、Instrumentation、UiAutomation或电脑服务执行。运行时无手机入站控制端口，不依赖ADB；手机主动连接Relay；HTTPS/WSS为默认，HTTP/WS需每个绑定明确开启测试模式。P0四项原生验证仍不联网。

## 历史：0.2–0.4 Agent任务

以下为升级前的运行方式与验收背景，0.5.0起已停用这些本地Agent入口，0.6.0保持停用。当前执行器操作见上文。

首页配置模型接口，选择App并输入目标，再开始任务。手机按“截图→模型返回JSON动作→复核页面→执行→回执→重新观察”循环，最多12轮、5分钟，可从浮层停止。配置下次任务生效，不改执行代码。

使用非流式Chat Completions兼容接口，支持PNG与可选JSON object模式；密钥用Android Keystore加密保存。请求会把当前任务截图与上下文发给配置的接口。正式地址使用HTTPS；显式允许的本机／内网HTTP仅供调试。

协议、状态和历史证据见[P1运行时说明](../../docs/mobile-agent-runtime.md)。已增加“纯截图／OCR-CV结构化／结构化加本地读取工具”三种模式；未知页、识别失败和本地工具失败可回到原图决策。微信入口与实机对比见[快路径验证](../../docs/pixel6-vision-fast-path-validation.md)。多个App目标与独立网络验收尚未完成。

首页“微信OCR/CV与模型对比”可执行相同只读任务、只识别当前页或回放开发样本。新增“页面学习、验证与发布”：手机请求真实模型提案、原图裁图保存候选，通过独立正负样本验证后显式发布，可回滚。可关闭人工固定模板验证学习规则被实际消费。未知页每任务最多学习一次，仍可走原图动作兜底。停止后可显式恢复原目标，以新截图和新上下文重规划，不重放旧动作。微信首页与聊天页的完整证据见[视觉与控制闭环验收](../../docs/mobile-agent-visual-control-acceptance.md)。

## 构建与安装

使用现有离线Java／Android SDK构建工具。以下准备脚本先下载并核对固定版本的视觉模型/库与OkHttp依赖，后续build不访问网络；依赖和许可见[第三方说明](third_party/README.md)。

```powershell
python apps\vision-benchmark\prepare.py
python apps\mobile-agent\prepare_vision.py
python apps\mobile-agent\prepare_relay.py
& apps\mobile-agent\build.ps1
adb -s 18291FDF6003AG install -r apps\mobile-agent\build\outputs\monica-mobile-agent-debug.apk
```

需要JDK 11+、Android SDK Platform 34和Build Tools 34.0.0。视觉准备脚本校验并复用`vision-benchmark/build/downloads/`中已有AAR、模型和字典；缺少时先按该组件说明准备，不在手机运行时下载。调试APK启用`run-as`便于测后取证，不是生产部署权限方案。

在 App 首页按顺序开启无障碍服务、启用并选择“Monica 中文输入”。这是安装／初始化配置，用户可在系统设置中撤销。普通 App 不具备静默切换任意输入法的权限，运行时没有复制电脑原型的 `ime set` 流程。

## 本机四项验证

首页有两种模式：

- **连接状态验证**：可以在 USB 连接时检查权限与实际操作。通过不代表完成物理拔线验收。
- **拔线后验证**：要求系统 USB 状态已知且断开，无线调试开关为0；运行期间重新接上USB会使验证失败。请实际拔线，在手机上点击此按钮，等结果出现后再接线导出。

验证动作由手机进程顺序完成：截图保存 → 系统手势点击测试按钮，核对事件计数 → 系统手势聚焦编辑框 → 辅助输入法写入中文及emoji，核对输入法读回与页面实际文字 → 系统手势滚动，核对滚动量 → 保存结果。

测试页面的目标位置来自该页面实际布局，验证的是原生控制通道，不代表已经具备视觉目标识别。没有用 `performClick` 或直接给编辑框 `setText` 冒充被测操作。

报告保存于手机私有目录 `files/runs/<UUID>/run.json`，截图与其同目录。报告记录每步的 USB 状态、无线调试状态、动作提交与完成、效果校验、截图哈希，以及实际运行 APK 的 SHA256。

## 真实 App 控制面板

选择目标 App，填写用于验证的文字，点击“打开目标 App 与本机控制面板”。这会建立目标包名范围内的10分钟会话。

可勾选“本次手动会话要求USB断开且无线调试关闭”，启用后在开始与每次操作前核对断线条件；记录模式为`manual_detached`。手动会话关闭记为`closed_unverified`，不会因点击了停止就冒充业务效果通过。

- **截图**：隐藏浮层后使用系统截图 API 保存原图，再恢复面板。
- **点选**：用户在覆盖层上选择位置；覆盖层移除、重新截图后，由控制器注入一次真实点击。
- **上滑**：根据当前截图尺寸提交向上手势。
- **输入**：仅向当前授权 App 的非密码编辑框提交文字；已有草稿拒绝覆盖，提交后读回校验。
- **停止**：撤销会话，屏蔽未完成回调后续动作并移除面板。已经交给系统的短手势不能撤回。

这些操作不依赖控件树定位；仅使用窗口元数据核对前台 App。手势回调“完成”不是业务效果验证，真实 App 中应另看操作后的界面。当前没有一般化的业务后置条件验证器，也没有后台锁屏操作。

## 导出与核对

接线后使用只读导出工具。它不会提交测试动作。

```powershell
python tools\mobile_agent.py list --adb C:\Users\Administrator\AppData\Local\Android\Sdk\platform-tools\adb.exe
python tools\mobile_agent.py export --run latest --adb C:\Users\Administrator\AppData\Local\Android\Sdk\platform-tools\adb.exe
```

默认保存到 `artifacts/mobile-agent/exports/<UUID>/`。核对截图类型、尺寸、SHA256、运行APK与当前构建是否一致，分别报告 `four_abilities_passed` 与 `physical_usb_detached_verified`。连接模式下后者必须为false。

## 复用与边界

两段手势构造代码改编自 MobiAgent，版本和修改见 [third_party/README.md](third_party/README.md)；完整 Apache-2.0 许可证随源码和 APK 保存。输入校验逻辑沿用本仓库原有辅助输入法。没有导入大型上游 App 或假设它的全部权限都可在 Pixel 6 使用。

当前实现偏向明确、可核查的最小原生通道：权限撤销、锁屏、目标App变化、过期帧和停止会话会拒绝后续操作；尚未实现完整生产级任务恢复、所有异常超时、输入法自动切换或全机型适配。后续按 [完整规划](../../docs/mobile-agent-implementation-plan.md)推进。

Pixel 6的四项基础能力已完成实际拔线自测，导出报告与原图核对通过；真实App适配检查目前在USB连接状态完成。实机结果见 [P0验证记录](../../docs/pixel6-native-control-validation.md)，具体通过范围以真实报告为准。


## 0.6.1 relay integration

The phone now contains a user-started outbound relay transport (HTTPS/WSS by default; explicit HTTP/WS test opt-in), encrypted device enrollment credentials, SQLite notification outbox and command ledger, lease/fence/execution-epoch guards, and deterministic native command dispatch. No model or task planner is enabled. Actual supported commands are advertised after the authenticated hello: app.open, capture, observe, tap, swipe, back, input_text and notification.open (WeChat active notification only). Rule import remains outside the advertised capability set until implemented.

Before building, run `python apps/mobile-agent/prepare_relay.py` to fetch/verify pinned network JARs. The offline build then verifies all six dependency hashes. Build output version is 0.6.1 (version code 7). No installation or phone action is performed by the build.

Main screen → 私有云配对与连接. Enter the HTTPS base URL (optionally including a reverse-proxy prefix such as `https://relay.example/monica`, without /v1), a one-use pairing code, local allowed packages, and optional trusted private CA PEM/base64 DER. The code field is masked and cleared after successful pairing. Click 配对设备, then 启动云端连接; the user-visible foreground notification provides 停止连接. Public-CA servers leave the optional CA field empty. Unpairing explicitly clears encrypted credentials and pending outbox/command state after confirmation, retaining historical debug logs.

Runtime has no ADB/inbound endpoint. Local stop invalidates the current scope and reconnects WSS, making the server release the old lease; subsequent actions require a fresh lease/fence/observation. Notifications may continue to be collected independently. Prepared command state is committed before Android submission. Network ambiguity is reported as unknown and does not trigger a retry.

The Android 14+ foreground service uses a declared specialUse subtype for a user-enabled private phone-control/data connection. Distribution policy and non-Pixel background behavior still require separate validation. The optional `app/src/main/assets/relay-dev-ca.pem` is environment-specific public test trust data only and is excluded from source control. A clean clone builds without it: paste the owner-provided trusted CA PEM/base64 DER in the pairing screen (leave empty for a public-CA server), or inject this optional asset before a private debug build. Hostname verification is always enabled; no private key belongs in the APK. The asset is a debug development convenience, not production authentication.

Security regression checks: `& apps/mobile-agent/test_relay.ps1` runs strict JSON/canonicalization checks and deterministic executor/latch checks for stop, queued requests, physical-operation handover and identity binding. These host checks are not Android integration evidence. SQLite schema v2 includes non-destructive v1→v2 migration for cancellation tombstones.

Events produced while unpaired, or disk work from an earlier pairing, stay in the local debug journal and are not later uploaded to a new identity. Unpair resets the transmission epoch/install identity and clears pending transport state; late pairing responses require the original pairing ticket before they can save credentials. ACKs, command reservation and receipt writes also check their captured binding.

Native gesture/input operations keep an independent physical-operation gate until the real callback/readback settles, even if their logical session is stopped. A missing Android gesture callback remains fail-closed; pending commands expire rather than releasing the gate on a timer. Recovery of that exceptional condition requires service/process recovery and a new lease/observation, not re-playing the uncertain action.

TLS teardown and upload cancellation first invalidate the logical generation synchronously, then cancel/close only captured retired clients on a dedicated background cleanup executor. This keeps SSL socket shutdown off Android’s main thread and prevents a delayed cleanup from closing a new connection. Host regression checks include a blocked-close latch to verify immediate logical invalidation and asynchronous cleanup.

The base URL retains a reverse-proxy prefix for enrollment, token, artifact HTTP requests and WSS `/v1/device/connect`. One trailing slash is removed. Prefix segments allow ASCII letters, digits, underscores and hyphens; query/fragment/userinfo, repeated slashes, dot segments and percent-encoded paths are rejected. Configure Nginx to forward `/monica/v1/…` to Relay `/v1/…`, including WebSocket upgrade headers.

### HTTP/WS测试连接（0.6.1）

配对页URL下方新增默认不勾选的“允许 HTTP 测试连接（无传输加密）”。要使用ECS明文测试入口，先解除旧绑定，填写`http://<host>/monica`，明确勾选此项并清空CA字段，再使用新配对码配对、启动连接。HTTP传输包括配对凭据、通知与截图，均不加密；状态页和前台连接通知会标明HTTP测试。HTTP不会自动启用或由HTTPS失败降级。

`allow_insecure_http`作为严格boolean与该绑定一起由Android Keystore加密保存；旧版配置缺省false。解除配对清除该配置以及界面勾选、URL和CA，下一绑定必须重新明确选择。HTTP拒绝非空CA（包括可选开发资产预填的CA）；HTTPS继续正常证书链和hostname校验。`http://host/monica`派生`ws://host/monica/v1/device/connect`，其他`/v1`接口也保留前缀。

调试APK的Manifest允许cleartext以供测试，但Relay URL验证和OkHttp实际请求拦截器都检查当前绑定的显式许可。即使HTTPS绑定误勾测试选项，它的请求也不能降级为HTTP；重定向和自动重试仍关闭。`test_relay.ps1`覆盖HTTP显式许可、CA隔离、HTTP/WS与HTTPS/WSS前缀和拒绝降级。

### 0.6.1 公网真机验收

Pixel 6 经 Wi-Fi 配对 ECS 后在线声明8项能力。独立原生记录 `83bd4853-957c-4d60-9c38-1e6e32f5fc6f` 的 `mode=remote_executor`、`uses_model_network=false`：按钮计数0→1，中文＋emoji读回一致且 `input_verified=true`，滑动位置1056 px；截图下载SHA256与回执一致。重复旧tap ID返回原终态且未再次点击，不同参数409，新过期命令422。详细耗时及负向用例边界见[公网验收章节](../../docs/phone-executor-relay-validation.md#4-pixel-6-ecs-公网真机结果)。

用户从另号发送的指定测试标记经真实微信通知进入ECS，外部Agent匹配1条通知（`gap=false`），用该事件打开微信后OCR读到相同标记；聊天页和返回后的首页均可信识别。capture取消取得`cancelled`终态；本地停止后旧session被拒绝，两者均以新租约capture恢复成功。采样事件总数5包含控制事件，不代表5条微信消息；标记原文、通知key、联系人和私图不公开。

同一绑定停止云连接后API确认为offline，重新启动后online，连接代次3→4；原微信通知在full events中仍仅1次，`gap=false`，重启前cursor和后续next cursor查询tail均0条，新租约capture成功。这是正常断开/重启的正向检查，未模拟丢ACK或公网离线期间新的真实微信消息。

最后由ECS打开执行器首页并capture成功，手机保持在线；验收租约已释放。8种声明命令均已走公网执行。本机开发Relay已停，ADB仅用于UI配置、准备测试页、读取私密证据及自有fixture停止刺激，不执行被测网络操作；USB仍连接，没有通过执行器发送微信消息。长时运行、物理拔线公网、第二台真机、云端worker/调度与页面规则远程导入仍需后续验证或实现。

## 0.8.3 空输入框占位证据

对“可按住转文字”不按字符串全局删除：仅当它是单条OCR输入行，位于实际voice/emoji锚点之间居中、同行add图标高分存在、无OCR发送按钮，且暗色输入区像素确为低对比中性灰字时，才移入`composer.placeholder`并将草稿text置空。亮色或左对齐的同文、存在发送按钮、缺图标或像素证据、其它主题等均保留草稿保护；原生输入前仍独立读回现有内容，不覆盖意外草稿。

`test_composer.ps1 -FixtureRoot <private fixture directory>`读取SHA匹配的真实PNG/原生OCR作占位阳性，测试同文发送按钮、亮色、左对齐、低分add、无像素和包含提示词的草稿阴性。只输出计数，私密聊天图文不进源码或APK。阴性为对抗构造，不能冒称真实已输入同文草稿；后者需手机实机回归。

## 0.8 系统投屏（0.8.2起为高级可选模式）与聊天输入行

高级中的“系统投屏”通过Android系统MediaProjection整屏授权和独立mediaProjection前台服务持续接收ImageReader画面，JPEG目标上限8fps、宽度720px、quality65。此模式与0.8.2默认无障碍截图流区分；默认无需开启它。画面仅在内存编码，不保存为本机截图文件；最新帧替换待发旧帧，控制回执优先，网络拥塞时主动丢帧，实际帧率取决于画面更新、编码/签名和网络。

网页先按普通命令建立租约和capture，再通过已签名WS申请screen_start；手机未授权时报告permission_required。授权后可在原会话重试，不复用系统授权token。same-stream续期只延长未过期expiry，不新建Projection。每次终止/失联、锁屏、暂停、撤销或结束会销毁Projection，需要用户再次系统授权。前台通知和手机均可停止。只支持整屏投屏；捕获区域与native整屏尺寸不一致则拒绝，旋转使用同VirtualDisplay.resize/setSurface，JPEG已是当前方向，不需浏览器二次旋转。

每帧仍通过RS256/current channel验签，JSON至多900KiB。发送前检查已见过的当前租约、fence/expiry、screen.read、App范围、实际前台窗口及系统弹窗/通知栏遮挡；主界面待机授权不发送画面。控制仍走普通capture/tap/swipe/input/back的原有帧、焦点和草稿校验，没有raw输入旁路。

聊天observe新增composer，输入文本与发送按钮均从语音/表情锚点定位的实际输入行OCR提取；发送bounds是原图像素OCR框。add图标被发送按钮替换时，仍需返回/更多/语音/表情四个高置信锚点与几何，再由唯一高置信“发送/Send”OCR框确认；标题继续真实OCR。无内容授权时输入文本redacted，多行草稿仅报告可见输入行，不宣称读到完整草稿。自动回复仍须结合原生input_verified读回、最新frame和标题/会话核验。

新增ScreenStreamCheck覆盖流参数/过期和续期、旋转几何、带padding RGBA与composer真实OCR框、歧义/低置信和隐私处理；实际MediaProjection系统授权、窗口守卫和端到端连续帧需在Pixel实机联调。
### 保守的己方绿色气泡证据

`outgoing_messages`只在真实消息ROI中，按连通绿色背景分组，并同时满足右侧气泡几何、平坦背景、每条OCR至少7/8邻近背景patch一致时返回。输出text来自实际OCR行，bounds为OCR union，附bubble_bounds和采样指标；不按文字内容或单纯x坐标推断方向。当前只对已验证的暗中性聊天背景返回阳性，浅色/壁纸等未验证主题返回未知（空数组）。这只能证明当前画面存在己方绿色气泡，不证明送达或刚刚发送；调用方应比较发送前后的新气泡证据，防止重复旧己发消息。

`test_bubble.ps1 -FixtureRoot <private fixture directory>`使用忽略目录中的真实PNG与SHA匹配的真实OCR，输出仅数量：人工审查的4个绿色气泡、真实灰色入站/姓名/链接与非聊天主页阴性；另有同文灰框和未知主题的对抗检查。私密原图/正文不放入源码或APK，Host检查不能替代新主题/新布局实机认证。

### 显式连接意图与升级恢复

“连接服务”或初始化后明确启动会保存当前绑定的connection_enabled意图；“断开连接”、前台停止和解除绑定清除此意图。MY_PACKAGE_REPLACED与返回主界面只恢复意图为true且仍为同一有效V2绑定的Relay网络连接，不恢复Projection、不生成任务，也不启动模型。旧版没有记录此字段时默认false，第一次升级后需手动连接一次；随后更新可恢复原意图。设备主动停止连接后，不会因为回到首页再次连接。普通服务销毁不会改写用户意图，Android后台启动限制导致恢复延迟时可回首页继续。

### 0.8.1 静止画面的真实帧采样

ImageReader在静止页面可能不再推帧。active stream在守卫通过且真实生产者帧空闲650ms时，重新连接同一VirtualDisplay的全新ImageReader Surface，触发当前合成器输出；不重新创建VirtualDisplay/Projection，不轮询Accessibility截图，也不复用旧JPEG伪造时间。seq跨reader保持递增，capture epoch丢弃旧reader和旧编码回调。动态画面仍限8fps，静止采样目标约1–2fps，实际FPS/age以实机收到的帧测量，不能当成已达到设定FPS。

时间戳来自Image.getTimestamp。FrameClock在System.nanoTime(MONOTONIC)与elapsedRealtimeNanos(BOOTTIME)中选择匹配的时基，不因深睡差把所有新帧判旧；后续严格递增，1500ms以上旧buffer拒绝，captured_at_ms为serverNow减真实生产者age。只记录不含图像/正文的MonicaScreen clock_source/image_age_ms诊断；5秒没有真实新帧则失败终止，而不是把缓存画面更新成“新鲜”。

微信切页与本机 Monica 输入法：窗口快照同时接受目标应用的 active/focused 确认，只允许当前显示、持有目标应用 EditorInfo 和 InputConnection 的本机输入法覆盖。其他应用、其他输入法、非状态栏系统窗与无障碍 overlay 仍立即阻断。应用 root/focus 短暂未知时立即暂停发帧、使旧 epoch 失效，最多等待500ms；确认恢复后更换同一 VirtualDisplay 的 ImageReader Surface，仅发恢复后的真实新帧，持续未知则结束。Host检查覆盖正反窗口快照与500ms上限，微信搜索页仍需 Pixel 6 复验。
