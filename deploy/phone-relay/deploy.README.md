# ECS Relay deployment

## Product workbench (0.7.0)

The public entry `/monica/` is now the owner login/setup UI. Start with the
[consumer guide](../../docs/consumer-quickstart.md); `/health` and command APIs
remain engineering endpoints. Public HTTP is the owner's explicit choice.
Installed phone/Agent clients pin the server RSA fingerprint and sign REST and
WebSocket messages; HTTP website code, login/session traffic and business
contents remain plaintext. RSA is not transport encryption.

Product deployment sets `product_mode=true` and disables legacy bearer pairing
and token endpoints. Durable server signing and enrollment-decryption keys live
in `/opt/monica-relay/data/product-private`, UID 10001, outside the image. Do not
delete or replace this directory during an update: existing clients pin its
identity. PostgreSQL continues to hold device/account/grant/command state.

The first product deployment calls `product-init` for the existing `owner`
account and returns a one-use owner setup link only inside `setup.enc`, CMS
encrypted to `MONICA_BOOTSTRAP_RECIPIENT`. No default password is installed.
Initialization does not remove earlier devices or logs. An administrator can
dispatch the same workflow with operation **`console-setup`** to reissue setup
for account recovery. Reissuing invalidates web sessions; the owner sets their
new username/password through the link. Existing RSA identities and execution
history remain. The setup fragment is removed by the browser and expires in
24 hours; it must be delivered privately.

The signed consumer APK is staged in an unpublished GitHub draft release.
Repository variables `MONICA_APK_ASSET_ID` and `MONICA_APK_SHA256` pin its exact
bytes. The release operator provides a short-lived URL for that single asset in
the encrypted `MONICA_APK_DOWNLOAD_URL` repository secret before deploying. The
Actions token stays read-only; no owner token or repository write permission is
given to the deploy job. Expired URLs fail closed and must be refreshed by the
release operator. The runner does not forward
that token to the release asset host, verifies SHA256, and transfers the APK
over SSH alongside the curated payload. The APK contains neither signing
private keys nor invitations. ECS serves it from its dedicated read-only
download mount. Phone updates retain the installed signing certificate and
local data. Signing keystores and passwords are never committed.

The Skill is included in the image using only `SKILL.md`, `requirements.lock`,
`scripts/` and `references/`; `/api/console/skill.zip` additionally requires an
owner session and excludes caches, tests, private files and state. One-use Agent
invitations are issued separately by the workbench.

This reviewed installation targets the inspected ECS, not a generic server:
Alibaba Cloud Linux 3, Docker 26, existing `badminton-web` Nginx 1.28 container,
and its existing directory mounts. Host Python 3.6 only generates configuration;
the Relay runs in Python 3.12. No Compose plugin, host PostgreSQL or host Nginx is
required or installed. The existing application containers/MongoDB are never
recreated, restarted, queried or modified. Only the proxy gets a config test and
graceful reload, plus an additional isolated network connection.

Python/PostgreSQL pulls and the curated-source Relay image build run on the
Actions runner. A compressed `docker save` archive streams over native SSH to
`docker load` on ECS; no SSH key is part of either archive. ECS verifies all three
portable image config digests against runner evidence and never pulls/builds from a registry; every
server-side `docker run` uses `--pull=never`. The temporary image bundle/context
are removed by the runners EXIT trap and are not uploaded as artifacts.
`console-setup` operations skip pull/build/save/load and reuse deployed images.

For later deploys the runner still creates the original full three-image archive
and derives all portable config/architecture/rootfs evidence from it. A bounded
read-only SSH query examines only the two exact Python/PostgreSQL image tags
(Id, OS, architecture, rootfs); metadata stays in runner-private files, with a
10 MiB parse limit. Only when both exactly match does it additionally create and
send an ordinary Relay-only `docker save` archive. That archive still contains
the Relay images required base layers, so it is not assumed to be a few MiB.
Missing/partial/mismatched/timed-out cache queries use the original full bundle.
The remote final verification always checks all three images and fails closed
if tags changed after the cache query. First-install and bootstrap behavior are
unchanged. Integer `full_bundle_bytes`/`selected_bundle_bytes` are logged and
included in delivery image-version metadata for measuring actual savings.

## Trigger and secrets

`.github/workflows/monica-ecs-deploy.yml` runs on the listed branch/path pushes,
or `workflow_dispatch` when GitHub permits dispatch for the published workflow.
Review before pushing: this workflow performs a deployment. `deploy-request.json`
selects `deploy` for a push; changing its public `request_id` creates
a new request without changing service code. For ordinary source deployment the
operation should remain `deploy`; `console-setup` is explicit owner recovery.

Required repository secrets are `SERVER_HOST` and `SERVER_SSH_KEY`. Optional
variables are `SERVER_USER` (root), `SERVER_PORT` (22), `MONICA_PUBLIC_HOST` (host
parsed from SERVER_HOST), `MONICA_PUBLIC_SCHEME` (`https` by default, explicit
`http` for owner-selected development), and `SERVER_KNOWN_HOSTS` (or the same-named secret).
The existing `MONICA_BOOTSTRAP_RECIPIENT` variable must be a valid public X509
RSA encryption certificate. Private recipient/SSH/CA keys are never uploaded.
SSH uses strict pinned known_hosts when configured; without it the first contact
uses accept-new. The observed known_hosts is returned only as CMS ciphertext so
the owner can independently verify and pin it for later runs.

## Isolation and TLS

- `monica-pg`: PostgreSQL 17, named persistent `monica-relay-pg17` volume, internal
  `monica-relay-db` network; no published database port.
- Separate random file-based PostgreSQL admin/application passwords. The admin
  role is `monica_admin`; Relay uses `monica LOGIN NOSUPERUSER NOCREATEDB
  NOCREATEROLE NOREPLICATION`, owner of `monica_relay`. SQL/password diagnostics
  are suppressed and passwords never enter command arguments or Docker Env.
  A real authenticated query verifies the application role before migration.
  Existing volume passwords are never reset; missing original files fail closed.
- Relay: non-root UID/GID 10001, read-only rootfs, dropped capabilities, bounded
  tmpfs and artifact bind directory; 384 MiB memory limit, as for PostgreSQL.
  PostgreSQL shared_buffers=64MB, max_connections=30, work_mem=2MB.
- Native Relay TLS listens on container 0.0.0.0:8780 with **no host port publish**.
  Relay and existing proxy alone join `monica-relay-edge`.
  The proxy validates a separate internal CA and `monica-relay` SAN over HTTPS.
  `--behind-tls-proxy` and untrusted forwarded scheme headers are not used.
  Nginx 1.28 uses a shared-zone upstream with Docker DNS `127.0.0.11` and
  `server ... resolve`; Relay absence/DNS changes do not prevent the shared
  business proxy from starting. Only Monica requests become unavailable, and
  updated addresses are followed dynamically. The upstream group retains a
  trailing-slash proxy URI for prefix stripping and explicit TLS name
  `monica-relay`. This uses the open-source functionality available since 1.27.3,
  as documented in the [official upstream server reference](https://nginx.org/en/docs/http/ngx_http_upstream_module.html#server).
- New `sites-enabled/monica-edge.conf` provides HTTPS 443 solely for `/monica/`,
  stripping that prefix and supporting WebSocket Upgrade. Other paths are 404.
  Existing port 80/business routes remain. One marked include is appended to
  `badminton-routes.conf` to reject HTTP `/monica` and `/monica/` with 404, so
  plaintext credentials cannot be forwarded into the other application.

## Explicit HTTP development mode

Set repository variable `MONICA_PUBLIC_SCHEME=http` and run an ordinary `deploy`
operation to enable HTTP/WS for the existing port-80 `/monica` routes. The same
dedicated snippet then includes the Monica proxy routes instead of returning
404; every other existing business route is preserved. Prefix stripping and
WebSocket Upgrade remain active, and Nginx still verifies the separate native
HTTPS/WSS upstream CA and SAN. Relay TLS enforcement is unchanged and forwarded
scheme headers are not trusted. HTTPS remains the default; switching the variable
back to `https` and deploying restores the HTTP 404 guard.

HTTP/WS has no transport encryption: credentials, notifications and screenshots
traverse the public connection in plaintext. This mode requires explicit client
opt-in (`allow_insecure_http=true` on Android; Agent client flag
`allow_insecure_http=True`, `--allow-insecure-http`, or
`MONICA_ALLOW_INSECURE_HTTP=1`). It does not need an edge CA for pairing and never
follows an automatic HTTPS downgrade. Deployment metadata and encrypted bootstrap
include the selected `base_url`, `public_scheme`, `allow_insecure_http` and
`tls_mode=plaintext-development`. Internal TLS certificates remain in use.

Bootstrap-only refresh reuses the last successfully installed endpoint even if
the current repository scheme/host variables differ. A variable change needs an
ordinary deploy before a refresh can advertise it. Ordinary updates retain the
existing bootstrap-created marker; request a separate bootstrap-only refresh
when a new five-minute pairing code is needed.

With no supplied public domain/certificate, this creates a **development private
CA**, not a publicly trusted certificate. CAs last 3650 days, leaf certificates
397 days; existing CAs persist across redeployment. Actual expiration and resolved
Python/PostgreSQL image digests appear in delivery metadata. Trust edge-ca.pem
explicitly with normal hostname/SAN verification in the phone and Skill. Later
public TLS/domain changes require an explicit reviewed configuration update.
TLS generation uses a self-contained OpenSSL req/extension configuration rather
than combining system v3_ca defaults and `-addext`. The latter duplicated CA
extensions on the inspected OpenSSL 1.1.1 host, causing issuer verification
failure; OpenSSL 3 behavior may differ. Cached CA/leaf certificates must pass
unique BasicConstraints/KeyUsage/SKI/AKI checks, key matching, expiry checks and
strict self-chain or server-chain/purpose/SAN verification. Invalid public CA
certificates are backed up and re-signed with the original private key. A
parseable CA certificate whose key does not match is rejected. Invalid leaf
certificates are backed up and re-signed with retained leaf keys; valid leaves
are reused. Backups of certificates/keys stay under root-only private storage.
The actual local OpenSSL regression exercises chain verification, independent
config behavior, controlled CA repair without key rotation, cached valid leaf
reuse, wrong-SAN repair and mismatched-CA-key rejection. It does not replace the
separate real ECS OpenSSL 1.1.1/phone acceptance checks.
Image tags select the current Python 3.12/PostgreSQL 17 patch series; actual image
digests are recorded, while Python dependencies are exactly locked in source.
Runner-resolved RepoDigests are retained in image metadata even where `docker
load` leaves the servers RepoDigests list empty.
The portable identity is SHA256 of the exact config-member bytes referenced by
`docker save` manifest.json. Verification also compares OS=linux, architecture=
amd64 and ordered rootfs diff_ids. Containerd manifest/index IDs and classic
Docker config IDs may differ; the original runner ID remains recorded, but is
not mistaken for the loaded classic-store identity. Other platform/attestation
configs never substitute for a tagged linux/amd64 image. No registry lookup or
generic disabling of identity verification is involved.

## Files, rollback and enrollment

Private state/backups/source releases/deliveries live under root-only
`/opt/monica-relay`. The curated archive includes only named service code,
contract and deployment files from the clean Actions checkout. Local artifacts,
development databases, TLS material, venvs and `.git` are excluded.

Before edge changes, scripts preserve every affected file with its attributes,
including the certificate **and** private key. An unsuccessful operation restores
the prior Relay container first, then original edge files and proxy DNS/reload.
Only an edge network connection newly added by that run is disconnected. Initial
failure removes the newly generated cert pair/directory so a retry is possible.
PostgreSQL data/private files remain; there is no database rollback, volume
deletion or destructive migration. Initial schema migration is idempotent; this
is not a general production schema-upgrade manager. The existing proxy is never
restarted. Nginx errors are sanitized; inspect privately if config testing fails.

TLS health checks run before enrollment, and poll briefly after graceful reload.
Native TLS is checked as container UID 10001 through 127.0.0.1 with the owner CA
and a three-second request/six-second process bound. Internal Docker networks do
not rely on host-published port reachability. Public-edge curl checks retain SAN/
CA verification with connect-timeout=2 seconds and max-time=5 seconds. Errors
print exception classes/errno and limited container state; certificate verification
errors add verify_code and a sanitized, 200-character verify_message. Native
health uses direct http.client.HTTPSConnection, and fixed local curl probes use
`--noproxy '*'`. Proxy environment presence is a boolean; actual values are never
logged. Edge failure diagnostics include bounded curl error/HTTP code/SSL result
for the fixed unauthenticated health endpoint, never response bodies or logs.
First installation then creates a pairing code at the **end** of deployment.
Ordinary updates preserve enrollment. Explicit `bootstrap` mints a new Agent
principal and five-minute pairing code; old Agent grants are not silently
revoked. The owner should explicitly revoke superseded principals using the
documented server CLI after safely switching clients.

Actions returns only `edge-ca.pem`, public deployment/image metadata,
`ssh-known-hosts.enc` and optional `bootstrap.enc`. The latter is OpenSSL CMS
AES256/DER encrypted to the configured recipient. No bootstrap plaintext or
private keys enter the artifact/log. Retention is one day. Owner decryption:

Container `/tmp` is tmpfs. Enrollment retrieval uses `docker exec ... cat` with
its stdout redirected **on the ECS host** straight into the root-only private
directory (file mode 600), then CMS encryption and container-plaintext removal.
That private host-local pipe is never terminal, CI or SSH output; `docker cp`
is not used to retrieve the tmpfs file.

```text
openssl cms -decrypt -binary -inform DER -in bootstrap.enc -inkey OWNER_PRIVATE_KEY -out PRIVATE_BOOTSTRAP_JSON
```

If pairing expired while preparing the phone, set request operation to
`bootstrap`, change request_id, review and push that request. It does not rebuild
images, touch Nginx, or rotate the existing phone identity until a new code is
actually claimed. Phone UI pairing, real selected-transport/native action tests and a
separate persistent Agent worker remain distinct acceptance steps. A deployed
Relay alone does not run an unattended Agent or scheduling system.

Local synthetic checks (no actual deployment/SSH/credentials):

```text
python deploy/phone-relay/deploy-test.py
```
