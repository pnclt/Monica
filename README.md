# Monica

Monica 的整体项目仓库。当前先验证手机端的通知事件采集，后续按需要添加服务端和 Agent 调度组件。

## 目录

```text
Monica/
├── apps/
│   └── android/           # Android App：系统通知监听、本地日志和导出
├── services/             # 服务端组件预留，目前没有服务实现
├── tools/
│   └── monica.py          # 模型可调用的 ADB CLI，输出 JSON
└── docs/
    └── architecture.md   # 当前边界及后续架构方向
```

手机 App 内的通知监听服务是 Android 组件；未来的后端服务放在 `services/`，两者分别维护。

## 当前可用

- 选择要监控的 Android App，通过系统通知回调接收事件。
- 记录本地 JSONL 日志，可选择是否包含通知标题和正文。
- 暂停记录、查看最近事件、日志轮转和导出。
- 明确开启 / 停止监听服务、停止并退出，停止后重开界面不会自动启动。
- 通过 ADB CLI 授予通知使用权、查找 App、修改名单和控制监听。
- 包含 PowerShell 离线构建脚本、ADB 取日志脚本和实机验证入口。

开始使用、编译及测试请看 [Android App 说明](apps/android/README.md)。模型控制见 [ADB CLI 与控制接口](docs/control-api.md)，设计方向见 [架构说明](docs/architecture.md)。

当前没有服务端、网络上报或大模型控制功能，接口和服务端技术栈暂未确定。

## 本地文件

编译产物、手机通知日志、截图、本机 SDK 配置和签名文件不入库。`artifacts/` 可用于本地保存 APK 和取出的日志；各组件的构建产物保存在自己的 `build/` 下。
