# 可配置的模型 API 与兼容范围

更新日期：2026-11-28。

当前服务提供 `POST http://127.0.0.1:8765/v1/chat/completions`，实现 OpenAI Chat Completions 的文字、PNG、非流式兼容子集。已通过官方 OpenAI Python SDK 调用验证。原有 session 管理服务也使用同一个可配置后端。

## 调用方式保持一致

```python
from pathlib import Path
from openai import OpenAI

client = OpenAI(
    base_url='http://127.0.0.1:8765/v1',
    api_key=Path('artifacts/visual-agent/session-service/access.token').read_text().strip(),
    timeout=240,
    max_retries=0,
)
messages = [
    {'role': 'system', 'content': '你是手机助手，请结合完整对话和截图分析页面。'},
    {'role': 'user', 'content': '记住当前目标是微信页面学习。'},
]
result = client.chat.completions.create(model='monica-test', messages=messages, stream=False)
messages.append({'role': 'assistant', 'content': result.choices[0].message.content})
# 下一轮追加用户消息，仍发送完整 messages，历史图片保留在原来的用户消息内。
```

图像使用标准内容数组，JSON object 模式可用于页面规则提案：

```json
{
  "model": "monica-test",
  "messages": [
    {"role": "system", "content": "分析微信页面，回复 JSON。"},
    {"role": "user", "content": [
      {"type": "text", "text": "判断当前页及固定特征。"},
      {"type": "image_url", "image_url": {"url": "data:image/png;base64,原始PNG的Base64"}}
    ]}
  ],
  "stream": false,
  "response_format": {"type": "json_object"}
}
```

响应使用标准的 `chat.completion` 形状，读取 `choices[0].message.content`。`GET /v1/models` 返回当前配置的模型；错误为 `{"error":{"message":"...","type":"...","param":null,"code":null}}`。两个路径都需要 Bearer 令牌。

## 两种配置切换方式

**继续保留本机服务。** 修改 `artifacts/visual-agent/session-service/model-config.json`，空闲停止并重启。原有 session、SQLite 历史、PNG 和队列继续复用，调用方不需要改流程。配置也可通过 `session-start --config PATH` 指定；已经运行时不会热更新。

当前测试配置：

```json
{"backend":"codex","model":"monica-test","timeout":180}
```

`monica-test` 是本地别名，底层沿用 Codex 默认模型，并非模型厂商的实际模型名。切换兼容 API 的配置：

```json
{
  "backend": "openai_compatible",
  "base_url": "https://YOUR_PROVIDER/v1",
  "model": "YOUR_VISION_MODEL",
  "api_key_env": "MONICA_MODEL_API_KEY",
  "timeout": 180
}
```

程序在 `base_url` 后追加 `/chat/completions`。启动前设置对应的密钥环境变量，后台服务继承启动时的环境；配置中不保存密钥。云端需要 HTTPS，本机模型允许回环 HTTP。服务启动时验证配置和环境变量；日志、错误及健康接口不返回上游密钥。`--codex`、`--timeout` 显式参数覆盖对应配置。

样例：[Codex](../services/visual-agent/config.examples/model.codex.json)、[兼容模型](../services/visual-agent/config.examples/model.openai-compatible.json)。

**业务直接访问模型 API。** 将上面的 SDK 客户端配置换为厂商的 `base_url`、`api_key`、`model`，相同的消息组织、图片格式、结果解析和后续页面逻辑继续使用。历史由业务自己保存并逐轮传递；项目的 `/v1/sessions` 不是厂商模型协议，不能原样调用厂商地址。

[通用 SDK 示例](../services/visual-agent/examples/chat_completions_sdk.py)提供文字/PNG、JSON 历史文件读写；使用 `MONICA_BASE_URL`、`MONICA_API_KEY`、`MONICA_MODEL` 切换直连地址，不改业务代码。默认调用本机时自动读取本地令牌。SDK 是可选依赖，当前已装 3.60.0；全新环境可安装 `services/visual-agent[api-test]`，服务本体不依赖 SDK。

## 上下文归属

```text
统一 messages（背景、用户文字/图片、历史回复）
                  ↓
统一验证 → 配置选择 Codex / 兼容模型 API → 统一结果解析
                  ↓
页面提案校验、候选库、后续 Agent 决策
```

同步 `/v1/chat/completions` 使用调用方传来的完整 `messages`，没有隐藏 session，也不自动补历史。异步 `/v1/sessions` 每轮从本地历史及原图重建相同的 `messages`，再调用同一个后端。两种入口共用模型锁，当前串行推理。

Codex 测试适配器把完整对话及图片编号交给一次新的 CLI 推理，不再依赖原生 `resume`；记录中的 thread ID 只用于诊断。因此切换兼容模型不需要迁移厂商私有会话。已有健康 session 也能沿用本地历史；复制数据时需同时保留 SQLite 和图片。

## 明确的兼容范围

| 能力 | 当前支持 |
|---|---|
| 请求字段 | `model`、`messages`、`stream=false`、可选 `response_format` |
| 角色 | system/developer/user/assistant；最后一条须为 user |
| 文字 | 字符串或 text 内容数组 |
| 图片 | user 消息的内联 PNG data URL，`detail=auto` |
| 输出 | 普通文字或 `response_format={"type":"json_object"}` |
| 用量 | 后端提供时返回标准 prompt/completion/total tokens |
| 尚未支持 | 流式、工具调用、Responses API、远程图片 URL、JPEG、JSON Schema、temperature、max_tokens/max_completion_tokens 等其他参数 |

未支持参数返回 400，不会忽略。模型名必须与当前配置一致，否则 404。JSON object 模式验证回复是 JSON 对象，失败返回 502，不自动格式重试；页面规则语义仍由已有校验器负责。上游调用失败返回 502，不自动重试；SDK 示例同样禁用自动重试。同步接口没有请求幂等或轮次查询，需这两项时使用项目 session 接口。

完整请求最多 200 条消息、256000 文字字符、12 张 PNG，每张不超过 8 MiB/3200 万像素，HTTP JSON 总大小不超过 16 MiB。历史超过本模块或模型上下文限制会失败，目前不自动摘要、删图或截断。

Codex 适配器使用序列化对话模拟这个子集，不表示它与厂商模型的系统指令控制、内部提示词或生成行为完全等价。供应商还需支持所用的多模态和 JSON object 能力；其他协议仍需适配，不能把“改配置”理解为兼容所有模型的全部能力。协议字段参考 [Chat Completions 文档](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create)与[图像消息文档](https://developers.openai.com/api/docs/guides/images-vision)。

## 验证

2026-11-28：30 项离线回归通过（学习 15、会话 6、兼容层 9），包括官方 SDK、模拟上游 HTTP、鉴权、配置、跨后端历史/图片保留、错误格式和未实现参数拒绝。具体厂商付费 API 尚未配置，远端传输用本机模拟兼容服务器验证。

另用官方 SDK 3.60.0 对真实 Codex 后端完成两轮验收：第一轮传入文字代号及 400×220 合成图，约 6.2 秒；重启后第二轮用完整 messages 成功返回此前代号和左右图形 JSON，约 6.2 秒。报告位于 `artifacts/visual-agent/chat-api-acceptance/report.json`。这是小样本连通性验证，不代表真实微信截图准确率或固定延迟，没有上传私人聊天截图。

```powershell
# 离线回归；SDK 测试需要可选 api-test 依赖。
services\visual-agent\.venv\Scripts\python.exe -m unittest discover -s services\visual-agent\tests -v
# 真实调用模型，并在两轮之间重启本机服务。
services\visual-agent\.venv\Scripts\python.exe services\visual-agent\examples\test_chat_completions_live.py
```

实现：[chat_model.py](../services/visual-agent/monica_visual/chat_model.py)、[session_service.py](../services/visual-agent/monica_visual/session_service.py)。原有 CLI 和异步接口见[本机会话测试服务](local-session-test-service.md)。页面学习适配器与首次真实页面学习仍待接入，不能将接口兼容验收算作页面学习完成。
