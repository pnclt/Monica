# Monica Codex Bot

这是运行官方 Codex CLI 的独立模型进程。托管 Agent 负责通知、上下文与有权限的手机动作，Bot 接收完整上下文并返回 JSON 决策。它需要所在机器的官方 CLI 登录，不继承当前桌面聊天。

推荐使用主动接入：Bot 向 ECS 领取任务，无需电脑公网地址或开放入站端口。工作台的“下载 Codex Bot”提供独立运行所需代码，解压后在包的顶层执行下面的命令，无需克隆仓库。

1. 安装 Python 3.12+ 和官方 Codex CLI，执行 `codex login`，用 `codex login status` 确认登录。
2. 安装依赖：`python -m pip install -r services/phone-relay/requirements.lock`。建议使用独立 Python 虚拟环境。
3. 在工作台“Agent 接入”创建外部 Agent，限定手机、App 和权限，下载邀请文件。在这台运行 Bot 的机器初始化 RSA 身份：

```sh
python integrations/phone-executor/scripts/phone.py --state-dir /private/monica-agent --direct init --invitation-file /private/invitation.json --allow-insecure-http
```

已有同等授权的 Agent 身份可以直接复用其 `state-dir`，无需重新授权。HTTP 是当前明确选择的部署方式；RSA 校验身份与消息完整性，通知、截图、回复及网页传输仍为明文。HTTPS 部署不加 `--allow-insecure-http`。

```sh
python services/codex-bot/relay_bot.py --state-dir /private/monica-agent --codex /absolute/path/to/codex --direct
```

4. 在工作台创建托管 Agent，设定角色、Pixel 6、微信和所需权限；模型选 Codex Bot → 主动接入，选择上述外部 Agent，模型名 `codex`。开启实际微信回复时，还需截图、操作权限和“允许发送微信回复”。保存后单独启用。启用从此刻的新通知开始，历史通知不会补发。
5. 手机保持联网、解锁和相应系统权限。从其他微信账号发送新私聊或群内 `@Monica`；在“执行记录”查看通知、模型、操作和反馈阶段。网页实时接管与托管 Agent 互斥，测试自动回复前退出接管。

`ready` 表示本机 CLI 登录检查与 RSA 身份查询成功；控制台“在线”仅代表 Bot 最近有轮询，不能代替一次模型成功记录。模型调用中断或手机动作结果未知时停止，不自动重新发送。Bot 本机的 `bot-runtime/pending.json` 只用于同一任务结果的确认恢复，须和 RSA 身份目录一起保护。Ctrl+C 停止进程；工作台停用 Agent 可停止接收新任务并取消当前模型任务。

当前电脑关机后 Bot 会离线；手机与 ECS 仍可保持连接。要长期运行，需在常在线主机独立安装、登录 CLI 并运行同一连接器。不复制桌面 OAuth 登录目录到 ECS，也不把当前聊天描述成常驻服务。

以下为可选的私网 HTTP 桥方式；主动接入不需要桥密钥或 URL。

先在运行桥的机器安装并登录官方 Codex CLI，确认 `codex login status` 成功。使用安装了 `services/phone-relay/requirements.lock` 的 Python 3.12 环境，私密配置文件示例：

```json
{
  "codex": "/absolute/path/to/codex",
  "api_key": "REPLACE_WITH_A_PRIVATE_RANDOM_KEY_AT_LEAST_24_CHARACTERS",
  "private_dir": "/private/monica-codex-bot",
  "timeout": 120
}
```

```sh
python services/codex-bot/monica_codex_bot.py --config /private/bot.json --host 127.0.0.1 --port 8795
```

工作台托管 Agent 的模型选 `codex_bot`，地址为桥所在运行环境可达的 `/v1` 前缀，模型名 `codex`，密钥为上述 `api_key`。Relay 容器里的 `127.0.0.1` 指容器自身，不能直接填宿主机或用户电脑的回环地址。私网部署需要显式监听授权配置、网络可达和 Relay 对桥地址的部署级允许；不得把无鉴权 CLI 服务暴露公网。

`GET /health` 和 `POST /v1/chat/completions` 均要求 Bearer key；健康接口检查 CLI 的实际登录状态，未登录返回 503。支持 `messages`、`response_format`，不支持流式或由调用者注入可执行工具；图片只接受有界 inline PNG。实际执行复用已有 `monica_visual.codex_backend.CodexBackend`：禁用 shell、文件修改、应用、浏览器、插件、hooks 与多 Agent 工具；返回中发现工具执行视为失败。每次调用有独立完整上下文和临时私密目录，临时图片和日志在调用结束后删除。

桥不保存桌面当前聊天历史，不复制桌面登录凭据到云端。部署在 ECS 时应为该运行环境独立完成官方登录并将授权状态置于受保护目录；失去登录时如实报告不可用。本机模式适合联调，电脑离线后不可调用。

仓库提供独立 `Dockerfile`（以仓库根为 build context）。构建时必须显式提供经核对的官方 `CODEX_VERSION`，不静默安装浮动最新版。容器使用 UID 10002，配置只读挂载、授权目录和临时数据目录独立持久化；使用未发布公网端口的私有容器网络，通过固定服务名 `monica-codex-bot` 与 Relay 通信。配置需要 `allow_private_network_bind:true`。Relay 部署配置的 `model_trusted_private_hosts` 必须显式包含该服务名，模型 HTTP 选项仍需开启。这个镜像不作为当前 Relay 自动部署的一部分，不带任何账号登录；需要运维在该独立容器里完成 `codex login`。未完成部署和登录不能在界面声称 Codex Bot 已运行。

软件回归：

```sh
python -m unittest discover -s services/codex-bot -p "test_*.py"
```

本机真实主动接入已完成合成通知 → 本地中转队列 → 官方 CLI → 签名结果 → 反馈闭环，单次模型耗时约 8.7 秒（仅单样本，不代表微信总耗时）。此结果不能代替真实微信自动回复验收。
