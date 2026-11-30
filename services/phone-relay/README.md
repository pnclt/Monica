# Phone executor relay

Authenticated `monica.executor.v1` REST/WSS service using real PostgreSQL. The phone initiates a TLS connection; this module never uses ADB, runs an LLM, sends a WeChat message, or reports a queued command as a completed business task.

The ECS deployment also supports an explicitly selected HTTP/WS development edge at `/monica`, as requested for this installation. Set `MONICA_PUBLIC_SCHEME=http`, enable the phone's HTTP test checkbox, and opt the Agent client in separately. The proxy still uses verified native TLS to this service; public credentials and payloads have no transport encryption in that mode. See the [ECS deployment instructions](../../deploy/phone-relay/deploy.README.md). No connection failure automatically falls back to HTTP.

The normative contract is [`contracts/phone-executor/v1/CONTRACT.md`](../../contracts/phone-executor/v1/CONTRACT.md). This implementation provides:

- One-time transactional enrollment, separate device long/short credentials and Agent keys, account/device/App/capability grants, revocation.
- Device WebSocket generations, capability discovery, exclusive device leases with monotonic fences and renewal messages.
- Strict command schema, server-computed stable hashes, duplicate/conflict detection, TTL, queue delivery and durable execution receipts.
- Persistent notification events with contiguous ACK watermarks and per-reader authenticated cursors; Agent App filtering is independent of device transport ACK.
- Authenticated bounded PNG storage/download, validating chunk bounds/CRC/IHDR/IEND without decompressing image data; no public static directory, arbitrary fetch URL, FileResponse or Range parsing.
- Local CLI administration; generated secrets go to the explicitly specified output file, not routine console output.

## Setup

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

The initial service is a single ASGI process with asynchronous device connections and PostgreSQL-backed queues. Do not enable multiple ASGI workers and assume their socket dictionaries are shared. Multiple devices are independent; a single device has one UI owner. Worker/model/schedule orchestration belongs in an external Agent module.

Current artifact rows have a 24-hour read expiry; physical file/row cleanup and configurable retention/quota administration remain deployment work. Queue timeout/revocation preserves unknown outcomes rather than automatically replaying uncertain actions. Full OAuth/MCP and a two-phase device credential rotation UX are not implemented; local admin re-enrollment/revocation is available.

Starlette `1.10.0` was selected from the official PyPI release metadata and checked against [official release notes](https://www.starlette.io/release-notes/) and [security advisories](https://github.com/Kludex/starlette/security/advisories), including later Host/path and FileResponse Range fixes. It supersedes the initial temporary 0.47.2 dependency used before the implementation was served. Do not downgrade to the temporary development dependency set.

## Private Linux VPS deployment

These are deployment instructions, not evidence of an existing VPS deployment. The verified development service currently uses a private LAN, a development CA and real PostgreSQL. No VPS credentials or production DNS were supplied for this iteration.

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

Start the configured service and check the deployed domain's `/health` through normal certificate validation. Then verify unauthenticated control is denied, pair a test device, use an explicitly scoped Agent grant, and repeat device/receipt/notification/failure acceptance over the public network. Rotate/revoke development credentials before deployment. A healthy relay alone does not run an Agent worker or scheduled business tasks; those are separate components.
