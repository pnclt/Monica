# 通用手机 Agent：开源案例与复用选择

核查日期：2026-11-29。目标是手机自主运行 Agent，按需调用模型，尽可能完成用户在手机上可完成的任务。微信只是首个验证场景。

本次依据官方仓库、许可证、部署说明及部分源码进行架构比较，未安装或实测第三方 APK。项目声明、源码观察和本项目建议分别标明；仓库有演示不代表已验证微信效果、锁屏执行或长期稳定性。不使用不同论文中的成功率、模型延迟直接排榜。

实施设计见 [手机端 Agent 实现规划](mobile-agent-implementation-plan.md)。

## 1. 分类标准

“在手机上操作”有三种本质不同的实现，另外还有只提供执行接口的设备桥：

| 类别 | Agent 循环的位置 | 模型推理的位置 | 拔掉电脑后还需要什么 |
|---|---|---|---|
| 手机自主 Agent＋远端模型 | Android App | 模型 API | 手机网络和已授予的设备能力 |
| 远端 Agent＋手机执行器 | PC／自有服务器 | API 或自部署 | 持续可用的远端 Agent；手机网络、权限与重连机制 |
| 手机自主 Agent＋本地模型 | App／手机内运行环境 | 手机 CPU／GPU／NPU | 足够的内存、计算、存储与系统支持 |
| 手机设备桥 | 不负责完整规划 | 由外部调用者决定 | 外部 Agent；桥本身不能代表完整手机助手 |

另一个维度是**感知架构**：语义树、OCR／图像匹配、视觉语言模型，以及这些方式的组合。无障碍服务提供手势和截图，不等于必须依赖控件树。

## 2. 横向比较

下表的“适合参考”是本项目的工程判断，不是第三方实测排名。

| 案例 | 部署与感知路线 | 记忆／学习／调度 | 适合参考或复用 | 主要距离 |
|---|---|---|---|---|
| [Operit Android](https://github.com/AAswordman/Operit) | 真正的 Android Agent；可调用云模型，具有视觉操作与不同权限等级 | 有记忆、工具权限和工作流；相关源码可定位 | 手机 Agent 整体分层、模型接入、工具授权、工作流 | 产品很大，不能整体搬入轻量宿主；不同执行模式所需权限不同 |
| [Android Use](https://github.com/j0taaa/android-use) | 手机内循环，直接调模型 API；语义观察、截图与手势 | 有本地任务／对话历史；官方明确未实现无人值守定时、辅助输入法和进程死亡后自动续做 | 一个较小的手机循环与工具协议参考 | 早期项目；本次树中未发现许可证文件，暂不列为可直接复制源码的依赖 |
| [OpenClaw Android＋Gateway](https://github.com/openclaw/openclaw/blob/main/apps/android/README.md) | Android 为 Gateway 的 companion node；Agent 基础设施在 Gateway 一侧 | Gateway 有持久记忆与自动化机制 | 长期记忆、任务生命周期、设备配对和云端协作 | 不能将官方 Android companion 当成完整的手机自主 Agent |
| [Mobilerun／Droidrun＋Portal](https://github.com/droidrun/mobilerun) | Python 框架与 Kotlin 手机桥分开；语义树、截图、坐标操作，支持反向连接 | Portal 有事件／触发接口；完整规划由框架或远端承担 | 控制器、设备状态、通知事件、连接恢复 | 需要补我们自己的手机内规划和记忆；框架与 Portal 许可证不同 |
| [MobiAgent](https://github.com/IPADS-SAI/MobiAgent) | 同一仓库有 ADB runner、手机 App＋服务端、手机本地推理等多条路径 | AgentRR 经验回放、用户偏好记忆等独立模块 | 规划／决策／定位分离，经验缓存、验证思路 | 必须按运行路径分别评估；研究代码和模型依赖不能直接等同于轻量 Android 库 |
| [Open-AutoGLM](https://github.com/zai-org/Open-AutoGLM) | 主路径是 Python／ADB＋视觉语言模型，也支持远端模型服务 | 重点是 GUI 操作循环；不能默认已覆盖个人长期助手的记忆／调度 | 通用视觉动作协议、中文 App 任务样例 | 主路径仍是外部控制，不能直接替代手机运行时 |
| [AppAgent](https://github.com/TencentQQGYLab/AppAgent) | 电脑／ADB＋视觉模型 | 探索或人类示范生成操作知识，再执行任务 | 首次学习、操作文档、示范数据组织 | 操作知识文档不是 OpenCV 页面规则，不能声称运行时可全部跳过模型 |
| [ClawMate](https://github.com/IPADS-SAI/ClawMate) | 官方发布路径主要针对 HarmonyOS NEXT，结合端侧推理及桌面工具 | 主动感知、用户建模是研究方向 | 主动助手的架构研究 | 平台与 Pixel 6 不同，不作为 Android 的直接替换方案 |

## 3. 优先研究的三个方向

### 3.1 Operit：手机 Agent 的整体结构参考

官方 Android 项目包含本地记忆、工具调用和工作流，可以证明这些机制不必依赖桌面常开。此处关注 Android 版本；README 另提到的 Operit 2 是独立实现，不能把它的跨平台声明混入 Android 版本的验收。[官方说明](https://github.com/AAswordman/Operit/blob/main/README.md)

本次核对的树版本为 `7a39941bad80209973c535046a18195c5da9e647`，选读内容如下：

| 源码 | 观察到的实现 | 对 Monica 的建议 |
|---|---|---|
| [PhoneAgent.kt](https://github.com/AAswordman/Operit/blob/7a39941bad80209973c535046a18195c5da9e647/app/src/main/java/com/ai/assistance/operit/core/tools/agent/PhoneAgent.kt) | 区分主屏与虚拟屏模式；虚拟屏模式检查更高权限及可用性 | 控制器按能力报告支持范围；普通手机主路径不强绑虚拟屏 |
| [ToolPermissionSystem.kt](https://github.com/AAswordman/Operit/blob/7a39941bad80209973c535046a18195c5da9e647/app/src/main/java/com/ai/assistance/operit/ui/permissions/ToolPermissionSystem.kt) | 工具级 ALLOW／ASK／FORBID，权限配置持久化 | 参考工具级授权结构，再增加会话、任务与有效期范围 |
| [MemoryRepository.kt](https://github.com/AAswordman/Operit/blob/7a39941bad80209973c535046a18195c5da9e647/app/src/main/java/com/ai/assistance/operit/data/repository/MemoryRepository.kt) | ObjectBox、记忆关系与嵌入服务等组件 | 第一版使用较小的 Room 数据模型，不为记忆直接引入全部依赖 |
| [WorkflowScheduler.kt](https://github.com/AAswordman/Operit/blob/7a39941bad80209973c535046a18195c5da9e647/app/src/main/java/com/ai/assistance/operit/core/workflow/WorkflowScheduler.kt) | interval、specific_time、简化 cron 都经 WorkManager 调度；周期最少15分钟 | 可参考工作流表达，但精确触发需求另做 Android 调度设计，不能把这个实现当成秒级保证 |

**选择判断：**优先借鉴其分层与接口，再评估单个模块的依赖成本。它是全面参考对象，尚不是已验证适合直接替换整个 Monica 的底座。

### 3.2 Mobilerun Portal：控制器及云端执行器参考

Portal 的 README 与连接文档明确提供本地 HTTP／WebSocket／Provider、反向 WebSocket、截图、输入及通知事件。手机主动建立出站连接，可以处理设备处在 NAT 后方的通信问题；后台进程和 UI 权限仍有独立条件。[Portal 说明](https://github.com/droidrun/mobilerun-portal/blob/49d92110ed9faeaad4c8f65b681c4a3012b1de25/README.md)、[反向连接协议](https://github.com/droidrun/mobilerun-portal/blob/49d92110ed9faeaad4c8f65b681c4a3012b1de25/docs/reverse-connection.md)

已核对树版本：`49d92110ed9faeaad4c8f65b681c4a3012b1de25`。可进一步评估的源码路径：

- `service/AccessibilityScreenshotApi30.kt`：无障碍截图适配。
- `service/GestureController.kt`：手势控制。
- `service/MobilerunAccessibilityService.kt`：服务生命周期和设备操作整合。
- `core/AccessibilityRootResolver.kt`、`AccessibilityTraversalGuard.kt`：可选语义观察的边界处理。
- `keepalive/KeepAliveController.kt`、`triggers/TriggerScheduler.kt`：生命周期、触发器研究入口。

这些路径已通过仓库树确认；未对全部实现做逐行审计。复制前需要模块级评估，不默认搬入端口监听、安装器、短信或屏幕流功能。

**选择判断：**如果未来支持“云端 Agent＋手机执行器”，它比自行发明一套远程控制协议更值得优先研究。手机自主路线则主要参考其控制层。

### 3.3 MobiAgent／AgentRR：感知、定位和经验复用参考

该项目不能简单归成“模型在手机上”。已核对版本 `4ee794021bb34a8de4d00c52ca8fa6f0065a45ff`：

| 路径 | 实际含义 |
|---|---|
| [app/README.md](https://github.com/IPADS-SAI/MobiAgent/blob/4ee794021bb34a8de4d00c52ca8fa6f0065a45ff/app/README.md) | 手机通过无障碍执行，配置模型／Agent 服务地址 |
| [deployment/README.md](https://github.com/IPADS-SAI/MobiAgent/blob/4ee794021bb34a8de4d00c52ca8fa6f0065a45ff/deployment/README.md) | 服务端可分别部署 planner、decider、grounder 等模型服务 |
| [phone_runner/README.md](https://github.com/IPADS-SAI/MobiAgent/blob/4ee794021bb34a8de4d00c52ca8fa6f0065a45ff/phone_runner/README.md) | 另有 Termux＋本地量化模型路径；官方建议较新高通平台及至少12GB RAM，不直接套用到 Pixel 6 |
| [agent_rr/agent/agent.py](https://github.com/IPADS-SAI/MobiAgent/blob/4ee794021bb34a8de4d00c52ca8fa6f0065a45ff/agent_rr/agent/agent.py) | 示例区分完整决策与 reasoning 回放；点击定位仍可能请求 grounder，因此“缓存命中”不必然等于完全不调用模型 |
| [profile-mem/README_zh.md](https://github.com/IPADS-SAI/MobiAgent/blob/4ee794021bb34a8de4d00c52ca8fa6f0065a45ff/profile-mem/README_zh.md) | 所述用户资料工具使用 Mem0＋Milvus，并依赖嵌入与 LLM 配置；不等于 Android 本地轻量数据库 |

[AgentRR 依赖](https://github.com/IPADS-SAI/MobiAgent/blob/4ee794021bb34a8de4d00c52ca8fa6f0065a45ff/agent_rr/requirements-agentrr.txt)包含 Torch、Transformers、Sentence Transformers、PaddleOCR 等。本项目优先借鉴“任务检索→经验回放→失败回到决策”的思想，不把整套 Python／模型链搬进 APK。

端侧推理说明仍包含 uiautomator2 等操作依赖；“模型跑在手机上”本身不足以证明免设备权限初始化、免ADB依赖和后台恢复已经全部解决。

**与我们此前方案的关系：**AgentRR 更偏任务／动作经验复用；我们还需要页面规则的裁图、锚点关系、区域 OCR、负例拒识与候选晋升。两者可以组合，但不能将其称为已经完整实现“VLM学页面规则＋OpenCV/OCR快识别＋VLM兜底”的现成轻量方案。

## 4. 长期记忆与其他案例的取舍

OpenClaw 的官方记忆文档把持久记忆保存在工作区文件，而非模型内部状态；自动化由 Gateway 调度。适合借鉴“用户资料、长期事实、阶段记录分开保存”和任务恢复，Android companion 并不自动把这些责任迁到手机。[记忆设计](https://github.com/openclaw/openclaw/blob/main/docs/concepts/memory.md)、[自动化](https://github.com/openclaw/openclaw/blob/main/docs/automation/cron-jobs.md)

Android Use 的 README 和 `AgentCore.kt` 可作为小型本地循环的阅读样本：配置模型、组织工具、返回结果。这里的本地任务历史不能直接当作完整长期记忆。所核对树 `0039c6c774b818cc4f8892f24a3a5733868d45ed` 未发现 LICENSE；在权利不明确前只作架构阅读，不复制代码。[README](https://github.com/j0taaa/android-use/blob/0039c6c774b818cc4f8892f24a3a5733868d45ed/README.md)、[AgentCore.kt](https://github.com/j0taaa/android-use/blob/0039c6c774b818cc4f8892f24a3a5733868d45ed/app/src/main/java/dev/androiduse/app/AgentCore.kt)

AppAgent 的探索与人类示范生成供后续执行参考的操作说明。它支持“先学再做”的思路，但知识说明与可在本地直接执行的视觉规则／技能是不同制品。[官方说明](https://github.com/TencentQQGYLab/AppAgent/blob/main/README.md)

Open-AutoGLM 适合成为可替换的视觉动作模型路线；其主 README 明确以 ADB 驱动设备，因此采用模型／协议与采用整套主机执行框架是两件事。[官方说明](https://github.com/zai-org/Open-AutoGLM/blob/main/README.md)

ClawMate 的官方前提包含 HarmonyOS NEXT，端侧推理与桌面工具的组合值得研究，但不作为已验证的原生 Android 实现。[平台和部署说明](https://github.com/IPADS-SAI/ClawMate/blob/d2449cf666ddd330b3ce4fdfe474b2d1e643aa8d/README.en.md)

## 5. 许可证与引入方式

下表记录本次看到的许可证文件；不据此自动承诺不同组件、依赖、模型权重的组合条件完全相同。实际引入时锁定版本、保存原声明与修改记录。

| 组件 | 本次核对 | 拟采用方式 |
|---|---|---|
| Operit Android | [LGPL 第3版文本](https://github.com/AAswordman/Operit/blob/7a39941bad80209973c535046a18195c5da9e647/LICENSE) | 模块级研究和依赖审计后再决定迁入 |
| Mobilerun 框架 | [MIT](https://github.com/droidrun/mobilerun/blob/main/LICENSE) | 框架协议／评测参考 |
| Mobilerun Portal | [AGPL 第3版及 later 声明](https://github.com/droidrun/mobilerun-portal/blob/49d92110ed9faeaad4c8f65b681c4a3012b1de25/LICENSE) | 独立评估控制模块，不能沿用框架 MIT 标签 |
| MobiAgent | [Apache-2.0](https://github.com/IPADS-SAI/MobiAgent/blob/4ee794021bb34a8de4d00c52ca8fa6f0065a45ff/LICENSE) | 经验结构、样例与评测方法参考；模型另查 |
| OpenClaw | [MIT](https://github.com/openclaw/openclaw/blob/main/LICENSE) | 记忆、任务与设备协作结构参考 |
| Open-AutoGLM | [Apache-2.0](https://github.com/zai-org/Open-AutoGLM/blob/main/LICENSE) | 动作协议与模型适配参考；权重另查 |
| AppAgent | [MIT](https://github.com/TencentQQGYLab/AppAgent/blob/main/assets/license.txt) | 学习与示范流程参考 |
| Android Use | 所核对树未发现许可证文件 | 暂不复制源码 |

## 6. 本项目的选择

优先级：**Operit 的运行时分层 → Portal 的控制器与生命周期 → MobiAgent 的经验复用 → OpenClaw 的持久记忆和任务机制。** 维持我们自己的小型 Android 核心与稳定契约，已有视觉基线继续沿用。

直接沿用本仓库的通知接收、OpenCV／OCR 模型资产、页面规则协议与已验证样本。Android Runtime、通用控制器、可恢复任务、手机调度及记忆检索需实现或移植。新模块的许可和依赖未核对前，不声称“可直接复制某个完整项目”。

候选落地评估只测两项，避免先安装多个大平台：一是 Operit 主屏动作与模块依赖能否满足我们的分层；二是 Portal 截图／手势／输入是否比自建通道更稳定。两者均需在用户授权的 Pixel 6 上脱离电脑测试，不能用仓库演示代替结论。
