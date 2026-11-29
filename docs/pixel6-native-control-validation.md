# Pixel 6：P0原生手机控制验证

日期：2026-11-29。对应 [手机 Agent 规划](mobile-agent-implementation-plan.md)的P0；代码与使用方法见 [组件说明](../apps/mobile-agent/README.md)。

## 当前结论

手机内的截图、点击、滑动、中文输入通道已在 Pixel 6 完成连接状态与实际拔掉USB后的自测。**用户在拔线后从手机触发验证，重新接线后已导出报告、核对截图与实际效果；四项基础能力的拔线验收通过。**真实App的适配检查仍是连接状态测试，完整P0中的其他验收项不因此全部标为完成。

以下历史P0证据对应APK：`com.monica.agent`，版本0.1.0，45,760字节；本机归档`artifacts/mobile-agent/releases/monica-mobile-agent-0.1.0.apk`。SHA256：

```text
a55bb5b55a0a49ea7cfce326c6c05564bb03491625df1f0e6b0e91cb96ff56e5
```

Android13／Pixel 6，截图1080×2400。Manifest无联网权限，无运行时shell／Instrumentation控制通道；两个系统绑定服务分别为无障碍与输入法。电脑侧原微信执行器已停止，避免争用屏幕。旧通知APK和数据未移除。

后续0.2.0为[P1模型循环](mobile-agent-runtime.md)增加INTERNET权限，当前安装版本以其记录为准；不将本页0.1.0拔线证据改写成新版本或P1已拔线验收。

## 已完成的连接状态检查

| 检查 | 结果与证据 |
|---|---|
| APK构建、签名与安装 | 构建完成，v3签名校验通过，安装成功 |
| 系统截图 | 无障碍截图API保存5张PNG，尺寸与SHA256经导出核对，已目视检查中文输入后的原图 |
| 点击 | 系统手势触发按钮事件，实际计数为1 |
| 中文输入 | 通过手机辅助输入法提交中文及emoji，输入法读回与页面实际文字一致 |
| 滑动 | 系统手势后 ScrollView 的滚动量达到验证条件 |
| 运行来源 | 报告包含实际APK哈希、进程、时间和各阶段传输状态，匹配本次构建 |

最新连接自测ID：`78779542-0133-4cb5-83f8-07e340346abc`；执行部分3,509ms，不含进入测试页前的准备延时。5次截图＋PNG保存分别为281、191、167、213、214ms。样本很少，仅说明这次流程，不作为通用性能分布。

本机证据：`artifacts/mobile-agent/exports/78779542-0133-4cb5-83f8-07e340346abc/`。`verification.json` 中 `four_abilities_passed=true`、`matches_local_apk=true`、`physical_usb_detached_verified=false`。

## 真实 App 适配检查

以下是在USB连接期间，用电脑触发手机面板按钮及点选位置，再由手机控制器执行被测动作；不能冒充拔线测试。

- 系统设置：面板截图、点选“应用”进入页面、上滑改变列表位置。操作由系统手势API完成，页面结果已目视核对。手机运行ID `35d3fd84-1104-4410-bc9a-e2ab66cc0b99`。
- 微信“文件传输助手”：手机控制器点击进入会话、聚焦输入框；辅助输入法写入“Monica 手机端中文输入测试”，读回16个字符一致。保存原生截图，没有点击发送。测试草稿已通过开发测试清理步骤清空，空输入框已目视核对。手机运行ID `a1e741ea-64d8-435d-8082-2d93619b09f0`。

这些手动运行记录没有业务自动验收标记；只作回执与截图，不因此将导出器的四项自记操测标记改为通过。

## 已通过的物理拔线验收

运行ID：`7aa4cddd-8fcd-40e9-8a37-8ccd4312e78c`。用户反馈手机显示通过并已重新接线后，使用只读导出工具取回本次记录；未重新触发测试或修改手机报告。

| 核对项 | 实际结果 |
|---|---|
| 本机触发与运行 | `mode=detached`、`trigger=local_activity_button`、`runtime=android_native`、`status=passed` |
| 断线状态 | 起点、全部事件及终点的USB状态已知且断开；最后连接时间早于运行开始，无线调试均为0 |
| 截图 | 5张1080×2400 PNG，尺寸与SHA256核对通过；中文输入后与滑动后的原图已目视检查 |
| 点击效果 | 页面实际点击计数为1，与预期一致 |
| 中文输入效果 | “你好，Pixel 6！Monica 手机端中文输入测试🙂”，输入法读回与实际编辑框内容均与预期一致 |
| 滑动效果 | 页面滚动位置0→1361px，变化1361px |
| APK来源 | 运行APK哈希与上列本机构建一致 |
| 自动核对 | `four_abilities_passed=true`、`physical_usb_detached_verified=true`、`matches_local_apk=true`、`detached_acceptance_passed=true` |

执行部分3,380ms，不含进入测试页前的准备延时。5次截图＋PNG保存分别为168、174、186、244、216ms；这是一次运行中的小样本，不代表全机型性能分布。

证据目录：`artifacts/mobile-agent/exports/7aa4cddd-8fcd-40e9-8a37-8ccd4312e78c/`，包含原始`run.json`、导出核对`verification.json`及5张PNG。`usb_adb_function=true`表示USB的ADB功能配置仍启用，不能单独当作已连接；本次实际连接状态`usb_connected=false`，且无线调试关闭。

本次验证的是解锁状态下、自测页面内的四项原生能力。不据此宣称电脑已关机、真实App已拔线验收、锁屏／撤权场景或完整通用Agent已经通过。

### 复现步骤

1. 手机保持解锁，在“Monica 手机 Agent”首页确认无障碍已连接、Monica输入法已选择。
2. 确认无线调试关闭，实际拔下USB。
3. 在手机点击“拔线后验证（检查USB已断开）”，等待结果。
4. 结果出现后重新接线，导出对应run；检查从开始到结束的USB断开样本、无线调试为0、截图哈希与实际APK。

最终要同时满足：`mode=detached`、`status=passed`、四项效果证据存在、`physical_usb_detached_verified=true`、`matches_local_apk=true`及`detached_acceptance_passed=true`。用户口头反馈用于定位运行，最终以设备保存的证据核对。

初始化用ADB安装、设置调试权限和测试后取文件，均不计入运行通道；正式拔线阶段没有电脑发起的截图、触摸或输入命令。USB广播与无线调试开关是操作系统报告，不是对所有潜在远程控制来源的安全证明。
