# Phone executor relay

## Product console and RSA authentication

Consumer deployments set `product_mode:true`, an explicit `public_base_url`, and
an owner-only persistent `product_private_dir`; the complete default example is
[config.example.json](config.example.json). Product mode disables the legacy
enrollment/token endpoints and never falls back to bearer credentials. Existing
accounts, phones, grants, receipts and event logs remain in place. New phone and
Agent invitations create RSA identities whose trusted server-side credentials
enter the existing account/App/grant/lease/fence checks; internal legacy tokens
are never exposed. Agent invitations exclude the Monica application itself;
owner screenshot operations use a separate internal read-only principal.

The service keeps distinct RSA-3072 signing and enrollment keys in that private
directory. Do not recreate or package these keys on image rebuild. RS256 REST
requests, exact response bytes (including PNG/errors), the 101 handshake and all
WebSocket text frames are signed. Enrollment uses OAEP SHA256/MGF1-SHA256 and
atomic one-use invitations; a fresh proof of identical registration bytes/key
can recover a consumed invitation without another identity/grant. PostgreSQL
atomically tracks request nonces; each channel rejects replay and closes rather
than evict live IDs after reaching its 4096-ID capacity.

First initialize before starting product serving (the output is private):

```text
python -m monica_relay --config PRIVATE_CONFIG product-init --account owner --out PRIVATE_SETUP_JSON
python -m monica_relay --config PRIVATE_CONFIG serve --host 0.0.0.0 --port 8780
python -m monica_relay --config PRIVATE_CONFIG product-setup-reissue --account owner --out NEW_PRIVATE_SETUP_JSON
```

`product-init` defaults to the existing unique account (or creates owner for an
empty database); multiple existing accounts require `--account`. If that account
already has a console owner it returns `no_op:true` without issuing a setup
token. Setup JSON contains a 24-hour one-use `setup_url` with a fragment token,
not a query credential, plus expiry/account/server fingerprint. Reissuing setup
revokes old setup tokens and web sessions and reports setup_required until the
owner finishes. Recovery can reset the owner username/password while preserving
phone/Agent identities and logs. CLI output contains only a generic file-saved
message. Deliver setup JSON through the deployment CMS mechanism, never a
plaintext Actions artifact, console log or ordinary Git file.

Pending recovery blocks password login for that account, including when its
setup token has expired; only completing setup restores login, or the local
administrator can reissue another activation link. Login/setup/reissue serialize
on the account row so an in-flight old-password login cannot survive recovery.

The console serves `/` and explicit `/static/app.js`/`app.css` routes, with CSP,
no-referrer/nosniff and no-store responses. Argon2id passwords require 10–128
characters; setup/login/password work has a two-operation concurrency limit.
Owner sessions use HttpOnly SameSite=Strict cookies, server-side session digests,
12-hour expiry, exact configured Origin checks and CSRF tokens for mutations.
`console_cookie_secure` follows trusted config; HTTP development must explicitly
set it false. Public HTTP browser code, passwords and session traffic are not
encrypted or protected by RSA. Installed clients pin the RSA identity, but RSA
does not make the HTTP website resistant to an active intermediary.

Optional `consumer_apk_path`/`consumer_apk_version` supply `/download/android` and
its metadata route. Missing APKs are reported unavailable. `skill_package_dir`
packages only SKILL.md, requirements and scripts/references; tests, private keys,
hidden state and arbitrary workspace files are excluded. `web_dir` defaults to
the adjacent `monica_relay/web` directory. Capture respects active leases and
allowed foreground apps, returns a normal asynchronous receipt, and its terminal
receipt poll releases the console read lease. Settings, pause, identity revoke,
device/Agent lists, scoped logs and owner PNGs use the real PostgreSQL records.

Product tests use isolated random PostgreSQL schemas, synthetic RSA keys and
shared explicitly TEST-ONLY interop vectors. They verify OAEP/RS256, registration
recovery/concurrency, nonce replay, signed PNG/current grant, 101/WS replay,
console Origin/CSRF/recovery preservation, pause and capture exclusion. These are
protocol/module checks; actual browser, phone and cloud acceptance are separate.

Authenticated `monica.executor.v1` REST/WSS service using real PostgreSQL. The phone initiates the network connection; phone operations do not use ADB. Earlier relay-only versions delegated all model calls to external Agents. The current source also includes an owner-configured managed notification worker that calls model APIs and can submit authorized phone actions. It does not host model weights or treat a queued command as a completed business task.

The ECS deployment also supports an explicitly selected HTTP/WS development edge at `/monica`, as requested for this installation. Set `MONICA_PUBLIC_SCHEME=http`, enable the phone's HTTP test checkbox, and opt the Agent client in separately. The proxy still uses verified native TLS to this service; public credentials and payloads have no transport encryption in that mode. See the [ECS deployment instructions](../../deploy/phone-relay/deploy.README.md). No connection failure automatically falls back to HTTP.

The normative contract is [`contracts/phone-executor/v1/CONTRACT.md`](../../contracts/phone-executor/v1/CONTRACT.md). This implementation provides:

- One-time transactional enrollment, separate device long/short credentials and Agent keys, account/device/App/capability grants, revocation.
- Device WebSocket generations, capability discovery, exclusive device leases with monotonic fences and renewal messages.
- Strict command schema, server-computed stable hashes, duplicate/conflict detection, TTL, queue delivery and durable execution receipts.
- Persistent notification events with contiguous ACK watermarks and per-reader authenticated cursors; Agent App filtering is independent of device transport ACK.
- Authenticated bounded PNG storage/download, validating chunk bounds/CRC/IHDR/IEND without decompressing image data; no public static directory, arbitrary fetch URL, FileResponse or Range parsing.
- Local CLI administration; generated secrets go to the explicitly specified output file, not routine console output.

## Managed Agents and external Skill Agents

The product console now provides both modes. Managed Agents are created disabled,
and saving changes disables the previous configuration until the owner explicitly
enables it again. The owner selects a role, one phone, App packages, capabilities,
notification triggers, optional WeChat reply permission and a model connection.
Role instructions cannot expand grants. `device.read` and `events.read` are basic;
`screen.read` is optional, and `ui.control` requires screen access. Notification-only
feedback does not acquire a screen lease. Agent grants cannot include Monica's
own App.

Model providers are `openai_compatible`, `qwen_native` (explicit text or multimodal
API style), and `codex_bot`. A configured model means the required configuration
exists, not that an API request has succeeded. Secrets are not returned to the
console, bundled into the Skill/APK or included in ordinary logs; preserve the
managed private directory together with the database when moving deployments.
HTTP model endpoints require their own explicit opt-in. Deployment-level trusted
private hosts are an administrator setting, not an editable browser allowlist.

In product mode the managed worker starts with the service and uses a PostgreSQL
leader lock. Creating or enabling an Agent does not prove that worker is healthy.
The console reports actual worker running/leader status, heartbeat and sanitized
error code separately from model configuration and each Agent's last task.
`GET /api/console/managed-agents` supplies `{agents,worker,notification_activity}`;
notification activity is only scoped device/package metadata, latest notification
time and retained count, without notification text. Older or unavailable APIs are
shown as unavailable rather than as zero events.

Only new, eligible system notifications after enabling create runs. WeChat private
messages and group mentions have separate switches; other authorized Apps use the
private/new-notification switch. Missing content, summaries and unmatched triggers
do not create fabricated failed runs. Foreground WeChat conversations may produce
no Android notification. Runs record actual stages, command IDs, reason codes,
timing/usage and saved model feedback. Uncertain outcomes are not replayed.
WeChat sending additionally requires `allow_reply`, screen/control permissions
and the verified chat/input/send adapter; feedback for other Apps remains in the
console rather than being sent to the App.

External Agents retain their independent RSA identities and Skill runtime.
Invitations and `PUT /api/console/agents/{identity}/policy` accept
`{name,role_prompt,grants:[{device_id,packages,capabilities}]}`; the signed
`GET /v2/agent/profile` exposes their current role and grants to the Skill.
Authorized is a permission state, not proof that an external process is running.
General scheduling and long-term memory still belong to that Agent's runtime.

Codex Bot supports two transports. New console configurations recommend
`transport:'relay'` with `bot_identity_id`, selecting an existing non-managed,
non-revoked RSA Agent. Its current grant must cover the target phone, selected
packages, `events.read`, and `screen.read` if screenshots are used. The runtime
actively connects to ECS to claim signed model jobs, so no inbound public port
or model endpoint/API key is needed on the computer. Saving relay mode explicitly
clears any previous model secret. The server remains responsible for validating
the current grant on each request; selection does not create broader rights.

The authenticated console download `GET /api/console/codex-bot.zip` supplies the
standalone active-claim runtime with allowlisted source files, pinned dependencies
and instructions, retaining the required directory layout. It is linked beside
the recommended mode and in the package area. Users can extract it without a
repository clone. The package contains no account state, keys or CLI login;
install and log in to the official Codex CLI in that runtime before starting it.
No inbound public port or transfer of existing login credentials is required.

The managed Agent's `bot_status:{online,last_seen_at_ms}` reports recent polling,
not CLI login or model success. The list also provides scoped `bots` metadata.
An authorized Bot may be offline; a computer-hosted Bot requires that computer
online. It may later move to a cloud runtime with its own independent CLI login,
without copying desktop OAuth credentials to ECS.

`transport:'http'` retains the separately deployed
[OpenAI-compatible bridge](../codex-bot/README.md) with endpoint/key configuration;
older Codex configurations without a transport remain HTTP. Both modes use an
official Codex CLI runtime separate from the current desktop chat. A real model
request has been checked on the local HTTP bridge using synthetic input. The new
active-claim transport and its cloud notification loop still require acceptance;
do not treat that earlier bridge result as end-to-end verification.

## Browser live control

Owner remote sessions use the same exclusive leases as Agents and cannot steal
an active lease. Android MediaProjection requires explicit on-phone system
consent. Stopping capture ends that consent session; a new capture session needs
fresh authorization. The browser supports live JPEG viewing, tap, swipe, back,
guarded text input, local frame pause, fullscreen and exit. Pausing the picture
keeps the lease; exit/navigation releases it, with expiry as the fallback.

The default stream limits are 720 pixels wide and 8 fps. These are configuration
limits, not measured throughput or latency. Frames are kept only as the latest
in-memory JPEG, not archived frame by frame. Coordinates map into the displayed
image, excluding letterbox regions; Android already supplies its current
orientation. Inputs use a fresh native capture and the regular guarded command
path. Request IDs are reserved before phone work; duplicate/uncertain actions
are not resubmitted. A capture receipt is not a successful input receipt.

This phase's managed-worker/live-control source has not yet been deployed to ECS,
and actual continuous phone streaming and the new managed notification loop
remain pending acceptance. Prior [0.7.0 results](../../docs/consumer-delivery-validation.md)
cover the earlier product and do not establish these new features. See the
[technical plan](../../docs/agent-takeover-and-web-control.md) and
[consumer guide](../../docs/consumer-quickstart.md).

## Legacy fixture/service setup

The bearer/bootstrap instructions in this compatibility section are for legacy
regression fixtures. The default configuration example selects product mode;
consumer deployments initialize the product above and use console invitations.

Python 3.12 and PostgreSQL 15+ are required. Dependencies are pinned in `requirements.txt`, with the exact tested environment recorded in `requirements.lock`. Use a project-local virtual environment. Schema migrations are idempotent and currently create the initial schema; this is not a production upgrade/migration manager.

From a clean clone at the repository root:

```powershell
py -3.12 -m venv services/phone-relay/.venv
& services/phone-relay/.venv/Scripts/python.exe -m pip install -r services/phone-relay/requirements.lock
$env:PYTHONPATH = (Join-Path (Get-Location) 'services/phone-relay')
```

Linux equivalent:

```sh
python3.12 -m venv services/phone-relay/.venv
services/phone-relay/.venv/bin/python -m pip install -r services/phone-relay/requirements.lock
export PYTHONPATH="$PWD/services/phone-relay"
```

Create a dedicated PostgreSQL database/role using your database administrator. Do not use a SQLite replacement or a production superuser DSN. Copy `config.example.json` to an ignored/private location and replace every example value. The example contains only fake values; actual passwords, tokens, DSNs, certificates and private keys are not part of the source distribution. The role needs ownership of the relay schema to perform the initial migration; additional test-schema privileges are needed only for the isolated test suite.

Set `PYTHONPATH` to this directory, then run:

```text
python -m monica_relay --config /private/relay-config.json migrate
python -m monica_relay --config /private/relay-config.json bootstrap --account owner --device pixel6 --packages com.tencent.mm,com.monica.agent --out /private/bootstrap.json
python -m monica_relay --config /private/relay-config.json serve --host 192.168.3.18 --port 8780
```

Private configuration contains `database_url`, `artifacts_dir`, `ssl_certfile`, `ssl_keyfile`. A development CA is trusted explicitly by clients, while hostname verification stays enabled. `MONICA_RELAY_DATABASE_URL` can override the database URL. Never print the DSN or the enrollment/Agent tokens. Development artifacts and TLS material must stay under ignored `artifacts/`, not source control.

`bootstrap` creates a new Agent principal/grant and a 5-minute pairing code for a device slot. It refuses an existing output file or silently changing an existing device policy. Re-enrollment replaces old device credentials and invalidates existing leases. `--agent-capabilities device.read,screen.read,events.read` creates a Reader without UI control. `--agent-packages` narrows the Agent's App subset. The device policy remains the supplied `--packages/--capabilities` set.

MVP credential lifetimes are explicit: Agent keys/grants last 7 days, device enrollment credentials 30 days, and device access tokens 10 minutes. The phone reauthenticates for short access tokens; it does not yet rotate the 30-day enrollment credential. Owners must renew Agent access or re-enroll the device as appropriate; this is not an indefinite unattended credential lifecycle. Issuing another bootstrap does not revoke earlier Agent principals automatically.

```text
python -m monica_relay --config /private/relay-config.json revoke --principal PRINCIPAL_ID
python -m monica_relay --config /private/relay-config.json revoke --device DEVICE_ID
python -m monica_relay --config /private/relay-config.json grant-update --principal PRINCIPAL_ID --device DEVICE_ID --packages com.tencent.mm --capabilities device.read,screen.read,events.read
```

`grant-update` is a server-local administrative operation. It permits only a subset of device policy and invalidates that principal's active leases/queued commands before applying the new grant. It does not grant the Agent permission to edit its own rights.

Direct serving requires certificate/key. `--behind-tls-proxy` is an explicit alternative that may bind loopback only and trusts forwarded scheme only from loopback. No insecure LAN-serving switch is provided. Default access logs are disabled to avoid accidental sensitive URL logging. Detailed exceptions and payloads are not included in normal error responses.

## Tests

```text
python -m unittest discover -s services/phone-relay/tests -v
```

Set `MONICA_RELAY_TEST_CONFIG` to a private config path or `MONICA_RELAY_DATABASE_URL`. Tests create a random `relay_test_<uuid>` PostgreSQL schema, run transactions and authorization tests there, and remove only that generated schema. They never clear the main public schema or use a SQLite replacement. The PostgreSQL user needs permission to create/drop those test schemas.

HTTP tests using Starlette's local test client are module-level protocol checks, not real phone or TLS-network evidence. Separate real-device acceptance must record the actual URL/transport, APK, frame hashes and native effects.

The real-PostgreSQL suite includes concurrent enrollment/leases, role and App-scope reduction (including historical OCR receipts), immutable results, duplicate/expired commands, revoke/grant lock ordering, contiguous event ACKs, artifact permissions/corruption and simulated-device WebSocket/renewal framing. None of these simulated device receipts are claimed as physical phone effects.

## Deployment boundaries

The service uses a single ASGI process with asynchronous device connections and PostgreSQL-backed queues. Do not enable multiple ASGI workers and assume their socket dictionaries or live frame buffers are shared. The managed worker's leader lock does not remove that connection-routing restriction. Multiple devices are independent; a single device has one UI owner. Managed notification workers share these leases with browser control and external Agents. General schedules and long-term memory remain separate Agent-runtime concerns.

Current artifact rows have a 24-hour read expiry; physical file/row cleanup and configurable retention/quota administration remain deployment work. Queue timeout/revocation preserves unknown outcomes rather than automatically replaying uncertain actions. Full OAuth/MCP and a two-phase device credential rotation UX are not implemented; local admin re-enrollment/revocation is available.

Starlette `1.10.0` was selected from the official PyPI release metadata and checked against [official release notes](https://www.starlette.io/release-notes/) and [security advisories](https://github.com/Kludex/starlette/security/advisories), including later Host/path and FileResponse Range fixes. It supersedes the initial temporary 0.47.2 dependency used before the implementation was served. Do not downgrade to the temporary development dependency set.

## Private Linux VPS deployment

The following generic systemd/Caddy example is not the installed ECS layout. The existing ECS product uses the separately documented [deployment workflow](../../deploy/phone-relay/deploy.README.md), with the owner-selected HTTP/WS public edge and verified internal TLS. The new managed-worker/live-stream source still needs deployment and acceptance; LAN/TLS and earlier ECS evidence remain recorded in their respective validation reports.

One practical Ubuntu 24.04-style layout is a non-login `monica` service user, source checkout at `/opt/monica`, private config at `/etc/monica-relay/config.json`, and writable artifacts at `/var/lib/monica-relay/artifacts`. Install Python 3.12/venv and a supported PostgreSQL server using the OS/vendor instructions, then install the pinned Python dependencies in the checkout's virtual environment as above. Do not run the ASGI service as root.

Create the database role with an interactive password prompt (avoid a password literal in shell history), for example:

```sh
sudo -u postgres createuser --pwprompt monica_relay
sudo -u postgres createdb --owner=monica_relay monica_relay
```

Configure the actual DSN in the private config file, restrict it to the service owner, and run `migrate` followed by `bootstrap --out` as that owner. The bootstrap output is a secret delivery file, not a web-served file or a GitHub artifact. Limit PostgreSQL to loopback/private access; expose only SSH administration and HTTPS publicly.

For a TLS reverse proxy, set `ssl_certfile` and `ssl_keyfile` to `null` in the **private** service config, and use the loopback-only proxy mode. An example systemd unit at `/etc/systemd/system/monica-relay.service` is:

```ini
[Unit]
Description=Monica phone executor relay
After=network-online.target postgresql.service
Wants=network-online.target

[Service]
Type=simple
User=monica
Group=monica
WorkingDirectory=/opt/monica
Environment=PYTHONPATH=/opt/monica/services/phone-relay
ExecStart=/opt/monica/services/phone-relay/.venv/bin/python -m monica_relay --config /etc/monica-relay/config.json serve --host 127.0.0.1 --port 8780 --behind-tls-proxy
Restart=on-failure
RestartSec=3
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ReadWritePaths=/var/lib/monica-relay

[Install]
WantedBy=multi-user.target
```

Install a maintained Caddy release following its official documentation, point a real domain to the VPS, and use a Caddyfile such as:

```caddyfile
relay.example.com {
    reverse_proxy 127.0.0.1:8780
}
```

Replace the example domain. Caddy handles HTTPS and WebSocket proxying; see its [reverse proxy guide](https://caddyserver.com/docs/quick-starts/reverse-proxy) and [automatic HTTPS requirements](https://caddyserver.com/docs/automatic-https). The ASGI process trusts forwarded scheme only from loopback. Do not expose port 8780 directly in proxy mode or forward untrusted clients to the service with forged TLS headers.

Start the configured service and check the deployed domain's `/health` through normal certificate validation. Then verify unauthenticated control is denied, pair a test device, use an explicitly scoped Agent grant, and repeat device/receipt/notification/failure acceptance over the public network. Rotate/revoke development credentials before deployment. A healthy HTTP endpoint alone does not prove an enabled managed worker, working model credentials or successful notification processing. Verify each separately; external Agent runtimes and scheduled business tasks still require their own deployment.
