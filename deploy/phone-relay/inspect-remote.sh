#!/usr/bin/env bash
# Remote read-only inventory. No installs, service changes or raw config dumps.
set +x
set -uo pipefail
export LC_ALL=C
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

section() { printf '\n--- %s ---\n' "$1"; }
version() {
    local binary=$1
    if command -v "$binary" >/dev/null 2>&1; then
        "$binary" --version 2>/dev/null | head -n 1
    else
        printf '%s: unavailable\n' "$binary"
    fi
}

filter_nginx_dump() {
    # Both host and container dumps pass through exactly the same allowlist.
    # Full nginx -T output never reaches logs or a temporary file.
    awk '
    function clear() {delete fields; n=0; word=""}
    function finish_word() {if(word!=""){fields[++n]=word;word=""}}
    function context(  i,value) {
        value="root"
        for(i=1;i<=depth;i++) value=value "/" blocks[i]
        return value
    }
    function emit(  i,value,first) {
        finish_word(); first=fields[1]
        if (first ~ /^(listen|server_name|include|ssl_certificate|ssl_certificate_key|ssl_trusted_certificate|ssl_client_certificate)$/) {
            value=""
            for (i=2;i<=n;i++) value=value (i==2?"":" ") fields[i]
            gsub(/[[:cntrl:]]/,"?",value)
            if (value ~ /data:|-----BEGIN/) value="[inline certificate value redacted]"
            if (length(value)>2048) value="[oversized metadata redacted]"
            if (++records<=2000) print "directive: " first " " value " [context=" context() "]"
        }
        clear()
    }
    function open_block(  kind) {
        finish_word(); kind=fields[1]
        if(kind !~ /^(http|stream|server|location|upstream|mail|map|geo|if|types|events|limit_except)$/) kind="block"
        counts[kind]++; blocks[++depth]=kind "#" counts[kind]
        if(++records<=2000) print "block: " context()
        clear()
    }
    /^# configuration file / {
        clear(); quote=""; escaped=0; variable_brace=0; depth=0
        path=$0; sub(/^# configuration file /,"",path); sub(/:$/,"",path)
        gsub(/[[:cntrl:]]/,"?",path)
        if (++records<=2000) print "config_file: " substr(path,1,2048)
        next
    }
    {
        for (j=1;j<=length($0);j++) {
            c=substr($0,j,1)
            if (escaped) {word=word c; escaped=0; continue}
            if (c=="\\") {escaped=1; continue}
            if (quote!="") {if(c==quote) quote=""; else word=word c; continue}
            if (c=="\042" || c=="\047") {quote=c; continue}
            if (c=="#") break
            if(c=="{" && word ~ /\$$/) {variable_brace=1;word=word c;continue}
            if(variable_brace) {word=word c;if(c=="}")variable_brace=0;continue}
            if(c=="{") {open_block();continue}
            if(c=="}") {clear();if(depth>0)depth--;continue}
            if(c==";") {emit();continue}
            if(c ~ /[[:space:]]/) {finish_word();continue}
            word=word c
        }
        if(quote=="") finish_word(); else word=word " "
    }
    END { if(records>2000) print "metadata: truncated after 2000 entries" }
    '
}

inspect_nginx() {
    local context=$1
    shift
    printf 'nginx_context: %s\n' "$context"
    "$@" -T 2>/dev/null | filter_nginx_dump
    local nginx_status=${PIPESTATUS[0]}
    if [[ $nginx_status -ne 0 ]]; then
        printf '%s\n' 'nginx -T: unavailable/invalid config/permission denied (raw diagnostics suppressed)'
    fi
    return "$nginx_status"
}

candidate_config_paths() {
    local source=$1 destination=$2
    # Only metadata under relevant Nginx/config mounts, never file contents.
    case "$destination" in
        *nginx*|*openresty*|*/conf|*/conf.d|*/config|*/sites-*|/data) ;;
        *) return ;;
    esac
    if [[ -d $source ]]; then
        find "$source" -maxdepth 4 \( -type f -o -type l \) \
            \( -name '*.conf' -o -path '*/sites-enabled/*' -o -path '*/sites-available/*' \) \
            ! -name '*.env' -print 2>/dev/null | head -n 150 | \
            while IFS= read -r path; do printf 'candidate_config_file: %s\n' "$path"; done
    elif [[ -f $source && $destination == *.conf ]]; then
        printf 'candidate_config_file: %s\n' "$source"
    fi
}

section 'OS and resources'
uname -srm
if [[ -r /etc/os-release ]]; then
    awk -F= '/^(ID|VERSION_ID|PRETTY_NAME)=/ {print}' /etc/os-release
fi
if [[ -r /proc/meminfo ]]; then
    awk '/^(MemTotal|MemAvailable|SwapTotal|SwapFree):/ {print}' /proc/meminfo
fi
df -hT / /opt /var /tmp 2>/dev/null || true

section 'Runtime availability'
for binary in python3 python3.12 python docker psql postgres nginx; do
    if [[ $binary == nginx ]]; then
        if command -v nginx >/dev/null 2>&1; then nginx -v 2>&1; else printf 'nginx: unavailable\n'; fi
    else
        version "$binary"
    fi
done
# Debian/Ubuntu keep the postgres server binary outside PATH.
for binary in /usr/lib/postgresql/*/bin/postgres; do
    [[ -x $binary ]] && "$binary" --version 2>/dev/null
done
if command -v docker >/dev/null 2>&1; then
    if ! docker info --format 'Docker server: {{.ServerVersion}}; CPUs: {{.NCPU}}; memory bytes: {{.MemTotal}}' 2>/dev/null; then
        printf '%s\n' 'Docker daemon: unavailable to this SSH user'
    fi
    if ! docker compose version --short 2>/dev/null; then
        printf '%s\n' 'Docker Compose plugin: unavailable'
    fi
fi
version docker-compose

section 'Monica public certificate facts only'
certificate_root=/opt/monica-relay/private
if command -v openssl >/dev/null 2>&1; then
    # Finite public-PEM allowlist: never glob/read a *-key.pem or private config.
    for certificate in upstream-ca server edge-ca edge-server; do
        certificate_path="$certificate_root/$certificate.pem"
        printf 'public_certificate: %s\n' "$certificate"
        if [[ -r $certificate_path ]]; then
            printf 'certificate_count: '
            grep -c '^-----BEGIN CERTIFICATE-----$' "$certificate_path" || true
            timeout 3s openssl x509 -in "$certificate_path" -noout -subject -issuer -sha256 -fingerprint \
                -ext basicConstraints,subjectKeyIdentifier,authorityKeyIdentifier 2>/dev/null || \
                printf '%s\n' 'public_certificate_parse_ok=False'
        else
            printf '%s\n' 'public_certificate_available=False'
        fi
    done
    printf '%s\n' 'Public upstream certificate chain/purpose/127.0.0.1 SAN verification:'
    if timeout 3s openssl verify -CAfile "$certificate_root/upstream-ca.pem" -purpose sslserver \
        -verify_ip 127.0.0.1 "$certificate_root/server.pem" 2>&1; then
        printf '%s\n' 'upstream_public_chain_and_ip_ok=True'
    else
        printf '%s\n' 'upstream_public_chain_and_ip_ok=False'
    fi
    printf '%s\n' 'Public edge certificate chain/purpose verification (host match not asserted):'
    if timeout 3s openssl verify -CAfile "$certificate_root/edge-ca.pem" -purpose sslserver \
        "$certificate_root/edge-server.pem" 2>&1; then
        printf '%s\n' 'edge_public_chain_ok=True'
    else
        printf '%s\n' 'edge_public_chain_ok=False'
    fi
fi

section 'Monica bounded read-only diagnostics'
if command -v docker >/dev/null 2>&1; then
    for container in monica-relay monica-pg; do
        if ! timeout 5s docker inspect --format 'monica_state: name={{.Name}} status={{.State.Status}} exit_code={{.State.ExitCode}} restart_count={{.RestartCount}}' "$container" 2>/dev/null; then
            printf 'monica_state: name=%s available=False\n' "$container"
        fi
    done
    # Never load a private config or print exception text. Both probes preserve
    # certificate/SAN verification against the owner CA and have hard bounds.
    tls_probe='import json,os,ssl,sys,urllib.request
label=sys.argv[2]
if label=="container":print("monica_container_default_uid_ok="+str(os.geteuid()==10001))
try:
    context=ssl.create_default_context(cafile=sys.argv[1])
    with urllib.request.urlopen("https://127.0.0.1:8780/health",context=context,timeout=3) as response:
        value=json.loads(response.read(16385))
        ok=response.getcode()==200 and value.get("protocol")=="monica.executor.v1" and value.get("status")=="ok"
    print("monica_"+label+"_tls_health_ok="+str(ok))
except Exception as error:
    print("monica_"+label+"_tls_health_ok=False error_class="+type(error).__name__)'
    if ! timeout 6s docker exec monica-relay python -c "$tls_probe" /run/monica/upstream-ca.pem container 2>/dev/null; then
        printf '%s\n' 'monica_container_tls_health_ok=False error_class=ProbeProcessUnavailableOrTimedOut'
    fi
    if ! timeout 6s python3 -c "$tls_probe" /opt/monica-relay/private/upstream-ca.pem host 2>/dev/null; then
        printf '%s\n' 'monica_host_tls_health_ok=False error_class=ProbeProcessUnavailableOrTimedOut'
    fi
fi

section 'Service states'
if command -v systemctl >/dev/null 2>&1; then
    for service in nginx postgresql docker ssh sshd; do
        state=$(systemctl is-active "$service" 2>/dev/null || true)
        printf '%s: %s\n' "$service" "${state:-unavailable}"
    done
else
    printf '%s\n' 'systemctl: unavailable'
fi

section 'Listening TCP/UDP addresses and ports (no process arguments)'
if command -v ss >/dev/null 2>&1; then
    ss -H -lntu 2>/dev/null || true
elif command -v netstat >/dev/null 2>&1; then
    netstat -lntu 2>/dev/null || true
else
    printf '%s\n' 'ss/netstat: unavailable'
fi

section 'Nginx configuration paths'
for path in /etc/nginx/nginx.conf /usr/local/nginx/conf/nginx.conf /etc/nginx/conf.d /etc/nginx/sites-available /etc/nginx/sites-enabled; do
    [[ -e $path ]] && printf 'path: %s\n' "$path"
done
if command -v nginx >/dev/null 2>&1; then
    section 'Nginx allowed metadata only'
    inspect_nginx host nginx || true
else
    printf '%s\n' 'nginx config metadata: nginx executable unavailable'
fi

if command -v docker >/dev/null 2>&1; then
    section 'Running containers: explicit name/image/ports only'
    docker ps --format 'name={{.Names}} image={{.Image}} ports={{.Ports}}' 2>/dev/null || true
    section 'Docker network names and drivers only'
    docker network ls --format 'name={{.Name}} driver={{.Driver}}' 2>/dev/null || true
    section 'Per-container mounts, networking and Nginx metadata'
    while IFS= read -r container_id; do
        [[ $container_id =~ ^[a-f0-9]+$ ]] || continue
        # Never print docker inspect wholesale: Env/labels/arguments are excluded.
        identity=$(docker inspect --format '{{.Name}} {{.Config.Image}}' "$container_id" 2>/dev/null) || continue
        printf '\ncontainer_context: %s\n' "$identity"
        docker inspect --format 'network_mode={{.HostConfig.NetworkMode}} ports={{json .NetworkSettings.Ports}}' "$container_id" 2>/dev/null || true
        docker inspect --format '{{range .Mounts}}{{printf "mount: type=%s source=%s destination=%s readOnly=%t\n" .Type .Source .Destination (not .RW)}}{{end}}' "$container_id" 2>/dev/null || true
        docker inspect --format '{{range $name,$network := .NetworkSettings.Networks}}{{printf "attached_network: %s\n" $name}}{{end}}' "$container_id" 2>/dev/null || true
        case "${identity,,}" in
            *nginx*|*openresty*|*tengine*|*linuxserver/swag*)
                printf '%s\n' 'Nginx-class container: inspecting allowlisted configuration metadata'
                inspect_nginx "$identity" docker exec "$container_id" nginx || \
                    inspect_nginx "$identity" docker exec "$container_id" /usr/local/openresty/nginx/sbin/nginx || \
                    inspect_nginx "$identity" docker exec "$container_id" /usr/sbin/nginx || true
                # The mount table is already authorized metadata. Search only
                # candidate config filenames under relevant mounted directories.
                while IFS=$'\t' read -r source destination; do
                    [[ -n $source && -n $destination ]] && candidate_config_paths "$source" "$destination"
                done < <(docker inspect --format '{{range .Mounts}}{{printf "%s\t%s\n" .Source .Destination}}{{end}}' "$container_id" 2>/dev/null)
                ;;
        esac
    done < <(docker ps --quiet 2>/dev/null)
fi

section 'Inspection finished'
printf '%s\n' 'Read-only inventory completed; no deployment or server configuration change requested.'
