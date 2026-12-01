# RSA v2 与业务接口

认证monica.auth.v2；命令、租约、回执、frame、事件仍为monica.executor.v1 baseline1。包内[命令Schema](command.schema.json)、[协议常量](protocol.json)约束业务字段。没有Bearer/token-file入口或认证回退。

MONICA2邀请固定服务端RSA签名公钥DER SPKI的SHA256。客户端验证 /v2/identity profile RS256 proof后信任签名/加密公钥与时间。本机生成RSA3072，注册OAEP SHA256/MGF1SHA256加密邀请与注册bytes哈希，客户端proof绑定注册和ciphertext。私钥不上传；丢回复只能显式恢复同key/注册digest。

REST使用Authorization: MonicaRSA compact-JWS，RS256及monica-request+jwt；绑定method、去部署prefix的application path+原query、原body哈希、audience、45秒窗口和UUID JTI。成功/错误/PNG响应必须有X-Monica-Response，核对固定服务端key、audience、request_jti/status/body hash及时间，拒绝响应JTI重放。无签名或不符先停止，不解析正文、不降级或重试动作。

默认HTTPS保持CA/hostname校验；显式HTTP仍为明文且不保护网页代码/登录。所有模式拒绝redirect。Agent客户端不建立WS，设备签名通道由Android实现。

| 方法与application path | 含义 |
|---|---|
| GET /v1/devices | 可见设备/在线 |
| GET /v1/devices/{id}/capabilities | 实际commands/permissions/allowed_packages |
| GET /v1/devices/{id}/events?after={cursor} | events/next_cursor/gap |
| POST /v1/devices/{id}/leases | job_id/target_package/ttl_ms，最长90秒 |
| POST .../leases/{lease}/renew / DELETE .../leases/{lease} | 延长有效租约/释放 |
| POST /v1/devices/{id}/commands | 单次提交固定Schema |
| GET .../commands/{command} / POST .../commands/{command}/cancel | 原ID查询/取消 |
| GET /v1/devices/{id}/artifacts/{artifact} | 签名PNG并核源SHA |

路径在固定server_url后拼接，保留可选/monica；签名htu不含部署prefix。命令字段protocol/command_id/device_id/session_id/issued_at_ms/expires_at_ms/name/parameters/preconditions不变，session等于lease ID，fence由Relay供应。tap/swipe/back/input_text保留原frame ID/SHA/包名/epoch；坐标属于全屏原图，守卫、锁屏、撤权、草稿/密码保护不变。实际capabilities为上限，schema出现规则名不代表已实现。

Delivery queued/sent/acknowledged；execution accepted/prepared/dispatched/executed或failed/expired/cancelled/unknown。dispatched表示提交Android，executed不等于业务成功。已认证错误只保留已知code/status，不回显原message/body；401/403/409/422/503同样先验签。

CLI退出0为客户端成功（可能仅accepted），1为校验/签名/API/网络/等待错误，2为非executed终态。以receipt和新观察决定下一步，查询不重新POST，保留原command ID。
