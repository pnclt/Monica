#!/usr/bin/env bash
# Privileged ECS deployment. Only explicitly named Monica resources may change.
set +x
set -euo pipefail
umask 077
export LC_ALL=C
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
root=/opt/monica-relay
web=badminton-web
snippets=/opt/badminton/backend/deploy/nginx/snippets
sites=/opt/badminton/backend/deploy/nginx/sites-enabled
certs=/data/certs/monica
source_dir=${1:?Missing extracted source directory}
fail() { printf 'Deployment error: %s\n' "$1" >&2; exit 1; }
[[ $(id -u) == 0 ]] || fail 'This reviewed deployment requires the server owner/root'
for executable in docker openssl python3 curl tar flock timeout; do command -v "$executable" >/dev/null || fail "Required tool missing: $executable"; done
mkdir -p "$root"; chmod 700 "$root"
exec 9>"$root/deploy.lock"
flock -n 9 || fail 'Another Monica deployment is running'
mkdir -p "$root/private" "$root/releases" "$root/backups" "$root/deliveries" "$root/data/artifacts" "$root/data/product-private" "$root/data/downloads"
chmod 700 "$root/private" "$root/backups" "$root/deliveries"
chown 10001:10001 "$root/data/artifacts"; chmod 700 "$root/data/artifacts"
chown 10001:10001 "$root/data/product-private" "$root/data/downloads"
chmod 700 "$root/data/product-private" "$root/data/downloads"
if docker volume inspect monica-relay-pg17 >/dev/null 2>&1; then
    [[ -f $root/private/app-password && -f $root/private/admin-password ]] || fail 'Existing PostgreSQL volume requires its original private password files; refusing reset'
fi
python3 "$source_dir/deploy/phone-relay/deploy-configure.py" "$root" "$source_dir/deploy-input.json"
read_input() { python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))[sys.argv[2]])' "$root/private/input.json" "$1"; }
operation=$(read_input operation); commit=$(read_input commit); run_id=$(read_input run_id)
public_host=$(read_input public_host); san=$(read_input san); base_url=$(read_input base_url)
public_scheme=$(read_input public_scheme)
curl_resolve=$(read_input curl_resolve)
release="$root/releases/$commit"
delivery="$root/deliveries/$run_id"
[[ ! -e $delivery ]] || fail 'Delivery already exists; use a new workflow run'
mkdir -m 700 "$delivery"
recipient="$source_dir/bootstrap-recipient.pem"
openssl x509 -in "$recipient" -noout >/dev/null 2>&1 || fail 'Valid bootstrap recipient certificate required'
openssl x509 -in "$recipient" -checkend 300 -noout >/dev/null 2>&1 || fail 'Bootstrap recipient certificate expired'

managed() { [[ $(docker inspect --format '{{index .Config.Labels "com.monica.managed"}}' "$1" 2>/dev/null) == phone-relay ]]; }
exists() { docker inspect "$1" >/dev/null 2>&1; }
cli() { docker exec monica-relay python -m monica_relay --config /run/monica/config.json "$@"; }

# Explicit configs and strict cache checks avoid default v3_ca/-addext duplicates.
source "$source_dir/deploy/phone-relay/deploy-tls.sh"

backup=''; old=''; relay_changed=0; connected=0; nginx_changed=0; successful=0; cert_dir_created=0
rollback() {
    local status=$?
    trap - EXIT
    set +e
    if [[ $successful == 0 ]]; then
        printf '%s\n' 'Deployment incomplete; restoring Monica-owned edge changes and prior relay'
        if [[ $relay_changed == 1 ]]; then
            managed monica-relay && docker rm -f monica-relay >/dev/null 2>&1
            if [[ -n $old ]] && exists "$old"; then docker rename "$old" monica-relay && docker start monica-relay >/dev/null; fi
        fi
        if [[ $nginx_changed == 1 && -n $backup ]]; then
            for index in "${!edge_files[@]}"; do
                path=${edge_files[$index]}
                if [[ -f $backup/$index.exists ]]; then cp -a "$backup/$index.file" "$path"; else rm -f -- "$path"; fi
            done
            [[ $cert_dir_created == 1 ]] && rmdir -- "$certs" 2>/dev/null
            # Old Relay/DNS identity is restored before refreshing upstream DNS.
            docker exec "$web" nginx -t >/dev/null 2>&1 && docker exec "$web" nginx -s reload >/dev/null 2>&1
        fi
        [[ $connected == 1 ]] && docker network disconnect monica-relay-edge "$web" >/dev/null 2>&1
        printf '%s\n' 'PostgreSQL volume/private state retained; no database or other application data removed'
    fi
    exit "$status"
}
trap rollback EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

if [[ $operation == deploy ]]; then
    [[ -d $snippets && -d $sites && -f $snippets/badminton-routes.conf ]] || fail 'Expected existing Nginx directory mounts are missing'
    exists "$web" || fail 'Expected reverse proxy container is missing'
    [[ $(docker inspect --format '{{.State.Running}}' "$web") == true ]] || fail 'Existing reverse proxy is not running'
    # Refuse mismatched/missing mounts instead of writing an unused host directory.
    for pair in "$snippets:/etc/nginx/snippets" "$sites:/etc/nginx/sites-enabled" '/data/certs:/etc/nginx/certs'; do
        mount_source=${pair%%:*}; mount_dest=${pair#*:}
        docker inspect --format '{{range .Mounts}}{{println .Source .Destination}}{{end}}' "$web" | grep -Fx -- "$mount_source $mount_dest" >/dev/null || fail 'Expected reverse proxy mount changed'
    done
    docker exec "$web" nginx -t >/dev/null 2>&1 || fail 'Existing Nginx configuration is already invalid'
    # First install may only add 443 when no unrelated SSL virtual host exists.
    # The reviewed read-only inventory establishes that initial condition.
    if [[ ! -f $root/private/installed ]]; then
        [[ ! -e $sites/monica-edge.conf && ! -e $snippets/monica-routes.conf && ! -e $snippets/monica-http-block.conf && ! -e $snippets/monica-upstream-ca.pem && ! -e $certs ]] || fail 'Monica edge paths already exist without installation marker'
    fi
    if grep -Eq 'location[^;{]*/monica|include[[:space:]]+[^;]*monica' "$snippets/badminton-routes.conf" && \
       ! grep -Fxq '# BEGIN MONICA HTTP GUARD' "$snippets/badminton-routes.conf"; then
        fail 'Existing /monica rule requires manual review'
    fi
    mkdir -p "$release/services" "$release/deploy" "$release/contracts"
    cp -a "$source_dir/services/phone-relay" "$release/services/"
    cp -a "$source_dir/deploy/phone-relay" "$release/deploy/"
    cp -a "$source_dir/contracts/phone-executor" "$release/contracts/"
    printf '%s\n' 'Verifying images transferred from the Actions runner; no server-side registry access'
    python3 "$source_dir/deploy/phone-relay/deploy-image-evidence.py" verify "$source_dir/runner-images.json" "$commit"
    cp "$source_dir/runner-images.json" "$root/private/runner-images.json"
    cp "$source_dir/transfer-metrics.json" "$root/private/transfer-metrics.json"
    for network in monica-relay-db monica-relay-edge; do
        if ! docker network inspect "$network" >/dev/null 2>&1; then
            docker network create --internal --label com.monica.managed=phone-relay "$network" >/dev/null
        else
            [[ $(docker network inspect --format '{{index .Labels "com.monica.managed"}}' "$network") == phone-relay ]] || fail 'Network name belongs to another owner'
        fi
    done
    if ! docker volume inspect monica-relay-pg17 >/dev/null 2>&1; then
        docker volume create --label com.monica.managed=phone-relay monica-relay-pg17 >/dev/null
    else
        [[ $(docker volume inspect --format '{{index .Labels "com.monica.managed"}}' monica-relay-pg17) == phone-relay ]] || fail 'Volume name belongs to another owner'
    fi
    if exists monica-pg; then
        managed monica-pg || fail 'PostgreSQL container name belongs to another owner'
        docker start monica-pg >/dev/null
    else
        mkdir -p "$root/private/pg-init"; chmod 755 "$root/private/pg-init"
        install -m 755 "$source_dir/deploy/phone-relay/deploy-pg-init.sh" "$root/private/pg-init/20-monica.sh"
        docker run --pull=never -d --name monica-pg --label com.monica.managed=phone-relay --restart unless-stopped \
            --network monica-relay-db --network-alias monica-pg --memory 384m --pids-limit 150 \
            --mount type=volume,src=monica-relay-pg17,dst=/var/lib/postgresql/data \
            --mount type=bind,src="$root/private/admin-password",dst=/run/secrets/admin-password,readonly \
            --mount type=bind,src="$root/private/app-password",dst=/run/secrets/app-password,readonly \
            --mount type=bind,src="$root/private/pg-init",dst=/docker-entrypoint-initdb.d,readonly \
            -e POSTGRES_USER=monica_admin -e POSTGRES_DB=postgres -e POSTGRES_PASSWORD_FILE=/run/secrets/admin-password \
            postgres:17-bookworm -c shared_buffers=64MB -c max_connections=30 -c work_mem=2MB -c maintenance_work_mem=32MB >/dev/null
    fi
    for attempt in $(seq 1 40); do
        if docker exec monica-pg pg_isready -h 127.0.0.1 -U monica_admin -d postgres >/dev/null 2>&1; then break; fi
        sleep 2
    done
    docker exec monica-pg pg_isready -h 127.0.0.1 -U monica_admin -d postgres >/dev/null 2>&1 || fail 'PostgreSQL not ready'
    ca upstream-ca '/CN=Monica Relay Internal CA'
    ca edge-ca '/CN=Monica Development Edge CA'
    leaf server upstream-ca '/CN=monica-relay' 'DNS:monica-relay,DNS:localhost,IP:127.0.0.1'
    leaf edge-server edge-ca '/CN=Monica Development Relay' "$san"
    printf '%s' "$public_host" > "$root/private/edge-host"
    chown 10001:10001 "$root/private/server-key.pem"; chmod 400 "$root/private/server-key.pem"
    mounts=(--mount type=bind,src="$root/private/config.json",dst=/run/monica/config.json,readonly
        --mount type=bind,src="$root/private/server.pem",dst=/run/monica/server.pem,readonly
        --mount type=bind,src="$root/private/server-key.pem",dst=/run/monica/server-key.pem,readonly
        --mount type=bind,src="$root/private/upstream-ca.pem",dst=/run/monica/upstream-ca.pem,readonly
        --mount type=bind,src="$root/data/artifacts",dst=/var/lib/monica/artifacts
        --mount type=bind,src="$root/data/product-private",dst=/var/lib/monica/product-private
        --mount type=bind,src="$root/data/downloads",dst=/var/lib/monica/downloads,readonly)
    chmod 444 "$root/private/server.pem" "$root/private/upstream-ca.pem"
    docker run --pull=never --rm --network monica-relay-db --cap-drop ALL --security-opt no-new-privileges:true \
        --entrypoint python "${mounts[@]}" "monica-relay:$commit" -c '
import json,psycopg,sys
try:
    with psycopg.connect(json.load(open("/run/monica/config.json"))["database_url"]) as c:
        row=c.execute("SELECT NOT rolsuper AND NOT rolcreatedb AND NOT rolcreaterole AND NOT rolreplication FROM pg_roles WHERE rolname=current_user").fetchone()
        if not row or row[0] is not True: raise ValueError()
except Exception:
    sys.exit("Application database connection/non-superuser check failed")
print("Application PostgreSQL role verified: non-superuser, no role/database creation or replication")'
    docker run --pull=never --rm --network monica-relay-db --cap-drop ALL --security-opt no-new-privileges:true \
        "${mounts[@]}" "monica-relay:$commit" migrate
    # Product signing keys and account setup survive container replacement.
    # Private output remains on the host and only its CMS ciphertext is returned.
    if [[ ! -f $root/private/product-initialized ]]; then
        docker run --pull=never --rm --network monica-relay-db --cap-drop ALL --security-opt no-new-privileges:true \
            "${mounts[@]}" "monica-relay:$commit" product-init --account owner \
            --out "/var/lib/monica/product-private/setup-$run_id.json"
    fi
    [[ -f $source_dir/monica.apk ]] || fail 'Pinned signed consumer APK is missing'
    install -m 400 -o 10001 -g 10001 "$source_dir/monica.apk" "$root/data/downloads/monica.apk.new"
    mv -f -- "$root/data/downloads/monica.apk.new" "$root/data/downloads/monica.apk"
    if exists monica-relay; then
        managed monica-relay || fail 'Relay container name belongs to another owner'
        old="monica-relay-rollback-$run_id"
        docker stop -t 20 monica-relay >/dev/null
        docker rename monica-relay "$old"
    fi
    relay_changed=1
    docker run --pull=never -d --name monica-relay --label com.monica.managed=phone-relay --restart unless-stopped \
        --network monica-relay-db --memory 384m --pids-limit 128 --cap-drop ALL \
        --security-opt no-new-privileges:true --read-only --tmpfs /tmp:rw,noexec,nosuid,size=32m \
        "${mounts[@]}" "monica-relay:$commit" >/dev/null
    docker network connect --alias monica-relay monica-relay-edge monica-relay
    # Both Relay networks are internal; host-published ports are not a valid
    # reachability check. Probe real TLS within the default non-root container,
    # preserving owner-CA and 127.0.0.1 SAN validation with hard time bounds.
    native_probe='import http.client,json,os,ssl,sys
print("Relay proxy_env_present="+str(any(value and name.lower() in ("http_proxy","https_proxy","all_proxy") for name,value in os.environ.items())))
connection=None
try:
    if os.geteuid()!=10001:raise RuntimeError()
    context=ssl.create_default_context(cafile="/run/monica/upstream-ca.pem")
    connection=http.client.HTTPSConnection("127.0.0.1",8780,context=context,timeout=3)
    connection.request("GET","/health",headers={"Accept":"application/json"})
    response=connection.getresponse()
    value=json.loads(response.read(16385))
    if response.status!=200 or value.get("protocol")!="monica.executor.v1" or value.get("status")!="ok":raise ValueError()
    print("Relay non-root native TLS health verified")
except Exception as error:
    number=getattr(error,"errno",None)
    print("Relay native TLS probe error_class="+type(error).__name__+" errno="+str(number if isinstance(number,int) else None))
    if isinstance(error,ssl.SSLCertVerificationError):
        message="".join(char if 32<=ord(char)<127 else "?" for char in str(getattr(error,"verify_message",""))[:200])
        print("Relay TLS verify_code="+str(getattr(error,"verify_code",None))+" verify_message="+message)
    sys.exit(1)
finally:
    if connection is not None:connection.close()'
    native_ready=0
    for attempt in $(seq 1 10); do
        if timeout 6s docker exec monica-relay python -c "$native_probe" 2>/dev/null; then native_ready=1; break; fi
        sleep 1
    done
    if [[ $native_ready != 1 ]]; then
        docker inspect --format 'relay_state: status={{.State.Status}} exit_code={{.State.ExitCode}} restart_count={{.RestartCount}}' monica-relay 2>/dev/null || true
        fail 'Relay non-root native TLS health check failed'
    fi
    if ! docker inspect --format '{{range $name,$net := .NetworkSettings.Networks}}{{println $name}}{{end}}' "$web" | grep -Fxq monica-relay-edge; then
        docker network connect monica-relay-edge "$web"; connected=1
    fi
    backup="$root/backups/$run_id"; mkdir -m 700 "$backup"
    edge_files=("$sites/monica-edge.conf" "$snippets/monica-routes.conf" "$snippets/monica-http-block.conf"
        "$snippets/monica-upstream-ca.pem" "$snippets/badminton-routes.conf" "$certs/server-key.pem" "$certs/server.pem")
    for index in "${!edge_files[@]}"; do
        path=${edge_files[$index]}
        if [[ -e $path ]]; then cp -a "$path" "$backup/$index.file"; touch "$backup/$index.exists"; fi
    done
    nginx_changed=1
    [[ -d $certs ]] || cert_dir_created=1
    mkdir -p "$certs"; chmod 755 "$certs"
    install -m 600 "$root/private/edge-server-key.pem" "$certs/server-key.pem"
    install -m 644 "$root/private/edge-server.pem" "$certs/server.pem"
    install -m 644 "$root/private/upstream-ca.pem" "$snippets/monica-upstream-ca.pem"
    cat > "$snippets/monica-http-block.conf" <<'HTTP'
# Monica-owned: refuse plaintext credentials instead of forwarding to any app.
location = /monica { return 404; }
location ^~ /monica/ { return 404; }
HTTP
    if [[ $public_scheme == http ]]; then
        cat > "$snippets/monica-http-block.conf" <<'HTTP_DEV'
# Explicit user-selected HTTP development mode: only Monica routes are enabled.
include /etc/nginx/snippets/monica-routes.conf;
HTTP_DEV
    fi
    cat > "$snippets/monica-routes.conf" <<'ROUTES'
# Monica-owned HTTPS route; trailing slash strips /monica/ before forwarding.
location = /monica { return 308 /monica/; }
location ^~ /monica/ {
    access_log off;
    client_max_body_size 16m;
    proxy_pass https://monica_relay_backend/;
    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection $monica_connection_upgrade;
    proxy_set_header Authorization $http_authorization;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_ssl_server_name on;
    proxy_ssl_name monica-relay;
    proxy_ssl_verify on;
    proxy_ssl_verify_depth 2;
    proxy_ssl_trusted_certificate /etc/nginx/snippets/monica-upstream-ca.pem;
    proxy_connect_timeout 5s;
    proxy_read_timeout 90s;
    proxy_send_timeout 90s;
    proxy_buffering off;
}
ROUTES
    cat > "$sites/monica-edge.conf" <<EDGE
# Monica-owned; existing port 80/business virtual server remains in place.
map \$http_upgrade \$monica_connection_upgrade { default upgrade; '' close; }
upstream monica_relay_backend {
    zone monica_relay_backend 64k;
    resolver 127.0.0.11 valid=10s ipv6=off;
    server monica-relay:8780 resolve;
}
server {
    listen 443 ssl;
    server_name $public_host;
    ssl_certificate /etc/nginx/certs/monica/server.pem;
    ssl_certificate_key /etc/nginx/certs/monica/server-key.pem;
    ssl_protocols TLSv1.2 TLSv1.3;
    access_log off;
    include /etc/nginx/snippets/monica-routes.conf;
    location / { return 404; }
}
EDGE
    if ! grep -Fxq '# BEGIN MONICA HTTP GUARD' "$snippets/badminton-routes.conf"; then
        printf '\n# BEGIN MONICA HTTP GUARD\ninclude /etc/nginx/snippets/monica-http-block.conf;\n# END MONICA HTTP GUARD\n' >> "$snippets/badminton-routes.conf"
    fi
    chmod 644 "$sites/monica-edge.conf" "$snippets/monica-routes.conf" "$snippets/monica-http-block.conf"
    docker exec "$web" nginx -t >/dev/null 2>&1 || fail 'New Nginx configuration rejected; restoring backup'
    docker exec "$web" nginx -s reload >/dev/null 2>&1 || fail 'Nginx reload failed; restoring backup'
    # Only the public edge scheme changes. Native upstream TLS remains verified.
    edge_tls=()
    [[ $public_scheme != https ]] || edge_tls=(--cacert "$root/private/edge-ca.pem")
    for attempt in $(seq 1 5); do
        if curl --noproxy '*' --connect-timeout 2 --max-time 5 -fsS "${edge_tls[@]}" --resolve "$curl_resolve" "$base_url/health" >/dev/null 2>&1; then break; fi
        sleep 1
    done
    if ! edge_result=$(curl --noproxy '*' --connect-timeout 2 --max-time 5 -fsS -o /dev/null \
        --write-out 'http_code=%{http_code} ssl_verify_result=%{ssl_verify_result}' \
        "${edge_tls[@]}" --resolve "$curl_resolve" "$base_url/health" 2>&1); then
        # Fixed local health URL, no authentication/query/body. Limit diagnostic
        # text and never print a response body or proxy environment values.
        printf 'Edge health diagnostic: %.600s\n' "$edge_result"
        fail 'Selected public transport health check failed; restoring backup'
    fi
    http_status=$(curl --noproxy '*' --connect-timeout 2 --max-time 5 -s -o /dev/null -w '%{http_code}' -H "Host: $public_host" http://127.0.0.1/monica/health)
    if [[ $public_scheme == https ]]; then
        [[ $http_status == 404 ]] || fail 'Plain HTTP /monica guard failed; restoring backup'
    else
        [[ $http_status == 200 ]] || fail 'Explicit HTTP /monica health failed; restoring backup'
    fi
elif [[ $operation == console-setup ]]; then
    [[ -f $root/private/product-initialized ]] && managed monica-relay || fail 'Deploy the product before recovering setup'
    cli product-setup-reissue --account owner --out "/var/lib/monica/product-private/setup-$run_id.json"
else
    fail 'Legacy enrollment is disabled in product deployments; use the workbench to connect clients'
fi

bootstrap_created=false
setup_created=false
setup_file="$root/data/product-private/setup-$run_id.json"
if [[ -f $setup_file ]]; then
    setup_kind=$(python3 - "$setup_file" <<'SETUP_KIND'
import json,sys
with open(sys.argv[1]) as stream:value=json.load(stream)
if isinstance(value.get('setup_token'),str) and value.get('setup_url'):
    print('setup')
elif value.get('no_op') is True:
    print('already-initialized')
else:
    sys.exit('Invalid private setup result; contents omitted')
SETUP_KIND
)
    if [[ $setup_kind == setup ]]; then
        openssl cms -encrypt -binary -aes256 -outform DER -in "$setup_file" \
            -out "$delivery/setup.enc" "$recipient" 2>/dev/null || fail 'Owner setup delivery encryption failed'
        setup_created=true
    fi
    rm -f -- "$setup_file"
fi
cp "$root/private/edge-ca.pem" "$delivery/edge-ca.pem"
python3 - "$root/private/input.json" "$delivery/deployment.json" "$bootstrap_created" "$setup_created" <<'PY'
import json,sys
value=json.load(open(sys.argv[1]))
report={key:value[key] for key in ('operation','commit','run_id','base_url','public_scheme','allow_insecure_http','tls_mode')}
report.update(bootstrap_created=sys.argv[3]=='true',
              setup_created=sys.argv[4]=='true',
              warning='HTTP contents remain plaintext; RSA authenticates installed clients. External Agent runtime is separate.')
with open(sys.argv[2],'w') as stream: json.dump(report,stream,indent=2)
PY
docker image inspect --format 'relay_image_id={{.Id}}' "$(docker inspect --format '{{.Image}}' monica-relay)" > "$delivery/image-versions.txt"
docker image inspect --format 'postgres_repo_digests={{json .RepoDigests}}' postgres:17-bookworm >> "$delivery/image-versions.txt"
docker image inspect --format 'python_repo_digests={{json .RepoDigests}}' python:3.12-slim-bookworm >> "$delivery/image-versions.txt"
printf 'runner_resolved_image_evidence=' >> "$delivery/image-versions.txt"
cat "$root/private/runner-images.json" >> "$delivery/image-versions.txt"
printf '\n' >> "$delivery/image-versions.txt"
if [[ -f $root/private/transfer-metrics.json ]]; then
    printf 'transfer_metrics=' >> "$delivery/image-versions.txt"
    cat "$root/private/transfer-metrics.json" >> "$delivery/image-versions.txt"
fi
printf 'edge_leaf_' >> "$delivery/image-versions.txt"
openssl x509 -in "$root/private/edge-server.pem" -noout -enddate >> "$delivery/image-versions.txt"
printf 'edge_ca_' >> "$delivery/image-versions.txt"
openssl x509 -in "$root/private/edge-ca.pem" -noout -enddate >> "$delivery/image-versions.txt"
if [[ $operation == deploy ]]; then
    python3 - "$root/private/input.json" "$root/private/public-endpoint.json" <<'INSTALLED_ENDPOINT'
import json,os,sys
with open(sys.argv[1]) as stream:value=json.load(stream)
target=sys.argv[2]
with open(target+'.new','w') as stream:json.dump({key:value[key] for key in ('public_host','public_scheme')},stream)
os.chmod(target+'.new',0o600);os.replace(target+'.new',target)
INSTALLED_ENDPOINT
    touch "$root/private/installed"
    touch "$root/private/product-initialized"
    printf '%s' "$commit" > "$root/private/current-commit"
fi
[[ $bootstrap_created == false ]] || touch "$root/private/bootstrap-created"
successful=1
if [[ -n $old ]] && exists "$old"; then managed "$old" && docker rm "$old" >/dev/null || printf '%s\n' 'Prior Monica container retained for owner cleanup'; fi
printf '%s\n' 'Monica Relay deployment/enrollment operation completed. Delivery contains only public metadata/CA and optional CMS ciphertext.'
