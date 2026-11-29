# 服务端组件

当前产品方向是[云端Agent＋私有云中转＋手机执行器](../docs/cloud-agent-phone-executor-plan.md)。首轮 [phone-relay](phone-relay/README.md) 已实现真实PostgreSQL持久化、TLS/WSS设备连接、鉴权、事件ACK、命令租约和执行回执；通过[Skill客户端](../integrations/phone-executor/SKILL.md)调用。实测结果见[验收记录](../docs/phone-executor-relay-validation.md)。云端自主Agent worker与定时调度尚未实现；下文是历史本机推理/电脑版助手，不是常驻云端Agent。

当前已有 [通用页面学习核心](visual-agent/README.md)：Python 库和 CLI，负责提示词、规则提案校验、原图裁图与候选库。

同一组件另提供 [本机会话测试服务](../docs/local-session-test-service.md)：回环 HTTP 接口，通过已登录的 Codex CLI 处理持久化的多轮文字和 PNG 上下文。当前运行于 `http://127.0.0.1:8765`，没有部署本地模型权重；模型接口本身不执行手机动作，页面学习提案适配尚未接入。

同一 Python 包已新增 [微信助手运行器](../docs/wechat-assistant-runtime.md)，负责通知增量、模型决策、中文输入、回复、手机日历及定时原生接龙；[本机查看页](../docs/call-inspector.md)关联模型调用和手机执行步骤。具体页面自动学习仍待接入，当前快速识别使用人工源模板。

模型调用已提供 [OpenAI Chat Completions 兼容子集](../docs/model-api-compatibility.md)，可通过配置切换 Codex 测试后端和兼容多模态 API；会话上下文由本地历史及原始图片重建，与厂商私有会话解耦。

后续可能包含设备连接、事件接入、触发器匹配和 Agent 任务调度；按实际需要建立子目录，不提前拆分为多个服务。

Android App 内的 `NotificationCaptureService` 属于手机端，原实现位于 `apps/android/`，0.5.0执行器已在 `apps/mobile-agent/` 合并对应核心代码。未将旧DUMP Provider或日历权限一起复制到执行器。
