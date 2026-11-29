# 本机会话测试服务

更新日期：2026-11-28。

本机已启动 `http://127.0.0.1:8765`。它接收完整的多轮文字对话及 PNG 截图，每个 `session_id` 在本地独立保存消息和图片，服务重启后可继续。现已增加 OpenAI Chat Completions 兼容子集与可配置后端；推荐业务模型调用方式见 [模型 API 兼容与配置](model-api-compatibility.md)，本文件保留异步会话管理说明。

直接打开该地址的首页即可进入 [调用过程查看页](call-inspector.md)，查看真实输入、回复、耗时、错误和手机任务步骤。查看权限与模型调用的 Bearer 令牌分开，网页不能据此执行手机操作。

这里的“本机服务”指本地 HTTP 接口、队列和数据存储。推理通过本机已经登录的 Codex CLI 完成，沿用该账号的模型服务和额度；没有下载模型权重，也不是离线推理。测试会话与当前开发聊天相互独立，不自动继承这里的聊天记录、项目背景或文件。需要的背景应通过创建会话时的 `instructions` 和后续消息传入。

## 当前实现与分工

```text
调用方：文字、任务背景、可选截图
                 ↓ HTTP
127.0.0.1:8765：鉴权、会话存储、排队、查询结果
                 ↓ 从本地历史和图片重建统一 messages
配置选择：Codex 测试适配器 / 兼容多模态 API
                 ↓
回复、用量与日志落盘 → 调用方查询
```

这是对话后端，可以讨论任务、分析截图、生成页面规则 JSON；当前不执行手机动作。CLI 后端关闭 shell、应用、浏览器、插件等执行能力，并设置只读和不申请授权。接下来可把页面学习提示词和原图发送进来，将模型返回的 JSON 交给已有的提案校验与候选库。自动连接 `PageLearningModel`、真实微信页面学习和候选独立验证仍待实现。

## 在当前工作区使用

以下 PowerShell 命令在仓库根目录执行，使用已配置的独立 Python 环境，不影响旧版 ADB 客户端。前提是 `codex` 在 PATH 中且已登录。

```powershell
$sessionPython = 'F:\Monica\services\visual-agent\.venv\Scripts\python.exe'

# 已在后台运行；重复启动会返回 already_running。
& $sessionPython -m monica_visual session-start

# 创建一个测试会话，背景在这里传入。
$testSession = (& $sessionPython -m monica_visual session-create --instructions '你是 Monica 手机助手的测试后端，请结合会话历史和截图分析页面，输出建议。' | ConvertFrom-Json).id

# 同一 session 连续发送文字。
& $sessionPython -m monica_visual session-send --session $testSession --text '记住本轮目标：识别微信首页和聊天页。' --wait
& $sessionPython -m monica_visual session-send --session $testSession --text '刚才说的目标是什么？' --wait

# 可选：附带自己的 PNG 截图。路径应替换为实际存在的文件。
& $sessionPython -m monica_visual session-send --session $testSession --text '结合之前的任务，判断这是什么页面，并说明依据。' --image 'F:\Monica\artifacts\your-screen.png' --wait

# 查看本地保存的完整对话。
& $sessionPython -m monica_visual session-history $testSession

# 空闲时停止；再次 session-start 后可沿用原 session_id。
& $sessionPython -m monica_visual session-stop
```

`session-start` 在 Windows 使用隐藏后台进程，不需要保持终端打开；当前未设置开机自启。首次启动可指定 `--config JSON`、`--codex CODEX_EXE`、`--port 8765`、`--timeout 180`；默认配置为数据目录的 `model-config.json`，默认模型调用限时 180 秒。服务已启动时不会热更新配置，应先空闲停止再启动。使用其他数据目录时，所有命令都应带同一个 `--state-dir DIRECTORY`。

不加 `--wait` 时立即返回 `turn_id`，再用 `session-turn TURN_ID` 查询。客户端等待超时不代表模型失败，应继续查询原 `turn_id`。

也可以直接使用 Python 客户端；它自动从本机数据目录读取接口地址和令牌，绕过系统 HTTP 代理访问回环地址：

```python
from pathlib import Path
from monica_visual.session_client import SessionClient

client = SessionClient.from_directory(
    Path('F:/Monica/artifacts/visual-agent/session-service')
)
session = client.create('你是手机助手测试后端，请结合完整上下文回答。')
turn = client.send(session['id'], '记住当前目标是微信页面学习。', request_id='goal-001')
answer = client.wait(turn['turn_id'])
assert answer['status'] == 'completed', answer['error']
print(answer['reply'])

# 后续继续使用 session['id']；可传入 PNG 路径列表。
# turn = client.send(session['id'], '分析当前页', [Path('F:/Monica/artifacts/screen.png')])
```

## HTTP 协议 v1

除健康检查外，请求都需要 `Authorization: Bearer TOKEN`。令牌由服务生成，位于 `artifacts/visual-agent/session-service/access.token`；CLI 和 Python 客户端自动读取，不需要把值写进源码或发到聊天中。JSON 请求使用 `Content-Type: application/json`。

| 方法与路径 | 用途 | 主要结果 |
|---|---|---|
| `GET /health` | 检查服务，无需令牌 | 服务名、进程 ID、启动标识、后端类型 |
| `POST /v1/sessions` | 创建会话：`{}` 或 `{"instructions":"背景"}` | 201，`id`、`state`、`messages` |
| `POST /v1/sessions/{id}/messages` | 发送一轮文字和可选图片 | 202，`turn_id`、`status`、`poll_url` |
| `GET /v1/turns/{turn_id}` | 查询一轮结果 | `status`、`reply`、`error`、`usage` |
| `GET /v1/sessions/{id}` | 查看本地完整历史 | 用户消息、图片元数据、助手回复、后端会话 ID |
| `GET /v1/images/{sha256}` | 读取原始附件 | 经鉴权的 PNG |
| `POST /admin/shutdown` | 空闲时停止：`{}` | 200；有待处理任务则 409 |

发送消息的 JSON 示例：

```json
{
  "request_id": "screen-001",
  "text": "结合前面目标，分析这个页面。",
  "images": [{"data_base64": "PNG文件原始字节的Base64，不带data:前缀"}]
}
```

`text`、`images` 至少有一项非空。单轮最多 3 张 PNG，每张不超过 8 MiB、3200 万像素，整个 JSON 请求不超过 16 MiB；多个附件还需满足总请求大小限制。文字最多 64000 字符，会话背景最多 16000 字符。当前不接收图片 URL、JPEG 或任意服务器文件路径。

轮次依次经历 `queued → running → completed/failed`。同一会话上一轮未结束时，新请求返回 409；当前整个服务使用一个模型工作线程，不同会话也串行排队。同一会话重复提交相同 `request_id` 和内容，返回已有轮次，不重复调用模型；同一个 ID 对应不同内容返回 409。调用方应保存 `session_id`、`request_id` 和 `turn_id`，查询结果而不是重复提交。

以上 `/v1/sessions`、`/v1/turns` 是项目自有的异步管理协议；另有同步 `POST /v1/chat/completions` 和 `GET /v1/models`，兼容范围见 [模型 API 说明](model-api-compatibility.md)。两个入口使用同一个配置后端，均无流式输出。模型回复仍须经过页面提案校验。

## 存储、上下文与失败处理

默认数据目录为 `F:\Monica\artifacts\visual-agent\session-service`，已被 Git 忽略：

| 文件或目录 | 内容 |
|---|---|
| `sessions.sqlite` | 会话背景、用户消息、附件引用、回复、轮次状态、后端 thread ID |
| `images/<sha256>.png` | 原始 PNG 附件，保留原图尺寸和哈希 |
| `turns/<turn_id>/` | Codex JSONL 事件及 stderr，用于排查本轮问题 |
| `work/<session_id>/` | 每个会话独立的 CLI 工作目录 |
| `service.json` | 本机接口地址、启动标识和令牌文件位置 |
| `access.token` | 本机接口访问令牌 |
| `stdout.log`、`stderr.log` | 本机服务进程日志 |
| `model-config.json` | 后端类型、模型、上游地址及密钥环境变量名 |
| `completions/<id>/` | 同步兼容接口的后端诊断；不代替调用方消息历史 |

会话上下文由 Monica 本地管理，每轮重建包含历史图片的完整 messages。Codex 适配器每次新建推理，不依赖原生 resume；thread ID 只用于诊断。切换兼容模型仍可沿用本地历史，不需迁移厂商私有会话。当前不自动摘要或截断，超出模型或协议上下文限制会失败；复制数据时需同时保留 SQLite 和图片资源。同步兼容接口则由调用方保存并发送完整历史。

网络失败、模型限流、CLI 退出和超时会记录为失败，不自动重试。若无法确认后端是否已接收/完成该轮，session 标记 `needs_recovery`，拒绝继续追加，保留历史供排查；当前可创建新会话并明确补充必要背景，未实现自动修复或历史重放。重启时发现尚处于 `running` 的任务同样如此；尚未开始的 `queued` 任务继续处理。停止接口只允许在队列空闲时执行。

服务仅绑定 `127.0.0.1`，当前供本机程序联调，手机不能直接访问这个地址。手机截图先经现有 ADB/设备桥到电脑，再由电脑调用它；手机直连与 Agent 动作执行属于后续接入。

## 验收记录

2026-11-28，初版原生 Codex 会话接口完成三轮验收：

| 轮次 | 输入与检查 | 本次端到端等待 |
|---|---|---|
| 1 | 记录文字测试代号，收到“已记录” | 约 6.3 秒 |
| 2 | 上传合成图，正确描述左侧红色圆形、右侧蓝色正方形 | 约 8.6 秒 |
| 3 | 重启 HTTP 服务后不重传图片，正确返回第一轮代号和第二轮图形 JSON | 约 6.3 秒 |

初版重启前后使用相同的底层 thread ID，本地保存了 6 条用户/助手消息，原始报告保留在 `artifacts/visual-agent/session-acceptance/report.json`。随后改为统一 messages，并用官方 SDK 完成两轮真实 Codex 验收，重启后从完整历史正确返回文字代号及图片内容，两轮各约 6.2 秒；新报告在 `artifacts/visual-agent/chat-api-acceptance/report.json`。附件均为 400×220 合成 PNG，没有上传微信聊天截图；小样本结果不能用于推导真实页面准确率、稳定吞吐或固定延迟。

复现会真实调用模型，`--restart` 还会在第二轮之后重启本地服务：

```powershell
services\visual-agent\.venv\Scripts\python.exe services\visual-agent\examples\test_session_service.py --restart
```

离线回归共 30 项通过（页面学习 15 项、会话服务 6 项、兼容层 9 项），覆盖会话隔离、图片持久化、幂等、中断处理、鉴权、官方 SDK、模拟上游与跨后端历史保留；离线检查不调用真实模型：

```powershell
services\visual-agent\.venv\Scripts\python.exe -m unittest discover -s services\visual-agent\tests -v
```

代码入口：[session_service.py](../services/visual-agent/monica_visual/session_service.py)、[codex_backend.py](../services/visual-agent/monica_visual/codex_backend.py)、[dialogue_store.py](../services/visual-agent/monica_visual/dialogue_store.py)、[session_client.py](../services/visual-agent/monica_visual/session_client.py)。Codex 的非交互调用方式见[官方说明](https://developers.openai.com/codex/noninteractive/)。
