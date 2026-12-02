#!/usr/bin/env bash
# Actions runner transport. Public recipient certificate goes up; only encrypted
# bootstrap/public CA/metadata come down. SSH key never enters a tar/archive.
set +x
set -euo pipefail
umask 077
deploy_started=$(date +%s)
fail() { printf 'Deployment transport error: %s\n' "$1" >&2; exit 1; }
[[ -n ${SERVER_HOST:-} && -n ${SERVER_SSH_KEY:-} && -n ${MONICA_BOOTSTRAP_RECIPIENT:-} ]] || fail 'Server/SSH key/bootstrap recipient must be configured'
host=$SERVER_HOST; user=${SERVER_USER:-root}; port=${SERVER_PORT:-22}
if [[ $host == *@* ]]; then user=${host%%@*}; host=${host#*@}; fi
[[ $user =~ ^[a-zA-Z_][a-zA-Z0-9_.-]*\$?$ ]] || fail 'Invalid SSH user'
if [[ $host == \[*\] ]]; then host=${host:1:-1}; fi
[[ $host =~ ^[a-zA-Z0-9][a-zA-Z0-9.:-]*$ ]] || fail 'Invalid host'
[[ $port =~ ^[0-9]{1,5}$ ]] && ((10#$port>=1 && 10#$port<=65535)) || fail 'Invalid port'
port=$((10#$port))
private=$(mktemp -d "${RUNNER_TEMP:-/tmp}/monica-deploy.XXXXXXXX")
cleanup() { rm -rf -- "$private"; }
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
printf '%s\n' "$SERVER_SSH_KEY" | tr -d '\r' > "$private/key"; chmod 600 "$private/key"
ssh-keygen -y -P '' -f "$private/key" >/dev/null 2>&1 || fail 'SSH key invalid or passphrase-protected'
: > "$private/known_hosts"; strict=accept-new
if [[ -n ${SERVER_KNOWN_HOSTS:-} ]]; then printf '%s\n' "$SERVER_KNOWN_HOSTS" > "$private/known_hosts"; strict=yes; fi
chmod 600 "$private/known_hosts"
printf '%s\n' "$MONICA_BOOTSTRAP_RECIPIENT" > "$private/bootstrap-recipient.pem"
openssl x509 -in "$private/bootstrap-recipient.pem" -noout >/dev/null 2>&1 || fail 'Invalid recipient X509 certificate'
export MONICA_DEPLOY_HOST=${MONICA_PUBLIC_HOST:-$host}
export MONICA_DEPLOY_OPERATION=${DEPLOY_OPERATION:-}
export MONICA_DEPLOY_SCHEME=${MONICA_PUBLIC_SCHEME:-https}
python3 - "$private/deploy-input.json" <<'PY'
import importlib.util,json,os,pathlib,sys
spec=importlib.util.spec_from_file_location('configure','deploy/phone-relay/deploy-configure.py')
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
request=json.loads(pathlib.Path('deploy/phone-relay/deploy-request.json').read_text())
value={'operation':os.environ.get('MONICA_DEPLOY_OPERATION') or request['operation'],
       'public_host':os.environ['MONICA_DEPLOY_HOST'],'public_scheme':os.environ['MONICA_DEPLOY_SCHEME'],'commit':os.environ['GITHUB_SHA'],
       'run_id':os.environ['GITHUB_RUN_ID']+'-'+os.environ['GITHUB_RUN_ATTEMPT']}
module.validate_input(value)
pathlib.Path(sys.argv[1]).write_text(json.dumps(value))
PY
run_id="$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT"
[[ $run_id =~ ^[0-9]+-[0-9]+$ ]] || fail 'Invalid Actions run identity'
operation=$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["operation"])' "$private/deploy-input.json")
# Explicitly curated context from a clean Actions checkout. No .git, artifacts,
# private local config, keys, caches or development dependencies are included.
extra_payload=()
if [[ $operation == deploy ]]; then
    python3 deploy/phone-relay/deploy-fetch-apk.py "$private/monica.apk"
    context="$private/build-context"; mkdir -m 700 "$context"
    tar -cf - --exclude='.venv' --exclude='__pycache__' --exclude='*.pyc' --exclude='build' \
        services/phone-relay/monica_relay services/phone-relay/requirements.lock \
        contracts/phone-executor/v1 deploy/phone-relay \
        integrations/phone-executor/SKILL.md integrations/phone-executor/requirements.lock \
        integrations/phone-executor/scripts integrations/phone-executor/references \
        services/codex-bot/relay_bot.py services/codex-bot/monica_codex_bot.py services/codex-bot/README.md \
        services/visual-agent/monica_visual/__init__.py services/visual-agent/monica_visual/codex_backend.py | tar -xf - -C "$context"
    printf '%s\n' 'Preparing Docker images on the Actions runner; ECS will not pull or build'
    docker pull python:3.12-slim-bookworm
    docker pull postgres:17-bookworm
    docker build --pull=false -t "monica-relay:$GITHUB_SHA" -f "$context/deploy/phone-relay/Dockerfile" "$context"
    # Keep the image default USER=10001:10001. Fail before image transfer if
    # restrictive staging permissions prevent code/contract/schema reads.
    docker run --rm --pull=never --network none --read-only --cap-drop ALL \
        --security-opt no-new-privileges:true --entrypoint python "monica-relay:$GITHUB_SHA" -c '
import pathlib
import monica_relay
import monica_relay.db
import monica_relay.app
from monica_relay.core import COMMAND_SCHEMA
assert COMMAND_SCHEMA
assert pathlib.Path(monica_relay.db.__file__).with_name("schema.sql").read_text()
from monica_relay.console import Console,CODEX_BOT_FILES
import io,zipfile
for name in CODEX_BOT_FILES:
    assert pathlib.Path("/app",name).is_file()
console=object.__new__(Console);console.config={}
assert len(zipfile.ZipFile(io.BytesIO(console.codex_bot_zip())).namelist())==8
print("Non-root image module/contract/SQL preflight passed")'
    python3 - "$private/runner-images.json" "$GITHUB_SHA" <<'PY'
import json,subprocess,sys
evidence=[]
for tag in ('python:3.12-slim-bookworm','postgres:17-bookworm','monica-relay:'+sys.argv[2]):
    image=json.loads(subprocess.check_output(['docker','image','inspect',tag]))[0]
    evidence.append({'tag':tag,'image_id':image['Id'],'repo_digests':image.get('RepoDigests') or [],'architecture':image['Architecture']})
with open(sys.argv[1],'w') as stream:json.dump(evidence,stream,indent=2)
PY
    docker save python:3.12-slim-bookworm postgres:17-bookworm "monica-relay:$GITHUB_SHA" | gzip -1 > "$private/images.tar.gz"
    python3 deploy/phone-relay/deploy-image-evidence.py archive "$private/images.tar.gz" "$private/runner-images.json"
    extra_payload=(runner-images.json monica.apk)
fi
unset SERVER_SSH_KEY SERVER_KNOWN_HOSTS SERVER_HOST SERVER_USER SERVER_PORT MONICA_BOOTSTRAP_RECIPIENT
ssh_args=(-F /dev/null -T -p "$port" -l "$user" -i "$private/key" \
    -o BatchMode=yes -o PasswordAuthentication=no -o KbdInteractiveAuthentication=no \
    -o PreferredAuthentications=publickey -o IdentitiesOnly=yes -o IdentityAgent=none \
    -o UserKnownHostsFile="$private/known_hosts" -o GlobalKnownHostsFile=/dev/null \
    -o StrictHostKeyChecking="$strict" -o ConnectTimeout=20 -o ConnectionAttempts=1 \
    -o ServerAliveInterval=15 -o ServerAliveCountMax=4 -o LogLevel=ERROR)
printf 'SSH host-key verification mode: %s\n' "$strict"
if [[ $operation == deploy ]]; then
    selected_bundle="$private/images.tar.gz"
    # Read only Id/OS/architecture/rootfs for these two exact base tags. Metadata
    # stays private. Any missing image, mismatch, timeout or parse error selects
    # the original full archive; final remote three-image verification is intact.
    cache_query='timeout 6s docker image inspect --format '\''{"Id":{{json .Id}},"Architecture":{{json .Architecture}},"Os":{{json .Os}},"RootFS":{{json .RootFS}}}'\'' python:3.12-slim-bookworm postgres:17-bookworm'
    if timeout 12s ssh "${ssh_args[@]}" -- "$host" "$cache_query" > "$private/base-cache.jsonl" 2> "$private/base-cache-query-error" && \
       python3 deploy/phone-relay/deploy-image-evidence.py cache "$private/runner-images.json" "$private/base-cache.jsonl" > "$private/base-cache-result" 2> "$private/base-cache-check-error"; then
        docker save "monica-relay:$GITHUB_SHA" | gzip -1 > "$private/relay-only-images.tar.gz"
        selected_bundle="$private/relay-only-images.tar.gz"
        printf '%s\n' 'Both base images exactly matched; selected ordinary Relay-only archive (including its required base layers)'
    else
        printf '%s\n' 'Base cache unavailable or not exact; selected original full three-image archive'
    fi
    full_bundle_bytes=$(wc -c < "$private/images.tar.gz" | tr -d '[:space:]')
    selected_bundle_bytes=$(wc -c < "$selected_bundle" | tr -d '[:space:]')
    printf 'full_bundle_bytes=%s selected_bundle_bytes=%s\n' "$full_bundle_bytes" "$selected_bundle_bytes"
    printf '{"full_bundle_bytes":%s,"selected_bundle_bytes":%s}\n' "$full_bundle_bytes" "$selected_bundle_bytes" > "$private/transfer-metrics.json"
    extra_payload+=(transfer-metrics.json)
fi
tar -czf "$private/payload.tar.gz" \
    --exclude='.venv' --exclude='__pycache__' --exclude='*.pyc' --exclude='build' \
    services/phone-relay/monica_relay services/phone-relay/requirements.lock \
    contracts/phone-executor/v1 deploy/phone-relay \
    -C "$private" deploy-input.json bootstrap-recipient.pem "${extra_payload[@]}"
python3 - "$private/ssh-argv.json" "${ssh_args[@]}" -- "$host" <<'SSH_ARGV'
import json,sys
with open(sys.argv[1],'w') as stream:json.dump(['ssh',*sys.argv[2:]],stream)
SSH_ARGV
transfer_args=(--ssh-argv "$private/ssh-argv.json" --payload "$private/payload.tar.gz" --deadline "$((deploy_started+1440))")
if [[ $operation == deploy ]]; then transfer_args+=(--images "$selected_bundle"); fi
printf '%s\n' 'Measuring four independent SSH streams before bounded parallel archive transfer'
python3 deploy/phone-relay/deploy-transfer.py "${transfer_args[@]}"
out=${GITHUB_WORKSPACE:-$PWD}/artifacts/ecs-relay-delivery
mkdir -p "$out"
# This static archive contains only the four allowlisted delivery filenames.
# bootstrap.enc is optional on ordinary updates; never glob the private state.
ssh "${ssh_args[@]}" -- "$host" "cd /opt/monica-relay/deliveries/$run_id && tar -czf - edge-ca.pem deployment.json image-versions.txt \$(test ! -f bootstrap.enc || printf bootstrap.enc) \$(test ! -f setup.enc || printf setup.enc)" > "$private/delivery.tar.gz"
tar -xzf "$private/delivery.tar.gz" -C "$out" --no-same-owner
openssl cms -encrypt -binary -aes256 -outform DER -in "$private/known_hosts" \
    -out "$out/ssh-known-hosts.enc" "$private/bootstrap-recipient.pem" 2>/dev/null
printf '%s\n' 'Retrieved public CA/metadata and optional encrypted bootstrap; no SSH or CA private key transferred.'
