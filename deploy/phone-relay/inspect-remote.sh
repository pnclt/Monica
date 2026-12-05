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
    docker_storage_root=$(timeout 4s docker info --format '{{.DockerRootDir}}' 2>/dev/null || true)
    if [[ -n $docker_storage_root ]]; then
        timeout 3s python3 - "$docker_storage_root" <<'STORAGE_PROBE'
import os,sys
try:
    value=os.statvfs(sys.argv[1])
    print("docker_storage_available_bytes="+str(value.f_bavail*value.f_frsize)+" docker_storage_total_bytes="+str(value.f_blocks*value.f_frsize))
except Exception:print("docker_storage_query_ok=False")
STORAGE_PROBE
    else
        printf '%s\n' 'docker_storage_query_ok=False'
    fi
    if ! docker compose version --short 2>/dev/null; then
        printf '%s\n' 'Docker Compose plugin: unavailable'
    fi
fi
version docker-compose

section 'Bounded Monica deployment-stage evidence'
deployment_stage_probe='import json,os,re,time
from pathlib import Path
def metadata(directory):
    root=Path(directory)
    try:
        with (root/"current-commit").open("r") as stream:value=stream.read(129).strip()
        valid=bool(re.fullmatch(r"[a-f0-9]{40}",value))
        print("deployed_current_commit="+value if valid else "deployed_current_commit_valid=False")
    except Exception:print("deployed_current_commit_available=False")
    try:
        with (root/"input.json").open("rb") as stream:raw=stream.read(65537)
        if len(raw)>65536:raise ValueError()
        value=json.loads(raw.decode("utf8"))
        if not isinstance(value,dict):raise ValueError()
        for key,pattern in (("commit",r"[a-f0-9]{40}"),("run_id",r"[0-9]+-[0-9]+"),("operation",r"deploy|bootstrap")):
            item=value.get(key)
            if isinstance(item,str) and re.fullmatch(pattern,item):print("deployment_input_"+key+"="+item)
            else:print("deployment_input_"+key+"_valid=False")
    except Exception:print("deployment_input_available=False")
def docker_binary(executable):
    if executable.endswith(" (deleted)"):executable=executable[:-10]
    return os.path.basename(executable)=="docker"
def is_docker_load(executable,argv):
    if not docker_binary(executable) or len(argv)<2:return False
    arguments=list(argv[1:])
    values=(b"--config",b"--context",b"-c",b"--host",b"-H",b"--log-level",b"-l",b"--tlscacert",b"--tlscert",b"--tlskey")
    booleans=(b"--debug",b"-D",b"--tls",b"--tlsverify")
    while arguments and arguments[0].startswith(b"-"):
        flag=arguments[0].split(b"=",1)[0]
        if flag in values:
            count=1 if b"=" in arguments[0] else 2
            if len(arguments)<count:return False
            arguments=arguments[count:]
        elif flag in booleans:arguments=arguments[1:]
        else:return False
    return bool(arguments and (arguments[0]==b"load" or arguments[:2]==[b"image",b"load"]))
def load_pids(directory):
    pids=[]
    for process in Path(directory).iterdir():
        if not process.name.isdigit():continue
        try:
            executable=os.readlink(str(process/"exe"))
            # Only Docker binaries have their command-line bytes read. Never
            # read environ or print any process argument or other applications.
            if not docker_binary(executable):continue
            with (process/"cmdline").open("rb") as stream:raw=stream.read(8193)
            if len(raw)>8192:continue
            if is_docker_load(executable,raw.rstrip(b"\0").split(b"\0")):pids.append(int(process.name))
        except (OSError,ValueError):continue
    return sorted(pids)
def load_count(directory):return len(load_pids(directory))
def load_sample(directory,pid,ticks=None):
    root=Path(directory);process=root/str(pid)
    with (process/"stat").open("r") as stream:raw=stream.read(8193)
    if len(raw)>8192:raise ValueError()
    fields=raw[raw.rfind(")")+1:].split()
    started=int(fields[19]);cpu=int(fields[11])+int(fields[12])
    clock=ticks or os.sysconf("SC_CLK_TCK")
    with (root/"uptime").open("r") as stream:uptime=float(stream.read(128).split()[0])
    with (process/"io").open("r") as stream:raw=stream.read(4097)
    if len(raw)>4096:raise ValueError()
    counters={}
    for line in raw.splitlines():
        key,_,value=line.partition(":")
        if key in ("rchar","wchar"):counters[key]=int(value.strip())
    if set(counters)!={"rchar","wchar"} or min(counters.values())<0:raise ValueError()
    return dict(counters,pid=pid,start_ticks=started,cpu_ms=cpu*1000//clock,elapsed_ms=max(0,int((uptime-started/clock)*1000)))
def load_progress(directory,pid):
    try:first=load_sample(directory,pid)
    except (OSError,ValueError,IndexError):
        print("docker_load_progress_pid="+str(pid)+" initial_sample_available=False");return
    print("docker_load_sample_start="+json.dumps(first,sort_keys=True),flush=True)
    began=time.monotonic();time.sleep(5)
    try:last=load_sample(directory,pid)
    except (OSError,ValueError,IndexError):
        print("docker_load_progress_pid="+str(pid)+" same_process_available=False");return
    if first["start_ticks"]!=last["start_ticks"]:
        print("docker_load_progress_pid="+str(pid)+" pid_reused=True");return
    print("docker_load_sample_end="+json.dumps(last,sort_keys=True))
    delta={key:last[key]-first[key] for key in ("rchar","wchar","cpu_ms")}
    delta.update(pid=pid,sample_interval_ms=round((time.monotonic()-began)*1000),byte_progress_observed=delta["rchar"]>0 or delta["wchar"]>0)
    print("docker_load_progress="+json.dumps(delta,sort_keys=True))
if __name__=="__main__":
    metadata("/opt/monica-relay/private")
    try:
        pids=load_pids("/proc");count=len(pids)
        print("exact_docker_load_process_present="+str(count>0)+" exact_docker_load_process_count="+str(count))
        if pids:load_progress("/proc",pids[0])
    except Exception:print("exact_docker_load_process_query_ok=False")'
if ! timeout 12s python3 -c "$deployment_stage_probe" 2>/dev/null; then
    printf '%s\n' 'deployment_stage_probe_ok=False error_class=ProbeProcessUnavailableOrTimedOut'
fi
if command -v docker >/dev/null 2>&1; then
    timeout 4s docker image ls --format '{{.Tag}}' monica-relay 2>/dev/null | python3 -c 'import re,sys
tags=[line.strip() for line in sys.stdin if re.fullmatch(r"[a-f0-9]{40}",line.strip())]
for tag in tags[:5]:print("recent_relay_image_commit_tag="+tag)
print("recent_relay_image_commit_tag_count="+str(len(tags[:5])))' || true
fi

section 'Read-only inbound HTTPS firewall diagnosis'
if command -v firewall-cmd >/dev/null 2>&1; then
    firewall_state=$(timeout 3s firewall-cmd --state 2>/dev/null || true)
    printf 'firewalld_running=%s\n' "$([[ $firewall_state == running ]] && printf True || printf False)"
    default_zone=$(timeout 3s firewall-cmd --get-default-zone 2>/dev/null || true)
    active_zones=$(timeout 3s firewall-cmd --get-active-zones 2>/dev/null | awk '/^[^[:space:]]/{print $1}' || true)
    while IFS= read -r zone; do
        [[ $zone =~ ^[a-zA-Z0-9_.-]+$ ]] || continue
        https=$(timeout 3s firewall-cmd --zone "$zone" --query-service=https 2>/dev/null || true)
        tcp443=$(timeout 3s firewall-cmd --zone "$zone" --query-port=443/tcp 2>/dev/null || true)
        printf 'firewalld_zone: name=%s default=%s https_service_allowed=%s tcp443_allowed=%s\n' "$zone" \
            "$([[ $zone == "$default_zone" ]] && printf True || printf False)" \
            "$([[ $https == yes ]] && printf True || printf False)" \
            "$([[ $tcp443 == yes ]] && printf True || printf False)"
    done < <(printf '%s\n%s\n' "$default_zone" "$active_zones" | sort -u)
else
    printf '%s\n' 'firewalld_installed=False'
fi

# Parse rules in memory, never print full rules, address values or comments.
firewall_parser='import shlex,sys
family,chain=sys.argv[1:3]
for raw in sys.stdin:
    try:fields=shlex.split(raw)
    except ValueError:continue
    if len(fields)<2:continue
    if fields[0]=="-P" and fields[2] in ("ACCEPT","DROP"):
        print("firewall_policy: family="+family+" chain="+chain+" policy="+fields[2]);continue
    if fields[0]!="-A":continue
    def option(*names):
        for i,field in enumerate(fields[:-1]):
            if field in names:return fields[i+1]
        return None
    protocol=option("-p","--protocol")
    if protocol not in (None,"tcp","all","6"):continue
    action=option("-j","--jump")
    if action not in ("ACCEPT","DROP","REJECT","RETURN","DOCKER-USER","DOCKER","DOCKER-FORWARD"):continue
    ports=option("--dport","--destination-port","--dports","--destination-ports")
    def selected(port):
        if ports is None:return True
        for item in ports.split(","):
            try:
                if ":" in item:
                    low,high=item.split(":",1)
                    if int(low or 0)<=port<=int(high or 65535):return True
                elif int(item)==port:return True
            except ValueError:pass
        return False
    matches=[str(port) for port in (80,443) if selected(port)]
    if not matches:continue
    source=option("-s","--source") is not None
    destination=option("-d","--destination") is not None
    interface=option("-i","-o","--in-interface","--out-interface") is not None
    print("firewall_rule_summary: family={0} chain={1} tcp_dest_ports={2} action={3} source_scoped={4} destination_scoped={5} interface_scoped={6} additional_conditions_possible=True".format(family,chain,",".join(matches),action,source,destination,interface))'
for binary in iptables ip6tables; do
    if command -v "$binary" >/dev/null 2>&1; then
        for chain in INPUT FORWARD DOCKER-USER; do
            timeout 4s "$binary" -w 2 -S "$chain" 2>/dev/null | python3 -c "$firewall_parser" "$binary" "$chain"
            table_status=${PIPESTATUS[0]}
            [[ $table_status == 0 ]] || printf 'firewall_chain_available: family=%s chain=%s available=False\n' "$binary" "$chain"
        done
    else
        printf 'firewall_tool: name=%s installed=False\n' "$binary"
    fi
done

section 'Aliyun CLI availability and metadata role presence only'
if command -v aliyun >/dev/null 2>&1; then
    aliyun_version=$(timeout 3s aliyun version 2>/dev/null | head -n 1 | grep -Eo '[0-9]+\.[0-9]+\.[0-9]+' | head -n 1 || true)
    printf 'aliyun_cli_installed=True version_available=%s\n' "$([[ -n $aliyun_version ]] && printf True || printf False)"
else
    printf '%s\n' 'aliyun_cli_installed=False version_available=False'
fi
# Never request /security-credentials/ROLE, which returns temporary credentials.
# IMDSv2 token stays only in process memory and is never printed or persisted.
if ! timeout 7s python3 -c 'import http.client
try:
    headers={}
    connection=http.client.HTTPConnection("100.100.100.200",80,timeout=2)
    connection.request("PUT","/latest/api/token",headers={"X-aliyun-ecs-metadata-token-ttl-seconds":"60"})
    response=connection.getresponse();token=response.read(2048)
    if response.status==200:headers["X-aliyun-ecs-metadata-token"]=token.decode("ascii")
    connection.close()
    connection=http.client.HTTPConnection("100.100.100.200",80,timeout=2)
    connection.request("GET","/latest/meta-data/ram/security-credentials/",headers=headers)
    response=connection.getresponse();body=response.read(4096)
    query_ok=response.status in (200,404)
    present=response.status==200 and bool(body.strip())
    connection.close()
    print("imds_role_query_ok="+str(query_ok)+" attached_ram_role_present="+str(present))
except Exception as error:
    print("imds_role_query_ok=False attached_ram_role_present=False error_class="+type(error).__name__)' 2>/dev/null; then
    printf '%s\n' 'imds_role_query_ok=False attached_ram_role_present=False error_class=ProbeProcessUnavailableOrTimedOut'
fi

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

section 'Managed Agent allowlisted metadata only'
# Use the existing container-local administrative socket, never a password,
# config file, application token, notification payload or model credential.
if command -v docker >/dev/null 2>&1; then
    if timeout 8s docker exec -i --user postgres monica-pg \
        psql -X -w -q -t -A --username monica_admin --dbname monica_relay \
        --set ON_ERROR_STOP=1 2>/dev/null <<'MANAGED_METADATA_SQL'
BEGIN READ ONLY;
SET LOCAL statement_timeout = '2500ms';
SET LOCAL lock_timeout = '500ms';
SET LOCAL search_path = pg_catalog, public;
SELECT json_build_object(
 'kind','managed_agent',
 'account_id',CASE WHEN a.account_id ~ '^[A-Za-z0-9_.-]{1,96}$' THEN a.account_id END,
 'agent_id',CASE WHEN a.agent_id ~ '^[a-f0-9-]{36}$' THEN a.agent_id END,
 'identity_id',CASE WHEN a.identity_id ~ '^[a-f0-9-]{36}$' THEN a.identity_id END,
 'device_id',CASE WHEN a.device_id ~ '^[A-Za-z0-9_.-]{1,96}$' THEN a.device_id END,
 'enabled',a.enabled,'allow_reply',a.allow_reply,'config_version',a.updated_at_ms,
 'model_provider',CASE WHEN a.model->>'provider' IN ('openai_compatible','qwen_native','codex_bot') THEN a.model->>'provider' END,
 'model_transport',CASE WHEN COALESCE(a.model->>'transport','http') IN ('http','relay') THEN COALESCE(a.model->>'transport','http') END,
 'model_ref',CASE WHEN a.model->>'model' ~ '^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,199}$' AND a.model->>'model' !~ '^(sk-|sk_|token_|setup_|invite_)' THEN a.model->>'model' END,
 'bot_identity_id',CASE WHEN a.model->>'bot_identity_id' ~ '^[a-f0-9-]{36}$' THEN a.model->>'bot_identity_id' END)
FROM public.managed_agents a ORDER BY a.updated_at_ms DESC,a.agent_id LIMIT 10;
SELECT json_build_object(
 'kind','managed_run',
 'account_id',CASE WHEN r.account_id ~ '^[A-Za-z0-9_.-]{1,96}$' THEN r.account_id END,
 'run_id',CASE WHEN r.run_id ~ '^[a-f0-9-]{36}$' THEN r.run_id END,
 'agent_id',CASE WHEN r.agent_id ~ '^[a-f0-9-]{36}$' THEN r.agent_id END,
 'device_id',CASE WHEN r.device_id ~ '^[A-Za-z0-9_.-]{1,96}$' THEN r.device_id END,
 'config_version',r.config_version,
 'state',CASE WHEN r.state IN ('running','completed','skipped','failed','unknown','cancelled') THEN r.state END,
 'reason_code',CASE WHEN r.reason_code ~ '^[a-z0-9_]{1,64}$' THEN r.reason_code END,
 'started_at_ms',r.started_at_ms,'finished_at_ms',r.finished_at_ms,'elapsed_ms',r.elapsed_ms,
 'stages',COALESCE((SELECT json_agg(json_build_object(
    'stage',s.value->>'stage',
    'at_ms',CASE WHEN s.value->>'at_ms' ~ '^[0-9]{1,16}$' THEN (s.value->>'at_ms')::bigint END,
    'command_id',CASE WHEN s.value->>'command_id' ~ '^[a-f0-9-]{36}$' THEN s.value->>'command_id' END,
    'name',CASE WHEN s.value->>'name' IN ('capture','observe','notification.open','tap','swipe','back','input_text','app.open','app.background') THEN s.value->>'name' END,
    'status',CASE WHEN s.value->>'status' IN ('accepted','prepared','dispatched','executed','failed','expired','cancelled','unknown') THEN s.value->>'status' END,
    'reason_code',CASE WHEN s.value->>'reason_code' ~ '^[a-z0-9_]{1,64}$' THEN s.value->>'reason_code' END,
    'elapsed_ms',CASE WHEN s.value->>'elapsed_ms' ~ '^[0-9]{1,10}$' THEN (s.value->>'elapsed_ms')::bigint END,
    'chat_verified',CASE WHEN jsonb_typeof(s.value->'chat_verified')='boolean' THEN s.value->'chat_verified' END,
    'perception_trustworthy',CASE WHEN jsonb_typeof(s.value->'perception_trustworthy')='boolean' THEN s.value->'perception_trustworthy' END,
    'chat_title_present',CASE WHEN jsonb_typeof(s.value->'chat_title_present')='boolean' THEN s.value->'chat_title_present' END,
    'visible_line_count',CASE WHEN s.value->>'visible_line_count' ~ '^[0-9]{1,5}$' THEN (s.value->>'visible_line_count')::integer END,
    'reply_verified',CASE WHEN jsonb_typeof(s.value->'reply_verified')='boolean' THEN s.value->'reply_verified' END,
    'app_backgrounded',CASE WHEN jsonb_typeof(s.value->'app_backgrounded')='boolean' THEN s.value->'app_backgrounded' END,
    'context_turns',CASE WHEN s.value->>'context_turns' ~ '^[0-9]{1,2}$' THEN (s.value->>'context_turns')::integer END,
    'history_source',CASE WHEN s.value->>'history_source' IN ('verified_turns','visible_chat_only','identity_ambiguous','none') THEN s.value->>'history_source' END
  ) ORDER BY s.ordinality) FROM (
    SELECT stage.value,stage.ordinality
    FROM jsonb_array_elements(CASE WHEN jsonb_typeof(r.stages)='array' THEN r.stages ELSE '[]'::jsonb END) WITH ORDINALITY AS stage(value,ordinality)
    WHERE stage.value->>'stage' IN ('notification_claimed','notification_chat_verified','notification_chat_waiting','notification_chat_check_failed','context_identity_ambiguous','context_loaded','model_request','waiting_bot','model_response','command_prepared','command_receipt','send_attempt','reply_effect_verified','context_saved','context_save_failed','app_background_completed','app_background_unsupported','app_background_failed')
    ORDER BY stage.ordinality DESC LIMIT 24
  ) s),'[]'::json))
FROM (SELECT account_id,run_id,agent_id,device_id,config_version,state,reason_code,started_at_ms,finished_at_ms,elapsed_ms,stages
      FROM public.managed_agent_runs ORDER BY started_at_ms DESC,run_id DESC LIMIT 10) r;
ROLLBACK;
MANAGED_METADATA_SQL
    then
        printf '%s\n' 'managed_metadata_query_ok=True read_only=True max_agents=10 max_runs=10 max_stages_per_run=24'
    else
        printf '%s\n' 'managed_metadata_query_ok=False read_only=True diagnostics_suppressed=True'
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
