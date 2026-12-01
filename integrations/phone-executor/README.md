# Monica 手机执行器 Skill

通过控制台 Agent 邀请使用 RSA v2 注册并调用手机。见[Skill](SKILL.md)和[安装说明](references/setup.md)。不运行模型、ADB 或任务调度器。

Python 3.12，依赖锁定 requirements.lock：PyCA cryptography 50.0.2，与 Relay 一致。请求 RS256 签名；注册 OAEP SHA256/MGF1-SHA256；成功、错误及图片响应先验签。产品入口不接受旧 Bearer 凭据。

服务端 ZIP 只含 SKILL.md、requirements.lock、scripts 和 references；tests 中明确 TEST_ONLY 的测试密钥不进入包。私密状态在用户目录，禁止放入 Skill。HTTP 需邀请和本机明确许可，仍明文传输业务数据；RSA 不保护 HTTP 网页代码/登录，默认 HTTPS 保留 CA/hostname 验证。

开发回归（签名 HTTP harness，不是手机证据）：

```text
python -m unittest discover -s integrations/phone-executor/tests -p "test_*.py"
```

跨语言固定向量见 tests/vectors/README.md，公开测试密钥绝不能作为实际凭据。
