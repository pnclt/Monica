# 代码来源

`MobiGestures.java` 的两个手势构造函数改编自 IPADS-SAI/MobiAgent 的 `GestureUtils.java`，固定版本为 `4ee794021bb34a8de4d00c52ca8fa6f0065a45ff`，Apache-2.0。修改内容在文件头列明，完整上游许可证随源码及 APK 分发。未导入庞大的 MyAccessibilityService 或设备特定硬编码动作。

中文输入服务的读回、密码字段保护与批量编辑逻辑沿用本仓库 `apps/android/.../AssistantInputService.java`，按项目 GPL-3.0-only 保留；生产通道去掉 ADB Provider 调用，改为手机内服务协作。

本目录之外的项目许可见仓库根 LICENSE；本文件仅记录来源，没有改变根许可证。

## 0.3.0视觉组件

- `AdaptiveMatcher.java`、`OcrEngine.java`提取自本仓库冻结的`vision-benchmark`，按仓库许可复用。新增ROI、精确像素缓存、未读角标排除与手机循环适配，没有导入其他项目的整套Agent。
- OpenCV Android 4.10.0，Apache-2.0；ONNX Runtime Android 1.20.0，MIT。AAR来自Maven Central，准备脚本固定校验SHA256，仅打包arm64-v8a。
- PP-OCRv4 mobile检测／识别ONNX权重沿用RapidOCR分发的PaddleOCR模型，Apache-2.0；字典来自PaddleOCR `release/2.7`。模型、字典的哈希固定于`prepare_vision.py`。
- Apache-2.0与MIT正文保存在APK的`assets/licenses/`。ORT的MIT正文及补充`ThirdPartyNotices`取自本机官方Python分发1.32.0，Android执行的二进制仍固定1.20.0；没有把Python包作为手机运行时。
- 静态图标来自本机已授权的微信截图裁片，只含固定图标。完整个人截图、OCR原文与实验真值不放入源码资源；模型和AAR保存在忽略的`build/`。

来源：[OpenCV](https://github.com/opencv/opencv/tree/4.10.0)、[ONNX Runtime](https://onnxruntime.ai/)、[PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR/tree/release/2.7)、[模型分发](https://huggingface.co/SWHL/RapidOCR/tree/main/PP-OCRv4)。


## 0.6.0 TLS/WebSocket transport

- OkHttp 4.12.0, Okio JVM 3.6.0, Kotlin stdlib/jdk7/jdk8 1.8.21 and JetBrains annotations 13.0, Apache-2.0. Versions, Maven Central URLs, SHA256 and byte sizes are pinned in `relay-dependencies.json`; `prepare_relay.py` verifies bytes before use. These are Java/Kotlin runtime JAR dependencies, not a model or agent framework.
- The OkHttp public-suffix resource carries its upstream NOTICE and MPL-2.0 text. Both are shipped in `assets/licenses/` alongside the Apache license texts. Okio and annotations license declarations were checked in their Maven POMs; standard Apache text is included.
- `assets/relay-dev-ca.pem` is the coordinating developer's public development CA certificate. It contains no private key. Pairing UI explicitly shows this optional private CA, and the dedicated TrustStore still keeps hostname verification. Clear this field for a publicly trusted production relay; do not deploy the debug certificate as a universal trust exception.
- `org.json:json:20240303` is only a host security-test dependency, SHA256 `3cf6cd6892e32e2b4c1c39e0f52f5248a2f5b37646fdfbb79a66b46b618414ed`; it is not in the APK or network dependency list.

## 0.7.0 QR and RSA product transport

- ZXing core 3.5.3, Apache-2.0, pinned Maven JAR SHA256 in relay-dependencies.json. Camera previews are decoded in memory with QRCodeMultiReader, never saved; paste fallback is available. ZXing-LICENSE is shipped in assets/licenses/.
- Product RSA uses Android/JCA providers (Keystore SHA256withRSA/PKCS1 signatures, OAEP explicit SHA256 and MGF1-SHA256); no custom crypto primitive. Cross-language public test vectors remain in tests/build paths and never enter the APK.
- Product release builds exclude the optional environment-bound relay-dev-ca.pem; the connection UI only uses an owner-entered private HTTPS CA.
