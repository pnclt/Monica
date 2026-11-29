# 手机端Agent循环：P1原型

历史记录：0.5.0已按用户新方向停用手机任务循环和模型调用，改作执行器；见[云端Agent与执行器方案](cloud-agent-phone-executor-plan.md)。本文所述模型配置、任务启动和恢复不适用于当前执行器界面。

日期：2026-11-29。组件：[mobile-agent](../apps/mobile-agent/README.md)。已增加手机持有上下文的执行循环，并在测试页完成真实模型联调；多个真实App与独立网络任务仍待验证，P1尚未完整验收。

本文保留0.2.0的P1实现与实机证据。0.3.0新增手机端OCR/OpenCV、结构化观察和可验证的本地只读工具，当前实现与三模式对比见[微信快路径验证](pixel6-vision-fast-path-validation.md)；没有用新版本改写以下历史APK哈希或拔线结论。

## 手机与服务端分工

手机从首页接收目标和用户选定的App，保存目标、截图与历史，调用配置的模型API取得下一动作。参数校验、执行、再次观察和上下文组织均在手机。模型服务不持有唯一任务状态；手机没有入站控制端口。

首版单任务、单个授权包名，最多12轮、5分钟。支持截图、点击、滑动、中文输入、返回、短等待与结束。跨App、长按／拖动、通知入口、调度、长期记忆和自动恢复尚未接入；上下文落盘不等于可恢复规划。

## 契约与循环

`AgentContracts.java`提供版本1契约：

| 契约 | 关键字段 |
|---|---|
| DeviceCapabilities | 后端、动作、坐标空间、输入条件、单App范围、步数限制 |
| Observation | 帧ID、时间、尺寸、包名、步骤、来源；当前不含OCR／控件树解析 |
| ActionRequest | 动作ID、模型观察帧ID、执行复核帧ID、参数 |
| ActionReceipt | 动作ID、执行状态、输入读回／系统提交结果、独立业务核验标记 |

每轮流程：隐藏浮层→原生截图→保存Observation与上下文→模型返回一个JSON动作→检查帧ID、种类与参数→重新截图检查页面连续性→检查当前授权／前台／锁屏／几何→执行→保存回执→重新观察。

模型推理可能超过控制器5秒帧时限，因此不直接用旧坐标：重新截图与原图在每4像素网格采样比较，忽略顶部5%／底部3%系统带。RGB通道差超过32算变化，全屏有效区域变化比例须≤0.2%，点击附近区域须≤0.5%。不满足则丢弃回复并重新观察；第三次变化时停止。该检查没有语义保证，动画等场景可能拒绝；P2/P3再加入稳定区域和目标锚点，不能直接取消检查冒充定位可靠。

```json
{"kind":"tap","frame_id":"本轮Observation的frame_id","x":0.5,"y":0.3,"reason":"聚焦输入框"}
```

所有动作含`kind/frame_id`和可选`reason`。`tap`需`x/y`，`swipe`需`x/y/end_x/end_y/duration_ms`；坐标是完整截图归一化值`[0,1)`，滑动100–1500ms。`input`需1–2000字符`text`，只写空白非密码输入框。`wait`需100–3000ms时长；`back`无额外参数；`finish`需`outcome`（`completed/need_user/cannot_complete`）和`message`。不接受任意工具名或批量触摸。

## 接口与上下文

手机设置页保存`base_url/model/api_key`与JSON object开关，调用`POST <base_url>/chat/completions`。沿用[现有兼容API](model-api-compatibility.md)的`model/messages/stream=false`消息形状，图片为PNG data URL，读取`choices[0].message.content`中的JSON动作；需`finish_reason=stop`。未依赖私有session／桌面登录，不实现Responses、SSE或厂商工具协议。

每次发送目标、历史文字观察、动作和回执，只附最近两次观察的原图。手机`files/runs/<UUID>/context.json`保存目标、文本历史与图片引用，`run.json`保存逐步事件和实际APK哈希。导出器可一并取回上下文。密钥与配置用Android Keystore AES-GCM加密保存，不写入任务日志；原图、模型动作及输入读回仍是私有任务数据，所配接口会收到图片与上下文。

连接超时10秒、读超时60秒、总时限5分钟；请求≤8MiB、响应≤128KiB。不自动重试、不跟随重定向、接口错误正文不进入日志。网络失败终止本任务，不转回电脑代执行。

0.2.0增加INTERNET权限供手机直连模型；P0原生验证仍不联网。正式地址要求HTTPS。显式勾选的回环／私有IPv4 HTTP仅供调试，Manifest为此启用cleartext；正式分发应关闭此入口与配置。

## 停止、撤权和结果

浮层／首页停止会断开HTTP连接并更换会话代次，旧回复和输入回调不推进新任务；息屏撤销会话，重新点亮／解锁不自动续跑。已交给系统的短手势不可撤回，需核对停止附近的操作结果。

授权设置监听与逐动作授权检查共同处理无障碍撤销。Pixel 6上实测不能只依赖`onUnbind`；重连先关闭旧Runtime，再建立新对象，不续跑旧任务。

`model_completed_unverified`仅表示模型声称完成，区别于P0自测`passed`。手势回执和输入读回不能单独证明整体业务目标完成。尚无进程回收对账，异常历史记录可能保留`running`；不自动重放，P4再补恢复及不确定动作对账。

## 测试范围

`tools/mobile_agent_mock_api.py`只绑定电脑回环地址，返回手写坐标，仅接受授权包名`com.monica.agent`。图片只做PNG协议校验，不做识别，不是模型；测试页事件旁路记录按钮、文字和滚动效果，Runtime不读取测试控件位置。

```powershell
python tools\mobile_agent_mock_api.py
adb -s 18291FDF6003AG reverse tcp:8877 tcp:8877
```

手机配置`http://127.0.0.1:8877/v1`、模型`fixture-not-a-model`、空密钥、勾选内网HTTP，选择“Agent任务测试页”开始。`--scenario`可选错误坐标、错误帧、等待或10秒延迟。这里使用ADB reverse测试HTTP协议，不能当成独立联网或脱离电脑的模型服务。测试后清除模拟配置、移除reverse并停止服务。

`uiautomator dump`会临时占用无障碍连接，执行期间只用截图观察。安装／重绑定需等解绑和重连完成，不连续快速切换后立即提交动作。

### Pixel 6实机记录

最终0.2.0 APK为62,143字节，SHA256：`b183f228dfdad3cc44db5bbe455b3c3a7bcb61dae133b65763a1083af05fe7a6`，归档于`artifacts/mobile-agent/releases/monica-mobile-agent-0.2.0.apk`。以下证据由手机原生记录，原图哈希与运行APK已导出核对。

| 验证 | 运行ID与结果 |
|---|---|
| P0四项连接回归 | `566429b2-58d4-4546-83db-ed75b367230b`，四项通过，3,540ms |
| 模拟接口连续执行 | `b5e6bf4f-5ef0-4d90-abb6-5e0bdb21f7a3`，5个动作：两次点击、中文输入、返回、滑动；按钮计数1、输入读回、实际滚动均有旁路证据；总14,998ms。模拟器不做推理，该时间不是模型性能 |
| 真实模型联调 | `fde669e0-58af-4c3d-ba48-8e0b5e5efe5d`，调用现有`monica-test`／Codex测试后端；根据原图点击按钮一次、聚焦输入框、输入“你好，手机 Agent。”、再次观察并结束。按钮事件、精确读回与原图人工核对一致 |
| 等待模型时点停止 | `b0c5ac35-7d7f-4756-b873-56d624f80e43`，`cancelled`，无动作提交 |
| 等待模型时息屏 | `45c40af9-7cbc-4a9a-9c66-b827e827c950`，`cancelled`，无动作提交；本机未设置凭据锁，不能代表PIN／生物识别流程验收 |
| 等待模型时撤销无障碍 | `deb444bf-fc8e-4a40-b547-2561c990b64b`，`cancelled`、原因“无障碍权限已撤销”，无动作提交；恢复权限后旧任务不续跑 |
| 权限恢复后新建自测 | `95c0cf30-9216-49d9-8add-c2430eb24cd2`，显式重新触发P0自测，四项通过，3,472ms；模型配置与reverse已清除，不调用推理服务 |

真实模型本例共5次调用（13,167、15,523、8,609、7,987、8,576ms），执行3个动作，一次页面变化导致旧动作被丢弃，总耗时62,451ms。时间包含现有本机服务、CLI后端、网络及推理等开销，不是厂商云端API或手机本地推理基准。状态保留`model_completed_unverified`，人工核对本例效果不改变Runtime缺少通用业务验证器的事实，也不能外推为多App成功率。

原图和上下文位于`artifacts/mobile-agent/exports/<运行ID>/`。更早构建的错误坐标测试`ea2879fb-edfc-4d4c-9e34-9391d6e1be8f`、错误帧测试`66736270-f999-406b-b8e3-b579084316a9`均在执行前失败、零动作；对应APK归档`artifacts/mobile-agent/releases/monica-mobile-agent-0.2.0-first-build.apk`，SHA256为`c91bef459530847ea65e417d43a18e4c911d497e9386afa4182bcbbc230a8391`，不冒充最终构建证据。

撤权测试曾暴露旧构建的生命周期缺口，历史`7f6fd35c-c68c-4ec6-9d44-27086f51add0`保留原始未结束记录。最终版增加授权设置监听、逐动作检查及重连关闭旧Runtime；修复前证据不回填成修复后通过。

最终三组取消测试使用延迟10秒的模拟服务，在请求等待中停止；待迟到回复出现后再次导出，仍无模型回执推进或动作提交。系统息屏广播有投递时延，测试轮询终态；逐动作交互状态检查另行防止息屏后继续注入。临时模型配置、测试密钥和8877／8878的ADB reverse在联调结束后清除；原有本机会话服务未停止，电脑微信执行器仍保持停止。

上述模型测试使用ADB reverse连接电脑提供的推理接口，证明手机持有循环和上下文，不能证明电脑关机后该测试接口可用。独立运行需要配置手机网络可访问的HTTPS模型服务。历史P0拔线证据仍见[原生控制记录](pixel6-native-control-validation.md)，不据此宣称P1已完成拔线验收。

系统接口依据：[AccessibilityService](https://developer.android.com/reference/android/accessibilityservice/AccessibilityService)、[ACTION_SCREEN_OFF](https://developer.android.com/reference/android/content/Intent#ACTION_SCREEN_OFF)。

## 后续

配置真实多模态接口，在测试页及两个真实App检验自然语言目标、定位和拒绝分支，再补独立网络与拔线任务。随后按P2抽取已有OCR／OpenCV快路径，将页面学习与模型兜底接入相同Observation。
