# Relay API: integration baseline 1

Protocol: `monica.executor.v1`, frozen 2026-11-30. This package implements an Agent-side client. Verify a real Relay deployment, device enrollment and capabilities before claiming phone control works. Unit tests using a fake Relay are not phone evidence. The localhost:8765 Chat Completions endpoint is not this API.

The packaged [command schema](command.schema.json) and [protocol constants](protocol.json) match the repository's frozen contract. The standard-library client interprets only the schema keywords used by that file; it is not a general JSON Schema implementation. Parameters, field names, finite numbers and source-frame preconditions are checked before submission. Server authorization and phone execution checks remain authoritative.

## Authentication and TLS

Use an Agent credential in `MONICA_RELAY_AGENT_TOKEN` or a private file selected by `MONICA_RELAY_AGENT_TOKEN_FILE` / `--token-file`. A token file is plain UTF-8 text or JSON containing exactly one of `agent_token`, `agent_key`, `api_key`, `token`. Extra unrelated metadata is permitted; multiple credential-key matches are rejected. Device credentials and pairing codes do not belong in the Agent client.

`MONICA_RELAY_URL` is the HTTPS origin or deployment prefix, without trailing `/v1`. `MONICA_DEVICE_ID` explicitly selects the device. Secrets are never accepted as CLI argument values or URL fields. Account scope comes from authenticated identity, not the request body.

Set `MONICA_RELAY_CA_FILE` or `--ca-file` for an owner CA. Certificate-chain and hostname validation stay active. `MONICA_RELAY_DIRECT=1` / `--direct` explicitly disables environment proxies without weakening TLS.

For an explicitly authorized HTTP deployment, use `--allow-insecure-http` before the subcommand or set exactly `MONICA_ALLOW_INSECURE_HTTP=1`; values such as `true` or `0` do not enable it. Python callers opt in with `Client(base, token, device, allow_insecure_http=True)`. No HTTP mode is inferred from the URL alone. HTTP transmits bearer credentials and all payloads in plaintext, without TLS server authentication. A CA file cannot protect HTTP: remove `MONICA_RELAY_CA_FILE`/`--ca-file`, otherwise construction fails. The narrower legacy `--allow-local-http` still enables loopback tests only. Base prefixes such as `/monica` are preserved, redirects remain rejected, and mutations are never retried. This explicit transport exception does not change command fields, grants or device-side safeguards; the phone/Relay must separately be configured for the same transport.

## Agent endpoints

| Method and path | Meaning |
|---|---|
| GET `/v1/devices` | Account's devices and online state |
| GET `/v1/devices/{device}/capabilities` | `protocol`, actual supported `commands`, `permissions`, `online` |
| GET `/v1/devices/{device}/events?after={cursor}` | `events`, opaque `next_cursor`, `gap` |
| POST `/v1/devices/{device}/leases` | `{job_id,target_package,ttl_ms}`, max 90,000 ms |
| POST `/v1/devices/{device}/leases/{lease_id}/renew` | Renew a still-valid lease with `{ttl_ms}` |
| DELETE `/v1/devices/{device}/leases/{lease_id}` | Release control; cannot undo a submitted gesture |
| POST `/v1/devices/{device}/commands` | One frozen-schema command; accepted means queue acceptance |
| GET `/v1/devices/{device}/commands/{command_id}` | Persisted receipt for the original command |
| POST `/v1/devices/{device}/commands/{command_id}/cancel` | Request cancellation, body `{}` |
| GET `/v1/devices/{device}/artifacts/{artifact_id}` | Authorized PNG download with bounded retention |

Lease response: lease_id, session_id (equal to lease ID), fence, expires_at_ms, policy_version, target_package, allowed_packages, capabilities. The Relay supplies fence to the authenticated device envelope; **the Agent command does not contain fence**. Renewal cannot revive an expired lease. After expiry acquire a new lease and observe again. The CLI does not renew in the background; an external worker can do so during inference.

## Command and source frame

Exact fields: protocol, command_id, device_id, session_id, issued_at_ms, expires_at_ms, name, parameters, preconditions. UUIDs are canonical lowercase. Lifetime is positive and at most 120 seconds; UI actions should be shorter. `build` caps command expiry to the lease expiry and saves the exact ID before any network mutation.

Names: capture, observe, app.open, notification.open, back, tap, swipe, input_text, rules.import_candidate, rules.validate, rules.publish, rules.rollback. Actual capabilities are authoritative. Lease acquisition/release are HTTP operations, not session.open/session.close commands.

Capture has empty parameters; observe requires include_content boolean; app.open names the leased package; notification.open references an active notification_key. Tap uses x/y; swipe adds end_x/end_y/duration_ms (100..1500). Input requires text and expected_previous_text (null for blank-only; exact previous text for explicitly authorized replacement). Editor/password protections remain on the phone.

Tap/swipe/back/input_text require frame_id, frame_sha256, foreground_package and execution_epoch in preconditions. `build` derives them from an executed observation/capture receipt or its result object, checks the package against the lease, and never guesses coordinates or IDs. Coordinates refer to the original full screenshot, not a resized image or OCR crop.

Observation result: `{frame:{frame_id,sha256,width,height,package,captured_at_ms,artifact_id},execution_epoch,perception:{...}}`; capture may omit perception. Unknown classification still exposes the authorized original image. Download its exact artifact and verify against frame.sha256. New lease/session requires a new observation; the phone checks fresh-frame continuity and current session before Android submission.

## Receipts and errors

Receipt fields: command_id, device_id, delivery_status, execution_status, result, error. The client rejects wrong-device or wrong-command receipts.

- Delivery: queued, sent, acknowledged.
- Execution in progress: accepted, prepared, dispatched. Dispatched means submitted to Android, not merely sent over WSS.
- Execution terminal: executed, failed, expired, cancelled, unknown. Executed is a native receipt, not a business-success assertion.

The client polls receipt GETs only. Transport/server failure after submission means query the original ID; do not issue a replacement click. A crash between Android submission and durable completion may leave unknown, which cannot be safely replayed automatically.

Errors use `{error:{code,message,retryable:false}}`. Typical statuses: 401 invalid/expired/wrong-role identity, 403 forbidden, 404 wrong-device ownership/absent resource, 409 lease/content conflict, 422 malformed command, 503 offline. CLI errors retain safe code/status/original command ID, omit raw bodies and credentials, and mark uncertain mutations. POST/DELETE are never automatically retried.

CLI exits: 0 for successful client operations including accepted-only submissions; 1 for validation/transport/API/wait errors; 2 for terminal non-executed receipts. Determine completion from receipt fields and fresh observations, not the exit code alone.

## Events and rule learning

Store cursors per consumer. Relay persistence ACK differs from an Agent's read cursor. Preserve gap markers/event IDs; notification updates, group summaries and truncated previews are not guaranteed new messages. No notification does not prove missing conversation history.

External VLM inference produces the existing page proposal. Import binds it to the phone's retained source frame; import does not imply publication. Validate distinct labeled positives/negatives, then publish through advertised capabilities. The model cannot supply code, paths or thresholds.
