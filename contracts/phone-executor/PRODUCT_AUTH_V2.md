# Monica product interface and RSA authentication v2

Implementation contract for the consumer console, Android connection app and Agent Skill. Business commands, leases, receipts, frames and events retain `monica.executor.v1`. This document adds account UI and `monica.auth.v2`; it does not move planning into the phone or Relay.

## Deployment and boundary

The owner explicitly selected public HTTP on 2026-12-01. `/monica/` becomes the authenticated console entry; `/monica/v1/...` business routes retain their meanings. The proxy strips `/monica`. Installed clients pin the server RSA identity and authenticate messages; HTTP content, login/session traffic and downloaded browser code are not protected by HTTPS. Display this boundary in console onboarding/settings and phone connection details. Never claim RSA makes the HTTP website safe from an active intermediary. No automatic protocol downgrade or bearer fallback.

## Keys and initialization

- Relay retains separate RSA-3072 signing and RSA-3072 enrollment-decryption keys in private server storage. Standard JWS `RS256` is the signing algorithm (RSA PKCS#1 v1.5 **signatures**, SHA-256); enrollment encryption is RSA-OAEP with SHA-256 and MGF1-SHA-256, empty label. Do not use PKCS#1 v1.5 encryption. Use vetted cryptographic libraries/providers.
- Android generates its signing key inside Android Keystore; its private key is not exported. Agent generates a local RSA-3072 private key in its private state directory. Neither uploads its private key.
- `server_key_id` is lowercase SHA256 of DER SubjectPublicKeyInfo of the Relay signing public key. Invitations pin this fingerprint. Public keys use PEM SubjectPublicKeyInfo, RSA modulus 2048–4096 bits, exponent 65537.
- User starts at console setup/login, adds a phone, and scans or pastes one connection code. Agent connection is separately authorized by the console and has its own key/role/App grants.
- Connection code is `MONICA2.` followed by unpadded base64url UTF-8 JSON: `{version:2,server_url,server_key_id,invitation_token,role:"device"|"agent",allow_insecure_http:boolean}`. `server_url` includes an optional deployment prefix and excludes `/v1`. Invitations are one-use, five minutes, account/role/scope bound, and are never logged. A QR encodes this same string. An authenticated console can also download an Agent invitation file with these fields.

## Public identity and key registration

`GET /v2/identity` returns `{protocol:"monica.auth.v2",profile_b64,proof}`. Decoded `profile_b64` is exact UTF-8 JSON bytes containing `{server_key_id,signing_public_key,encryption_public_key,server_time_ms}`. `proof` uses header `{alg:"RS256",typ:"monica-bootstrap+jwt",kid:server_key_id}` and Relay-signed claims `iss=server_key_id,aud="monica-bootstrap",iat,exp,jti,body_sha256=SHA256(decoded profile bytes)`. Check the pinned fingerprint before trusting the key/proof/time.

`POST /v2/register` accepts:

```text
{protocol:"monica.auth.v2", registration_b64, invitation_ciphertext, proof}
```

Decoded registration bytes are UTF-8 JSON `{role,name,public_key,install_id}`. `install_id` is a persistent client UUID. The RSA-OAEP ciphertext contains UTF-8 JSON `{token:invitation_token,registration_sha256:SHA256(registration bytes)}` (bounded to the key's plaintext limit). Registration `proof` is signed by the new client private key: header `{alg:"RS256",typ:"monica-register+jwt",kid:client_public_key_fingerprint}`, claims `{iss:client_public_key_fingerprint,sub:client_public_key_fingerprint,aud:server_key_id,iat,exp,jti,body_sha256:SHA256(registration bytes),invitation_sha256:SHA256(ciphertext bytes)}`.

Validate the signature, exact payload hash, decrypted invitation binding, role, expiry and atomic consumption before creating identity/policy. The reply is signed as below and contains `{protocol,identity_id,role,account_id,device_id,allowed_packages,capabilities,server_key_id,server_time_ms}`; `device_id` is null for an Agent with per-device grants. No reusable bearer secret is returned. A fresh proof for the **same** already-consumed invitation/public key/registration digest may recover the same registration result without re-enrolling or issuing new grants; a different key/digest must fail. Revoked identities cannot recover.

## Signed REST requests

Existing `/v1/...` business routes accept `Authorization: MonicaRSA <compact-JWS>` in product mode. Header is `{alg:"RS256",typ:"monica-request+jwt",kid:identity_id}`. Claims are:

```text
{iss:identity_id,sub:identity_id,aud:server_key_id,iat,exp,jti,
 htm:UPPERCASE_METHOD,htu:APPLICATION_PATH_WITH_RAW_QUERY,body_sha256:LOWERCASE_HEX_SHA256_RAW_BODY}
```

JWT times are integer Unix seconds, `exp-iat` at most 60 seconds, clock tolerance at most 5 seconds; require every field. `jti` is a fresh UUID. `htu` excludes the deployment prefix: `/v1/devices/...`, not `/monica/v1/...`. Hash raw request bytes before JSON interpretation; GET uses the empty-byte SHA256. Use server-signed bootstrap time to establish client offset when needed. Reject wrong role/audience/key/algorithm/body/method/path/time, revoked identities and replay. PostgreSQL atomically consumes `(identity_id,jti)` until expiry; purge expired nonce rows, never evict live replay protection to admit more traffic. Apply current account/device/App/capability grants and leases after identity authentication.

Product PNG upload uses `POST /v1/device/artifacts?frame_id=UUID&frame_sha256=HEX&package=ANDROID_PACKAGE`, with the raw PNG as body. All three metadata values are covered by the exact signed raw-query `htu`. Require exactly those query fields without duplicates in product mode; do not take authoritative frame metadata from unsigned `X-Frame-*`/`X-Artifact-*` headers. Explicit legacy mode retains its original header form for old fixtures. Content-Type remains `image/png`; validate the PNG and its declared SHA256.

RSA identities use the existing business authorization path through a server-created trusted credential object; they never expose an internal legacy token. Product deployment disables legacy enrollment/token/bearer access. Legacy mode may remain explicit for old regression fixtures, never as an authentication fallback.

## Signed REST responses

Authenticated RSA responses include `X-Monica-Response: <Relay JWS>`, header `{alg:"RS256",typ:"monica-response+jwt",kid:server_key_id}`. Claims: `{iss:server_key_id,aud:identity_id_or_registration_fingerprint,iat,exp,jti,request_jti,status,body_sha256}`. Hash the exact response bytes, including PNGs. Clients verify the pinned key, request binding, status, expiry and body hash before consuming data. Preserve structured authenticated error codes; an unsigned/unverifiable response is an authentication/transport error, not a reason to downgrade. Never retry uncertain native mutations automatically.

## Signed device WebSocket

The path remains `/v1/device/connect`; the HTTP GET handshake carries the same RSA request proof. Its `jti` is the channel ID. Each **text frame** is a compact JWS, not an unsigned JSON object. Header `{alg:"RS256",typ:"monica-ws+jwt",kid:sender_identity}`. Claims `{iss:sender_identity,aud:recipient_identity,iat,exp,jti,channel_id,data}`. Server identity is `server_key_id`; device identity is `identity_id`. `data` is the existing v1 message object, including hello/generation, capabilities, commands, leases, events/ACKs, receipts and pings. Both sides verify before dispatch, require their current channel ID and reject repeated message JTIs. Keep at most 4096 live message IDs per channel, expire old IDs, and reject/close on capacity rather than discard live replay protection. Bound decoded messages to 1 MiB and encoded frames to 2 MiB. Reconnect creates a new channel; persist semantic outbox/ledger data and re-sign it for that channel without re-executing uncertain actions.

The product hello additionally carries `control_paused:boolean` for the server-side owner pause. When that value changes, the server sends signed `data:{type:"control_policy",protocol:"monica.executor.v1",control_paused:boolean}`. The phone displays this independently of its persistent local pause; only the workbench can clear the server pause. Device capabilities `permissions.control_paused` continues to describe **local** pause only, so server recovery cannot become stuck behind its own reflected state. Capabilities also refresh actual `foreground_package`, accessibility, notification access and input-method state on change. These reports select a candidate scope; native execution still checks actual current state.

## Console account/session API (not Agent or device credentials)

All paths below are application paths under `/api/console`. Owner accounts use Argon2id password hashing; opaque HttpOnly SameSite=Strict session cookies, server-side session digests, CSRF header on authenticated mutations, and exact configured Origin checks. HTTP sessions are explicitly insecure in transport; `Secure` follows trusted deployment configuration, not forwarded headers. Login errors do not disclose account existence. Rate-limit login/setup. No built-in public/default password.

- `GET /api/console/bootstrap` → `{product_name,version,setup_required,public_base_url,transport,server_key_id}`.
- `POST /api/console/setup` `{setup_token,username,password}` → session cookie + session shape. Setup token is server-local/CMS-delivered, one-use, at most 24 hours; fragment-based activation URL avoids URL logs and is removed from browser history after reading. Only the server-local administrator can reissue setup. Initialization/recovery must not erase phone/Agent identities or logs.
- `POST /api/console/login` `{username,password}` → cookie + `{user:{username},csrf_token}`.
- `GET /api/console/session` → `{user:{username},csrf_token}` or 401. `POST /api/console/logout` revokes session.
- `POST /api/console/password` `{current_password,new_password}` revokes other sessions.
- `GET /api/console/devices` → `{devices:[{device_id,name,online,last_seen_ms,permissions,commands,allowed_packages,control_paused,active_lease,connection_type:"rsa"|"legacy"}]}` scoped to owner account. Legacy connections remain available as historical records; normal device/Agent onboarding lists RSA phones.
- `POST /api/console/device-invitations` `{name,allowed_packages}` → `{invitation_id,connection_code,expires_at_ms,qr_svg}`. Initially support friendly WeChat selection plus internal read-only/executor scope; never require typing package names in normal UI. Android may report installed app labels/inventory and foreground package in signed capabilities for owner display; metadata does not grant itself permissions.
- `POST /api/console/agent-invitations` `{name,device_ids,mode:"read"|"control"}` → same invitation shape. Agent grants are subsets of the chosen devices' policy.
- `GET /api/console/agents` → `{agents:[{identity_id,name,created_at_ms,last_seen_ms,revoked,grants}]}`. A recent request is not a permanently running Agent.
- `POST /api/console/identities/{identity}/revoke` → `{revoked:true}`. Also close leases and disconnect affected device channels.
- `POST /api/console/devices/{device}/pause` `{paused:boolean}` → `{paused}`. Server prevents new remote commands while paused, revokes leases and informs the phone. Phone local pause is independently persistent and cannot be overridden by an Agent.
- `POST /api/console/devices/{device}/capture` `{}` → command receipt/command ID. Use an internal, owner-scoped read-only actor and ordinary lease/command path. Respect an active Agent lease; never silently take control. Return an actionable conflict if foreground is outside allowed scope.
- `GET /api/console/commands/{command}` → receipt/details within owner account.
- `GET /api/console/logs?device_id=&status=&before=&limit=` → `{items:[{command_id,device_id,device_name,agent_name,name,target_package,issued_at_ms,delivery_status,execution_status,error,artifact_id}],next_cursor}`. Default show summaries, not all message/input bodies.
- `GET /api/console/artifacts/{artifact}` → owner-scoped PNG, no public screenshots.
- `GET /api/console/skill.zip` → ready-to-use Skill package without private keys; Agent invitation is downloaded separately at creation.
- Public `/download/android` → current signed consumer APK, version/hash metadata available in bootstrap or a small public download metadata route. APK contains no user keys/invitations/private debug data.

Console mutations send `X-Monica-CSRF`; frontend requests use same-origin credentials. Normal UI is Chinese: Overview, Phones, Execution logs, Agent access, Settings. Show device/server/Agent states separately. Mobile normal UI is Welcome/connect → explain/enable permissions → Connected/Paused + allowed apps + recent activity; developer tools move behind Advanced. A screenshot button shows the real returned PNG, not a simulated preview. Logs and empty/error/loading/offline states must be real.

## Interoperability and delivery checks

Share deterministic test vectors for SPKI fingerprints, RS256 registration/REST/response/WS verification and OAEP SHA256+MGF1-SHA256 across Python and Android. Test tampering, wrong role/audience, wrong server pin, replay/concurrent invitation use, revocation and session/CSRF isolation, plus existing command safety regressions. Validate real console login, visible Pixel 6 status/logs, consumer phone onboarding, fresh Agent Skill registration and a real signed capture end-to-end on ECS. User instructions start at the web URL and initialization flow, not deployment scripts.

References: [JWS](https://www.rfc-editor.org/rfc/rfc7515), [JWA](https://www.rfc-editor.org/rfc/rfc7518), [PyJWT verification](https://pyjwt.readthedocs.io/en/stable/api.html), [cryptography RSA](https://cryptography.io/en/latest/hazmat/primitives/asymmetric/rsa/), [Android Keystore](https://developer.android.com/reference/android/security/keystore/KeyGenParameterSpec).
