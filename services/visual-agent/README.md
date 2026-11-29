# 页面学习核心与本机会话测试接口

当前提供页面学习的库接口和 CLI：构造带原图身份的请求与提示词，导入外部 JSON，验证规则，从原图裁出模板，保存 SQLite 候选版本。另外已提供 [本机会话测试服务](../../docs/local-session-test-service.md)，通过已登录的 Codex CLI 处理多轮文字和 PNG，保持独立 session。页面学习核心仍可离线使用，自动模型提案适配器尚未接入。后续执行顺序见 [实施计划](../../docs/visual-agent-implementation-plan.md)。

**会话联调入口。** 当前接口为 `http://127.0.0.1:8765`；`session-start` 后台启动，`session-create` 创建会话，`session-send --session ID --text '内容' --wait` 发送并等待，`--image PNG` 附图，`session-history ID` 查询历史，`session-stop` 空闲停止。命令均使用下方独立解释器执行 `-m monica_visual`。完整命令、HTTP 协议、鉴权与故障处理见 [接口说明](../../docs/local-session-test-service.md)。这是本机接口加现有 Codex 模型服务，没有部署本地模型权重，与当前开发聊天分别保存上下文。

**可配置模型接口。** 新业务使用 `POST /v1/chat/completions`：OpenAI SDK 可直接传入完整 `messages`，文字/PNG、非流式及 JSON object 输出已验证。异步 session 也使用同一个配置后端，从本地历史重建完整 messages，不再依赖 Codex 私有会话续接。通过 `model-config.json` 可切换到兼容模型 API，或让 SDK 直接更改 `base_url`、`api_key`、`model`。完整配置及明确的兼容子集见 [模型 API 说明](../../docs/model-api-compatibility.md)。

**运行过程与手机闭环。** 打开 `http://127.0.0.1:8765/` 查看完整输入、模型回复、状态、耗时和任务执行步骤，见 [调用查看页](../../docs/call-inspector.md)。`assistant-start/status/stop` 管理微信通知助手，见 [运行说明及验收清单](../../docs/wechat-assistant-runtime.md)。它复用统一模型接口及视觉组件，不等于已完成自动模板学习、候选晋升或通用 App 操作。

**已经实现。** 学习请求绑定 `request_id`、`frame_id`、PNG SHA256 和原图尺寸。提案符合 [JSON Schema](monica_visual/schemas/page-proposal-v1.json)，并经过坐标、角色、引用、源图几何关系、动态区域重叠和裁片内容检查后才可保存。相同请求/提案重复导入返回同一候选；同环境和变体的新请求增加版本。所有版本均为 `candidate`，独立页面验证状态为 `pending`。

**接口结构。** `PageLearningModel.propose(request, image_png)` 接收请求及已核验的原始 PNG bytes，返回 `ModelReply`。当前可用适配器为 `FileProposalModel`，从文件读取模型响应或人工合成提案。以后接具体 API 时实现这个接口，不改动提案校验和存储链路。会话服务已实现模型调用限时、日志与用量记录；它尚未自动调用此学习接口，页面学习的格式重试、费用策略和候选首次学习验证仍属 M2。

**规则结构。** `page_kind` 限定为 `wechat.home`、`wechat.chat`；`variant` 分别记录主题、键盘状态和输入模式。聊天候选必须包含 back/more/input_mode/emoji/add 五个必需角色，首页为 search/add/selected_tab。每个锚点包含当前图标形态、归一化原图裁剪框、结构搜索范围及可选相对锚点。相对关系仅支持 `left_of`、`above`、`same_row`，OCR 区域使用已声明锚点或 viewport 的边界引用；不接收代码、匹配阈值、状态晋升或点击动作。

这些是规则协议与源图一致性检查，尚不是可以执行的自适应匹配器。M3 会在其他截图中定位锚点、执行关系和区域规则、验证候选并晋升。M4 再完成键盘/跨设备适配及手机下发。合成键盘示例仅验证协议能表达变体，没有验证真实键盘识别。

**运行环境。** Python 3.11+，Pillow 和 jsonschema。当前机器默认 `python` 为旧客户端使用的 3.7；本模块已在自己的 `.venv` 中配置 Python 3.12，请使用以下显式解释器。全新环境用 Python 3.11+ 建立虚拟环境，再安装本目录；不要升级或污染现有 ADB 客户端环境。

```powershell
# 全新开发环境：确认这个 python 是 3.11+ 后执行。
python -m venv services\visual-agent\.venv
services\visual-agent\.venv\Scripts\python.exe -m pip install -r services\visual-agent\requirements.lock -e services\visual-agent

# 当前工作区已安装，可直接运行：
services\visual-agent\.venv\Scripts\python.exe -m monica_visual --help
```

**无模型演示。** 示例会生成合成 PNG 和明确标为 synthetic 的手写提案，数据全部保存到已忽略的 `artifacts/`。它不是模型学习成功的证据。

```powershell
services\visual-agent\.venv\Scripts\python.exe services\visual-agent\examples\create_synthetic_example.py --out artifacts\visual-agent\demo-chat
services\visual-agent\.venv\Scripts\python.exe -m monica_visual import-proposal --request artifacts\visual-agent\demo-chat\request.json --response artifacts\visual-agent\demo-chat\response.synthetic.json --store artifacts\visual-agent\candidates --origin synthetic --provider example --model none
services\visual-agent\.venv\Scripts\python.exe -m monica_visual list --store artifacts\visual-agent\candidates
```

使用 `--page wechat.home` 生成首页示例，或 `--keyboard visible` 生成合成聊天布局变体。

**对真实截图构造通用请求。** 此命令只写本地请求、提示词与响应 Schema，不会上传图片。

```powershell
services\visual-agent\.venv\Scripts\python.exe -m monica_visual request --frame artifacts\your-screen.png --frame-id frame-001 --package com.tencent.mm --app-version unknown --out artifacts\visual-agent\request.json
```

生成 `request.json`、`request.prompt.txt`、`request.schema.json`。具体模型适配器应将原图和提示词一起交给模型，并要求响应照抄请求与帧身份；得到 JSON 后使用 `import-proposal` 导入。响应为 `unknown` 时不建立候选库。来源不能确认时保留 `external_json` 和 `unconfigured`，不要冒充具体模型调用结果。

候选可通过 `show --store STORE CANDIDATE_ID` 查看。SQLite 位于 `STORE/candidates.sqlite`；原图及模板 PNG 存为 `STORE/assets/<sha256>.png`，版本记录引用实际资源与哈希。资源写完后才提交数据库版本，写入失败不会出现半个候选；失败后可能留下未引用的内容寻址文件，后续再做垃圾回收。M1 没有发布、回滚、自动启用或设备操作命令。

**验证。** 学习核心回归使用合成截图，覆盖：首页/聊天/键盘变体协议、错误帧和过期响应、非法坐标、引用循环、源图关系冲突、动态内容误选、空白裁片、unknown、重复导入、并发版本分配和写盘失败。后续按追加目标恢复 OpenCV 优化，并新增助手及查看页检查；实机记录分别见对应文档，不混作自动学习验收。

2026-11-28：30 项回归检查通过（学习核心 15 项、会话服务 6 项、模型兼容层 9 项）；CLI 请求导出、合成提案导入、候选列表与重复导入均已运行确认。示例保存了五个模板且状态保持 `candidate`，不代表模型已学习或规则已通过独立页面验证。另使用官方 OpenAI SDK 对真实 Codex 后端完成两轮文字/合成图片/重启后完整 messages 的验收；上游兼容传输和切换后历史保留通过本机模拟服务验证。

同日追加助手与调用查看页后，全套 55 项检查通过：学习核心15项、会话服务6项、模型兼容层9项、助手17项、查看页8项。依赖一致性、查看页 JavaScript 语法和 Git 空白检查通过。真实微信入口和设备发送的证据单独记录在 [微信助手验收](../../docs/wechat-assistant-runtime.md)，不以离线检查替代。

随后根据真实群测试补充单次延时接龙，全套检查增至59项（助手21项）；覆盖仅执行一次、重启后保留、错过不补发、明确时区以及旧周任务数据库迁移。

```powershell
services\visual-agent\.venv\Scripts\python.exe -m unittest discover -s services\visual-agent\tests -v
```

提示词为 [page-learning-v1.txt](monica_visual/prompts/page-learning-v1.txt)。它明确区分页面类型、布局变体和动态内容；单张截图只能产生候选，不能宣称跨设备通用或已验证。
