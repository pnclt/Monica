#!/usr/bin/env bash
# Official PostgreSQL entrypoint runs this only for a fresh, empty data volume.
set +x
set -euo pipefail
app_password=$(cat /run/secrets/app-password)
[[ $app_password =~ ^[a-f0-9]{64}$ ]] || { printf '%s\n' 'Invalid application password file' >&2; exit 1; }
# Bash builtin printf pipes the password through stdin, never an argv or Env.
# Suppress SQL diagnostics, which can echo a failing password-bearing statement.
if ! printf "CREATE ROLE monica LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION PASSWORD '%s';\nCREATE DATABASE monica_relay OWNER monica;\nREVOKE ALL ON DATABASE monica_relay FROM PUBLIC;\n" "$app_password" | \
    psql --set ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres >/dev/null 2>&1; then
    unset app_password
    printf '%s\n' 'Monica application role/database initialization failed; SQL diagnostics suppressed' >&2
    exit 1
fi
unset app_password
printf '%s\n' 'Created dedicated non-superuser Monica application role and database'
