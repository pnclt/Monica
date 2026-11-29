#!/usr/bin/env bash
# CI-side SSH transport. Never trace environment values or publish SSH material.
set +x
set -euo pipefail
umask 077

fail() { printf '%s\n' "Inspection error: $1" >&2; exit 1; }

[[ -n ${SERVER_HOST:-} ]] || fail 'SERVER_HOST is required'
[[ -n ${SERVER_SSH_KEY:-} ]] || fail 'SERVER_SSH_KEY is required'

target_host=$SERVER_HOST
target_user=${SERVER_USER:-root}
if [[ $target_host == *@* ]]; then
    target_user=${target_host%%@*}
    target_host=${target_host#*@}
fi
[[ $target_user =~ ^[a-zA-Z_][a-zA-Z0-9_.-]*\$?$ ]] || fail 'Invalid SSH user'
# Support DNS, IPv4 and optionally bracketed IPv6, but never shell syntax/ports.
if [[ $target_host == \[*\] ]]; then target_host=${target_host:1:-1}; fi
if [[ $target_host == *:* ]]; then
    [[ $target_host =~ ^[a-fA-F0-9:]+$ ]] || fail 'Invalid IPv6 host'
else
    [[ $target_host =~ ^[a-zA-Z0-9][a-zA-Z0-9.-]*$ ]] || fail 'Invalid host'
fi
target_port=${SERVER_PORT:-22}
[[ $target_port =~ ^[0-9]{1,5}$ ]] || fail 'Invalid SSH port'
(( 10#$target_port >= 1 && 10#$target_port <= 65535 )) || fail 'SSH port out of range'
target_port=$((10#$target_port))

script_dir=$(CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
[[ -f $script_dir/inspect-remote.sh ]] || fail 'Remote inspection script not found'
private_dir=$(mktemp -d "${RUNNER_TEMP:-${TMPDIR:-/tmp}}/monica-inspect.XXXXXXXX")
cleanup() { rm -f -- "$private_dir/key" "$private_dir/known_hosts"; rmdir -- "$private_dir"; }
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
printf '%s\n' "$SERVER_SSH_KEY" | tr -d '\r' > "$private_dir/key"
chmod 600 "$private_dir/key"
# CI cannot prompt for a passphrase. Validate the key without printing its public key.
ssh-keygen -y -P '' -f "$private_dir/key" >/dev/null 2>&1 || fail 'SSH key is invalid or passphrase-protected'

strict_mode=accept-new
: > "$private_dir/known_hosts"
if [[ -n ${SERVER_KNOWN_HOSTS:-} ]]; then
    printf '%s\n' "$SERVER_KNOWN_HOSTS" | tr -d '\r' > "$private_dir/known_hosts"
    strict_mode=yes
    printf '%s\n' 'SSH host verification: strict pinned known_hosts'
else
    printf '%s\n' 'SSH host verification: accept-new for first contact; configure SERVER_KNOWN_HOSTS to pin future runs'
fi
chmod 600 "$private_dir/known_hosts"
# Neither the child SSH process nor remote script needs the CI secret environment.
unset SERVER_SSH_KEY SERVER_KNOWN_HOSTS SERVER_HOST SERVER_USER SERVER_PORT

ssh -F /dev/null -T -p "$target_port" -l "$target_user" -i "$private_dir/key" \
    -o BatchMode=yes -o PasswordAuthentication=no -o KbdInteractiveAuthentication=no \
    -o PreferredAuthentications=publickey -o IdentitiesOnly=yes -o IdentityAgent=none \
    -o UserKnownHostsFile="$private_dir/known_hosts" -o GlobalKnownHostsFile=/dev/null \
    -o StrictHostKeyChecking="$strict_mode" -o ConnectTimeout=15 -o ConnectionAttempts=1 \
    -o ServerAliveInterval=15 -o ServerAliveCountMax=2 -o LogLevel=ERROR \
    -- "$target_host" 'bash -s' < "$script_dir/inspect-remote.sh"
