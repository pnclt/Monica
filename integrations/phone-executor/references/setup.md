# 安装与第一次连接

在控制台「Agent 接入」为选定手机创建只读或控制邀请，下载 JSON。邀请一用有效五分钟，过期后重建；保持控制台来源可信，不把邀请正文/连接码放日志。

解压 Skill，在本目录创建 Python 3.12 环境并安装锁定依赖。Windows PowerShell：

```powershell
py -3.12 -m venv .venv
& .venv/Scripts/python.exe -m pip install --only-binary=:all: -r requirements.lock
& .venv/Scripts/python.exe scripts/phone.py init --invitation-file C:/private/agent-invitation.json
& .venv/Scripts/python.exe scripts/phone.py status
```

Linux/macOS：

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install --only-binary=:all: -r requirements.lock
.venv/bin/python scripts/phone.py init --invitation-file /private/agent-invitation.json
.venv/bin/python scripts/phone.py status
```

依赖来自[PyPI官方项目](https://pypi.org/project/cryptography/50.0.2/)，RSA 原语使用[PyCA cryptography](https://cryptography.io/en/latest/hazmat/primitives/asymmetric/rsa/)。Python 最低3.10，推荐并验证3.12。没有适配 wheel 时安装停止，不自动编译或降低版本。

HTTP 邀请在 init 命令末尾加 `--allow-insecure-http`，或精确设置 `MONICA_ALLOW_INSECURE_HTTP=1`；邀请也必须允许 HTTP。清除 MONICA_RELAY_CA_FILE，不传 --ca-file。注册成功后明确许可随私密绑定保存，后续不用重复开关。HTTPS可用全局 `--ca-file /private/owner-ca.pem` 或 MONICA_RELAY_CA_FILE，继续校验证书/主机名。

HTTP 的通知、截图、命令和业务内容是明文。RSA 只认证消息与完整性，不保护 HTTP 登录或下载网页免受中间人修改；应从可信来源获得邀请、Skill 和固定服务端身份。没有 TLS 失败后回退，也没有 Bearer 回退。

本机生成 RSA-3072 私钥与安装UUID，永远不上传私钥。默认状态 `~/.monica/phone-executor`，Windows owner-only ACL / POSIX目录700文件600；权限设置失败时停止。MONICA_STATE_DIR 或全局 --state-dir 可指定另一私密目录，禁止放 Skill 内。备份按凭据管理，不加入仓库/Skill.zip。

下载的 connection_code 包装JSON、直接邀请字段JSON、连接码文本文件均原样接受。不带文件时隐藏粘贴连接码；没有连接码 argv 入口。无需另配URL、密码或API key。

注册超时后保留状态，显式重跑原init恢复同key/注册digest。新邀请使用新状态目录。权限撤销、pin不符、无效签名时去控制台处理，不关闭校验。status显示真实设备状态；近期请求不意味着Agent常驻，worker和调度另由外部Agent提供。
