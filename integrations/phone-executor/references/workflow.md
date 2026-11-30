# Concrete calling workflow

Use these commands only with a configured real Relay. Replace discovered IDs and choose the user's authorized target; these examples do not authorize sending messages. No command starts ADB or a model. Use a private working directory; repository examples use ignored `artifacts/phone-executor-test/`.

## Configuration

| Environment variable | Meaning |
|---|---|
| `MONICA_RELAY_URL` | HTTPS origin/deployment prefix, without trailing `/v1`; explicit HTTP mode is described below |
| `MONICA_DEVICE_ID` | Exact device selected from discovery |
| `MONICA_RELAY_AGENT_TOKEN_FILE` | Private Agent-only text/JSON credential file |
| `MONICA_RELAY_CA_FILE` | Owner CA PEM for private development TLS; omit for public trust |
| `MONICA_RELAY_DIRECT` | `1` for explicitly direct connections without environment proxies |
| `MONICA_ALLOW_INSECURE_HTTP` | Exactly `1` explicitly permits an authorized HTTP deployment; omit for default HTTPS |

A token JSON file can contain the admin output's agent_key and unrelated metadata; it must not contain multiple ambiguous credential-key fields. Do not copy keys into prompts/argv or substitute device credentials.

For an authorized HTTP test, set `MONICA_RELAY_URL=http://your-relay.example/monica`, set `MONICA_ALLOW_INSECURE_HTTP=1`, and remove the CA variable. Alternatively pass `--allow-insecure-http` before each CLI subcommand. Bearer credentials, notifications, commands and screenshots are plaintext on this transport; HTTPS remains the default. HTTP with a CA file is rejected, and no mode follows redirects or retries mutations. These are configuration examples, not evidence that an external phone has connected.

## Discover and acquire control

Run from repository root or adjust the installed script path:

```text
python integrations/phone-executor/scripts/phone.py devices
python integrations/phone-executor/scripts/phone.py capabilities
python integrations/phone-executor/scripts/phone.py lease acquire --job-id read-visible-chat --target-package com.tencent.mm --out artifacts/phone-executor-test/lease.json
```

Respect lease_conflict; do not overwrite another Agent's foreground context. Lease must remain valid across observe, inference, action and effect check. A worker can renew during inference; the CLI has no background renewal. Renewal does not revive expired leases.

## Explicitly open and observe

App opening requires UI authorization. It is a separate operation from screenshot reading:

```text
python integrations/phone-executor/scripts/phone.py build --lease-file artifacts/phone-executor-test/lease.json --name app.open --out artifacts/phone-executor-test/open-command.json
python integrations/phone-executor/scripts/phone.py submit --request-file artifacts/phone-executor-test/open-command.json --wait --out artifacts/phone-executor-test/open-receipt.json
python integrations/phone-executor/scripts/phone.py build --lease-file artifacts/phone-executor-test/lease.json --name observe --out artifacts/phone-executor-test/observe-command.json
python integrations/phone-executor/scripts/phone.py submit --request-file artifacts/phone-executor-test/observe-command.json --wait --out artifacts/phone-executor-test/observation.json
```

Only an executed observation/capture receipt is eligible as source data. Frame geometry/package/ID/SHA/time/artifact and execution_epoch come from result, not model guesses. Unknown perception is uncertainty, not proof of a failed screenshot.

## Interpret original image if needed

Read artifact ID and SHA from the observation:

```text
python integrations/phone-executor/scripts/phone.py artifact --artifact-id ARTIFACT_ID --expected-sha256 FRAME_SHA256 --out artifacts/phone-executor-test/frame.png
```

The Agent interprets the image. Normalize source pixels by original W/H, not resized-preview size. Existing output images are not silently overwritten.

## Build and submit one action

After choosing the target from the actual observation, write a private parameters file, for example `{"x":0.4,"y":0.5}`. This example coordinate is not a target to click blindly.

```text
python integrations/phone-executor/scripts/phone.py build --lease-file artifacts/phone-executor-test/lease.json --name tap --parameters-file artifacts/phone-executor-test/tap-parameters.json --observation-file artifacts/phone-executor-test/observation.json --out artifacts/phone-executor-test/tap-command.json
python integrations/phone-executor/scripts/phone.py submit --request-file artifacts/phone-executor-test/tap-command.json --wait --out artifacts/phone-executor-test/tap-receipt.json
```

Build checks package, source metadata, epoch, parameters and expiry. The phone still validates current state before acting. After page_changed, lease expiry or a new session, re-observe before constructing a new command. Do not resend old coordinates.

For authorized input, parameters include text and expected_previous_text:null for blank-only. Replacement requires exact prior content and authorization. Password protections remain. ui.control is broad App control, not a narrowly enforceable “navigate but never send” permission.

## Wait, renew and release

Preserve the original request file. After a timeout or uncertain transport/server error, query its command ID instead of generating another click:

```text
python integrations/phone-executor/scripts/phone.py wait --command-id ORIGINAL_UUID --out artifacts/phone-executor-test/latest-receipt.json
python integrations/phone-executor/scripts/phone.py lease renew --lease-id CURRENT_LEASE_UUID --out artifacts/phone-executor-test/lease.json
python integrations/phone-executor/scripts/phone.py lease release --lease-id CURRENT_LEASE_UUID
```

Terminal unknown/failed/expired/cancelled exits nonzero and requires reasoning about current state. Cancelling/releasing cannot undo a submitted gesture. After success, capture/observe again to verify the business effect; completion remains the external Agent's decision.
