# Pixel 6 端侧视觉最小验证

本模块是独立调试 APK 和电脑端运行器。真实截图在 Android 手机内离线回放，OpenCV 与 OCR 均在手机 CPU 执行；电脑负责准备数据、ADB 安装和汇总。APK 没有 INTERNET 权限，不接大模型，也不发送消息或注入手机操作。

本次设备、耗时、内存和效果见 [Pixel 6 实测报告](../../docs/pixel6-vision-validation.md)。

**后续自适应匹配。** 用户追加目标后新增 `--adaptive` 模式，保留旧固定 ROI 基线不变。该模式按参考宽度缩放图标，先定位顶部及输入行加号，再在同行搜索语音和表情；成功的位置仅作下一帧局部搜索提示，每次仍验证全部必需图标，提示失效时回到结构搜索，最后检查上下/同行/左右关系。位置、尺度和匹配分保存在结果 `anchor_positions` 中。

Pixel 6 的自适应首版聊天约34ms，加入位置缓存后约16.6ms；真实弹键盘截图约16.1ms。810×1800变体由真实截图重采样，仅证明这项合成分辨率测试通过，不代表已验证另一台物理手机。完整数据及比较口径见实测报告追加部分。启用命令在原命令后增加 `--adaptive`，不传时继续使用原基线。

依赖为 OpenCV Android 4.10.0、ONNX Runtime Android 1.20.0、PP-OCRv4 mobile 中文检测/识别模型。运行时固定 CPU 后端、FP32、1/2/4 线程，关闭线程空转，不使用 GPU/NPU。模型和 AAR 下载到已忽略的 `build/`；SHA256 记录在 `build/dependencies.json`。检测模型校验已知 SHA256，其他依赖也应在使用前与该记录核对。

源码由本项目实现。OCR 是面向水平 UI 文字的最小实现：BGR 输入、DB 阈值检测、轴对齐文字框扩展、CTC 识别；不含方向分类、旋转矫正或完整聊天消息解析。轴对齐扩展不等同于 RapidOCR 的完整多边形后处理，因此结果只代表本基线实现。

配置 `dataset.json` 保存在本机数据目录，包含 `profiles` 与 `cases`。模板由人工指定原始截图中的固定图标裁片，局部搜索加必要锚点组合；首页额外检查选中颜色。当前坐标只适用于采集时的 1080×2400、微信深色主题和相应输入栏布局，不是跨版本通用页面识别。

当前聊天页配置见 [五特征规则](profiles/wechat-dark-1080x2400.json)：返回箭头、更多按钮、左下语音按钮、右下表情按钮和加号。五个特征全部必需，每个局部匹配分都要大于 0.85。该规则对应已验证的键盘关闭、语音输入栏布局；按钮切换为键盘等图标时需要独立变体。通过 `--profiles` 指定此文件可以覆盖数据目录的旧三特征配置；每次运行结果目录保存实际使用的 `dataset.json`。

运行步骤：

```powershell
python apps\vision-benchmark\prepare.py
.\apps\vision-benchmark\build.ps1
python apps\vision-benchmark\run.py --device YOUR_DEVICE --data artifacts\pixel6-vision --threads 2 --runs 20 --install
# 使用新增的五特征规则：
python apps\vision-benchmark\run.py --device YOUR_DEVICE --data artifacts\pixel6-vision --profiles apps\vision-benchmark\profiles\wechat-dark-1080x2400.json --threads 2 --runs 20
# 同样的图像、规则和模型，逐一对比线程数；同设备串行运行。
python apps\vision-benchmark\run.py --device YOUR_DEVICE --data artifacts\pixel6-vision --threads 1 --runs 20
python apps\vision-benchmark\run.py --device YOUR_DEVICE --data artifacts\pixel6-vision --threads 4 --runs 20
```

构建使用本机 SDK Platform 34、Build Tools 34.0.0 和 JDK。JDK 8 环境下仅 dex 步骤使用已安装的 Build Tools 30.0.3；JDK 11+ 使用 34.0.0。可通过 `-SdkRoot`、`-JdkRoot` 指定路径。当前只打包 arm64-v8a，调试签名保存在本模块忽略的 `build/` 中。

运行器校验传输前后 SHA256 与测试 `run_id`。PNG 通过 `adb push` 和手机本地管道写入 APK 私有目录，避免 Windows ADB 标准输入的二进制截断问题；创建的 `/data/local/tmp/monica-vision-*.bin` 临时文件在传输后删除。

计时口径：

- CV 每例先预热 3 次，再测 50 次；包含当前 BGR Mat 转灰度、两种页面的全部锚点搜索及颜色判断，不含模板构造、PNG 解码与截图。
- OCR 记录新进程第一例首次调用；每例再预热 2 次，统计指定次数的 p50、p95、最小、最大值与原始样本。
- OCR 总时包含 resize/归一化、推理、文字框后处理、裁图、逐框识别和 CTC 解码；检测/识别阶段分别计时。它不包含真实截图、PNG 解码、ADB、模板匹配和业务消息解析。
- 模型初始化单独记录。`cold_first_ocr_ms` 是本次新进程首次推理，不表示设备文件缓存也处于冷态；首次安装后复制模型文件也会影响初始化。
- 内存报告阶段性 PSS、RSS、Java/native 分配；后台每 10 ms 采样 RSS，并记录内核 `VmHWM`。PSS 是采样点值，不能称为整个运行期间的峰值 PSS。RSS 含共享页，不能与 PSS 混用。
- 同一张图片重复运行用于测延迟稳定性，不等于新增准确率样本，也不能换算为动态手机画面的 FPS。

此次 Pixel 6 上还记录到 Instrumentation 进程处于 `cpuset:/foreground`，可用核心为 0–5；`top-app` 为 0–7。内核报告的 CPU capacity 分别为 0–3 号 160、4–5 号 498、6–7 号 1024，因此本测试没有使用容量最高的两个核心。该结果代表本调试执行通道的调度条件，不能当作手机在 top-app 状态下的峰值算力；也不能假定正式后台服务具有相同调度条件。

数据和原始 OCR 文本可能含个人内容，应放在仓库根已忽略的 `artifacts/`。公开验证报告仅记录去标识的汇总；不要把真实截图或完整 OCR 内容提交 Git。2026-11-28 验证中，聊天截图按用户要求重新采集为 `chat_train_v2.png` / `chat_test_v2.png`，旧聊天图片不用于本轮结果。

来源：[OpenCV](https://github.com/opencv/opencv)、[ONNX Runtime](https://github.com/microsoft/onnxruntime)、[PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR)、[模型分发](https://huggingface.co/SWHL/RapidOCR)。OpenCV、PaddleOCR及此处模型分发为Apache-2.0，ONNX Runtime为MIT（更正早期将依赖统称Apache-2.0的表述）；本模块源码遵循仓库根许可证。
