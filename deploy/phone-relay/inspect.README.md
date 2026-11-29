# Read-only ECS inspection

`.github/workflows/monica-ecs-inspect.yml` runs only on pushes to
`codex/phone-executor-relay` that change that workflow or
`deploy/phone-relay/inspect*`. It does not deploy, install packages, reload a
service, modify Nginx, or read other applications environment files.

Repository secrets:

- `SERVER_HOST`: DNS/IP or `user@host`; no URL, port or shell expression.
- `SERVER_SSH_KEY`: unencrypted SSH private key used only in a runner temporary
  file, mode 600, removed by an EXIT trap. No artifact is uploaded.
- `SERVER_KNOWN_HOSTS` (recommended): independently verified OpenSSH known_hosts
  entries. When set, strict host-key verification is required. For a custom port,
  the entry must use OpenSSHs `[host]:port` notation.

Optional repository variables `SERVER_USER` and `SERVER_PORT` default to `root`
and `22`; a username embedded in `SERVER_HOST` takes precedence. Without pinned
known_hosts the first connection uses `accept-new`, never `no`. GitHub-hosted
runners are ephemeral, so pin `SERVER_KNOWN_HOSTS` after verifying the server
fingerprint through a trusted channel to preserve trust across runs. This
inspection intentionally does not publish host-key or SSH-key artifacts.

The remote script receives no CI secret environment. Its ordinary log includes
OS/resources, runtime versions (including both Compose command forms), service states, listening addresses/ports and
only allowlisted Nginx metadata: configuration paths, `listen`, `server_name`,
`include` and certificate/key **paths**. It suppresses the unfiltered `nginx -T`
stream, errors from that command, inline certificate data, unrelated directives,
private-key contents, environment files, Docker container inspect output and
process command lines. A non-root user may report inaccessible metadata instead
of being silently elevated with sudo.

For running Docker containers, explicit format queries return only name/image/
ports, mount type/source/destination/read-only state, network mode/port mappings,
attached network names, and network names/drivers. Full `docker inspect`, Env,
labels and arbitrary container arguments are never printed. Containers whose
name/image identifies Nginx, OpenResty, Tengine or linuxserver/swag also receive
read-only `nginx -T` execution through the same filter. The log labels each
container and config file, and labels block ancestry for grouping a servers
`listen`, `server_name` and certificate paths. Included files are listed
individually; resolving fragment ownership across include/glob relationships
still requires reading the reported include paths. Candidate configuration
**filenames** under relevant mounted directories are listed without reading
their contents. No container is restarted or connected to another network.

Local synthetic checks (no real SSH/server access):

```text
python deploy/phone-relay/inspect-test.py
```

These logs establish deployment prerequisites only. They do not establish a
deployed Relay, phone enrollment, an active Agent worker, or completed phone
operations. After inspecting the results, deployment needs a separate reviewed
change and the users authorized configuration.
