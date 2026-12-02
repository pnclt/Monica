# Monica Codex Bot

这是运行官方 Codex CLI 的独立对话桥。它不是当前 Codex 桌面聊天，也不会自行读手机：托管 Agent 负责通知、上下文与有权限的手机动作，桥只接收完整上下文并返回 JSON 决策。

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
python -m unittest discover -s services/codex-bot -p test_codex_bot.py
```

官方运行方式参考 [Codex 非交互模式](https://learn.chatgpt.com/docs/non-interactive-mode) 和 [CLI 登录](https://learn.chatgpt.com/docs/auth?surface=cli)。本机真实桥已使用既有登录做过合成 JSON 决策验证；此结果不能代替 ECS 独立登录或微信自动回复验收。
