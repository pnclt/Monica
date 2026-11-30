# Phone executor Agent integration

This package is a standard-library Python HTTP client and a [Codex Skill](SKILL.md) for the Monica relay. The phone collects data and executes native commands; the calling Agent owns models, plans, memory and schedules. It does not start ADB, an Agent worker or a timer service.

Set `MONICA_RELAY_URL`, `MONICA_DEVICE_ID` and `MONICA_RELAY_AGENT_TOKEN_FILE` in the caller's environment. A credential file can be the private bootstrap JSON containing a single `agent_key`. Read the [workflow](references/workflow.md) for lease, observation, saved-command and receipt examples; [API details](references/relay-api.md) describe the frozen payloads.

HTTPS is the default. Set `MONICA_RELAY_CA_FILE` for a private CA while retaining hostname/certificate verification. Prefixes such as `https://your-relay.example/monica` are preserved for every REST request and artifact download.

An explicitly authorized HTTP deployment needs both an `http://` base URL and either `--allow-insecure-http` or exactly `MONICA_ALLOW_INSECURE_HTTP=1`. Remove the CA variable/argument: HTTP with a CA file is rejected. HTTP exposes bearer credentials, notifications, commands and images in plaintext and provides no TLS server authentication. The Python API uses `Client(base, token, device, allow_insecure_http=True)`. The older `--allow-local-http` permits loopback tests only. Neither mode follows redirects or automatically retries mutations.

```text
python integrations/phone-executor/scripts/phone.py devices
python integrations/phone-executor/scripts/phone.py capabilities
python integrations/phone-executor/scripts/phone.py --allow-insecure-http devices
```

Use only actual advertised device capabilities. `accepted` is queue acceptance, `dispatched` means submitted to Android, and `executed` is an execution receipt. Confirm the business effect with a fresh observation. After timeout/unknown, query the original command ID rather than replaying a click.

Run client checks from repository root:

```text
python -m unittest discover -s integrations/phone-executor/tests -p test_client.py
```

Local HTTP/prefix harnesses and simulated receipts are not public-deployment or physical-phone evidence. This client does not establish WebSockets; the Android device's outbound HTTP/WS or HTTPS/WSS transport is configured separately.
