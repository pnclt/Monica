# Frozen integration contract: monica.executor.v1

2026-11-30, integration baseline 1. All implementers must use these exact paths/fields; discuss changes with the coordinating agent before changing wire format. `command.schema.json` and `protocol.json` are normative. Strict finite JSON; reject duplicate keys, unknown command fields and code/shell expressions. No model calls on phone. All times UTC epoch milliseconds, coordinates normalized to original full screenshot.

## Auth and API

Production HTTPS/WSS. Development uses an owner-supplied trusted local CA/certificate, still verifying certificate and hostname. No trust-all or disabling hostname verification. Secrets in Authorization header or designated TLS enrollment/token bodies, never URLs/logs/CLI arguments. Agent and device credentials are separate opaque random secrets with server-side digests. Scope by account/device/packages/capabilities. No unauthenticated control endpoints.

- Admin CLI (server-local) creates account, device slot + one-use 5-minute pairing code, Agent identity/key/grants, and revokes credentials. Write generated secrets into an explicitly specified ignored file; do not print them in routine tool output.
- `POST /v1/enrollment/claim`: `{protocol,pairing_code,install_id,device_name}` -> `{protocol,account_id,device_id,device_credential,credential_expires_at_ms}`. One-use code consumed transactionally.
- `POST /v1/device/token`: `{protocol,device_id,device_credential}` -> `{protocol,device_id,access_token,expires_at_ms,policy_version,allowed_packages,capabilities}`. Device credential can only exchange tokens; device access tokens cannot use Agent routes.
- Agent bearer endpoints: `GET /v1/devices`, `GET /v1/devices/{id}/capabilities` (returns `protocol,commands,permissions,online`), `GET /v1/devices/{id}/events?after={opaque_cursor}` -> `{events,next_cursor,gap}`.
- `POST /v1/devices/{id}/leases`: `{job_id,target_package,ttl_ms}` -> lease below. `POST .../leases/{lease_id}/renew`: `{ttl_ms}` -> lease. `DELETE .../leases/{lease_id}` -> closed receipt. Lease bound to Agent/job, max90s per renewal, target package must be granted. Session ID equals lease ID for this baseline. `device.read/screen.read/ui.control` are separate capabilities; image read permission alone never permits input/tap.
- `POST /v1/devices/{id}/commands`: exact schema -> accepted command summary. Client MUST NOT supply fence; Relay attaches it after checking current lease. `GET .../commands/{command_id}` returns `{command_id,device_id,delivery_status,execution_status,result,error}`. Initial accepted is only queue acceptance. Cancel: `POST .../commands/{command_id}/cancel` body `{}`. Preserve immutable known terminal receipts; timeouts do not imply no action.
- Agent image: `GET /v1/devices/{id}/artifacts/{artifact_id}` authorized PNG; owner/package checks.
- Device image upload: `POST /v1/device/artifacts`, device access bearer, `Content-Type:image/png`; headers `X-Frame-Id`, `X-Frame-Sha256`, `X-Artifact-Package`. Verify PNG/hash/limits; response `{artifact_id,sha256,width,height}`. No arbitrary fetch URL.
- Standard error `{error:{code,message,retryable:false}}`. HTTP401 invalid/expired/wrong role,403 insufficient rights,404 wrong-device ownership/nonexistent resource,409 lease/hash conflict,422 malformed command,503 offline. Do not include credentials or raw exception internals.

Lease representation: `{lease_id,session_id,fence,expires_at_ms,policy_version,target_package,allowed_packages,capabilities}`. Fence is a persistent monotonic integer per device. Revocation invalidates lease and queued commands; outgoing commands checked again at dispatch. Same command ID+same canonical JSON returns existing result; different content ->409. Never replay unknown actions.

## Device WebSocket

`WSS /v1/device/connect`, Authorization: Bearer device access token. Token identifies device; no device ID trusted from URL. JSON text frames, control<=256KiB; event batch<=1MiB. PNG via HTTP. Heartbeat ~25s, stale~75s. Token expiry/revocation closes authenticated session; reconnect obtains new token. Endpoint accepts only device access token.

1. Relay sends `{type:"hello",protocol,device_id,connection_generation,server_time_ms,policy_version}`. Generation is monotonically increased in DB; one active connection per device. Old connection cannot upload later receipts or events as current.
2. Phone sends `{type:"capabilities",protocol,commands:[supported_names],permissions:{...},install_id,execution_epoch}`. Advertise actual implemented handlers only. No fake rule or UI capabilities.
3. Relay sends `{type:"command",protocol,connection_generation,lease:{...},command:{...}}`.
4. Phone validates generation/lease/local policy/TTL, then replies receipts below. Persist command ID/hash before Android submission. Same-ID duplicate returns prior receipt without another action.
5. `{type:"ping",nonce}` -> `{type:"pong",nonce,server_time_ms}` in either direction (phone pong includes device_time_ms instead). Receiver can also send ping on idle. Heartbeats do not renew UI lease.
6. Relay `{type:"lease_revoked",protocol,session_id,fence,reason}` invalidates matching session and future actions. `{type:"cancel",protocol,command_id}` requests cancellation. Already-submitted gesture may complete: return uncertain/submitted truthfully.
7. Successful HTTP lease renewal also pushes `{type:"lease_updated",protocol,lease:{...}}`. Phone updates expiry only for a still-valid matching session/fence; never resurrects an expired/revoked session. Expired lease requires new acquisition/fence and observation, even when an old renewal arrives late.

Device receipt: `{type:"receipt",protocol,connection_generation,command_id,session_id,fence,receipt_seq,execution_status,result,error,device_time_ms}`. Error null or standard inner error. Result is object. `receipt_seq` monotonic per command; stale/non-current connection or lease results cannot overwrite a newer task. Delivery becomes acknowledged upon first valid receipt. `dispatched` means submitted to Android, never merely sent through WSS.

Capture/observe result: `{frame:{frame_id,sha256,width,height,package,captured_at_ms,artifact_id},execution_epoch,perception:{...}}`. `capture` may omit perception; observe respects include_content. Unknown page still has original artifact. A fresh execution frame is required; if planning source frame is old, recapture and compare using existing FrameComparison before a coordinate/input action. If changed return page_changed, never blind-retry. Preserve source file as needed without retaining old Bitmap objects.

`app.open` only launches lease target package, then reports actual foreground match. `notification.open` requires an active notification for that package. `input_text` preserves existing draft unless exact expected_previous_text is explicitly provided; password restrictions remain. Opening own package is permitted if granted for fixture tests. No implicit WeChat-only model workflow.

Events: phone `{type:"events",protocol,install_id,events:[{event_id,local_seq,raw:{...}}]}`; server persists then sends `{type:"events_ack",protocol,install_id,acked_seq}`. ACK is highest contiguous persisted seq, not maximum received over gaps. local_seq is persistent per install; phone deletes only ACKed rows. Duplicate event IDs do not trigger duplicate events. Existing notification parser raw event structure remains unchanged. No existing-notification replay as new posts.

## Runtime and limits

Live UI commands require a valid lease even with a valid token. New session/fence/connection or local stop invalidates old frame/epoch. Single device: exclusive UI owner across observe/think/act; multiple devices execute concurrently. Do not re-arm PhoneController for a second reader and overwrite first scope. Main-thread native actions, separate network/DB worker, bounded serial vision worker.

No APK inbound HTTP endpoint; phone initiates network. Relay is real PostgreSQL for integration. Single ASGI process is acceptable with async connections; do not claim multi-process routing via a local socket dictionary. Dependencies pinned and documented. No arbitrary ADB/shell in runtime. ADB only setup/build/readback; record tests accurately as loopback reverse/LAN/TLS/public-cloud as applicable.

First integration acceptance: device enrollment + auth + grant, real notification event, lease, app.open/observe, PNG download, native tap/swipe/input/back in own fixture, durable receipts, duplicate/expiry/wrong-role/Reader rejection, local stop, two simulated connections concurrency plus Pixel6. WeChat navigation/read-only allowed; no messages to other people in current acceptance. External model/worker and scheduled business tasks can follow once tool chain is genuinely operational.
