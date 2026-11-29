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
    # nginx -T is consumed directly by an allowlist lexer. Its complete output is
    # never logged or saved, stderr is discarded, and unrelated directives/env
    # values are never emitted. Quoted semicolons and single-line blocks work.
    nginx -T 2>/dev/null | awk '
    function emit(  i,value,first) {
        if (word != "") { fields[++n]=word; word="" }
        first=fields[1]
        if (first ~ /^(listen|server_name|include|ssl_certificate|ssl_certificate_key|ssl_trusted_certificate|ssl_client_certificate)$/) {
            value=""
            for (i=2;i<=n;i++) value=value (i==2?"":" ") fields[i]
            gsub(/[[:cntrl:]]/,"?",value)
            if (value ~ /data:|-----BEGIN/) value="[inline certificate value redacted]"
            if (length(value)>2048) value="[oversized metadata redacted]"
            if (++records<=2000) print "directive: " first " " value
        }
        delete fields; n=0
    }
    /^# configuration file / {
        emit(); path=$0; sub(/^# configuration file /,"",path); sub(/:$/,"",path)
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
            if (c==";" || c=="{" || c=="}") {emit(); continue}
            if (c ~ /[[:space:]]/) {if(word!=""){fields[++n]=word;word=""};continue}
            word=word c
        }
        if (quote=="" && word!="") {fields[++n]=word;word=""}
        else if (quote!="") word=word " "
    }
    END { if(records>2000) print "metadata: truncated after 2000 entries" }
    '
    nginx_status=${PIPESTATUS[0]}
    if [[ $nginx_status -ne 0 ]]; then
        printf '%s\n' 'nginx -T: unavailable/invalid config/permission denied (raw diagnostics suppressed)'
    fi
else
    printf '%s\n' 'nginx config metadata: nginx executable unavailable'
fi

section 'Inspection finished'
printf '%s\n' 'Read-only inventory completed; no deployment or server configuration change requested.'
