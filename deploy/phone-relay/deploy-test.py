"""Synthetic validation/rollback checks only; never connect to Docker or ECS."""
import importlib.util
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import tarfile
import unittest
from unittest import mock

HERE=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('configure',HERE/'deploy-configure.py')
configure=importlib.util.module_from_spec(spec);spec.loader.exec_module(configure)
image_spec=importlib.util.spec_from_file_location('image_evidence',HERE/'deploy-image-evidence.py')
image_evidence=importlib.util.module_from_spec(image_spec);image_spec.loader.exec_module(image_evidence)
apk_spec=importlib.util.spec_from_file_location('fetch_apk',HERE/'deploy-fetch-apk.py')
fetch_apk=importlib.util.module_from_spec(apk_spec);apk_spec.loader.exec_module(fetch_apk)
BASH=shutil.which('bash') or (str(Path('C:/Program Files/Git/bin/bash.exe')) if os.name=='nt' else None)


class ConsumerDeliveryTests(unittest.TestCase):
    def test_scoped_download_needs_no_owner_or_repository_write_token(self):
        data=b'PK\x03\x04'+b'public-consumer-apk'*(65536)
        env={'MONICA_APK_ASSET_ID':'123','MONICA_APK_SHA256':hashlib.sha256(data).hexdigest(),
             'MONICA_APK_DOWNLOAD_URL':'https://release-assets.githubusercontent.com/one-apk?expires=synthetic'}
        with tempfile.TemporaryDirectory() as folder,mock.patch.dict(os.environ,env,clear=True),mock.patch.object(fetch_apk.urllib.request,'build_opener') as api,mock.patch.object(fetch_apk.urllib.request,'urlopen',return_value=io.BytesIO(data)) as download:
            target=Path(folder)/'consumer.apk'
            with contextlib.redirect_stdout(io.StringIO()):fetch_apk.fetch(target)
            self.assertEqual(target.read_bytes(),data)
            api.assert_not_called()
            self.assertIsNone(download.call_args[0][0].get_header('Authorization'))

    def test_redirect_drops_api_credential_and_enforces_pinned_bytes(self):
        import urllib.error
        data=b'PK\x03\x04'+b'synthetic-apk-byte'*(65536)
        digest=hashlib.sha256(data).hexdigest()
        error=urllib.error.HTTPError('https://api.github.com/',302,'redirect',{'Location':'https://release-assets.githubusercontent.com/test-asset'},None)
        opener=mock.Mock();opener.open.side_effect=error
        env={'MONICA_APK_ASSET_ID':'123','MONICA_APK_SHA256':digest,'GH_TOKEN':'SYNTHETIC_GITHUB_TOKEN'}
        with tempfile.TemporaryDirectory() as folder,mock.patch.dict(os.environ,env),mock.patch.object(fetch_apk.urllib.request,'build_opener',return_value=opener),mock.patch.object(fetch_apk.urllib.request,'urlopen',return_value=io.BytesIO(data)) as download:
            target=Path(folder)/'monica.apk'
            with contextlib.redirect_stdout(io.StringIO()):fetch_apk.fetch(target)
            self.assertEqual(target.read_bytes(),data)
            self.assertIsNone(download.call_args[0][0].get_header('Authorization'))
            self.assertEqual(opener.open.call_args[0][0].get_header('Authorization'),'Bearer SYNTHETIC_GITHUB_TOKEN')
            with mock.patch.dict(os.environ,{'MONICA_APK_SHA256':'0'*64}):
                download.return_value=io.BytesIO(data)
                with self.assertRaises(ValueError):fetch_apk.fetch(Path(folder)/'wrong.apk')
            self.assertFalse((Path(folder)/'wrong.apk').exists())
            self.assertFalse((Path(folder)/'wrong.part').exists())

    def test_untrusted_redirect_never_receives_download_request(self):
        import urllib.error
        env={'MONICA_APK_ASSET_ID':'123','MONICA_APK_SHA256':'0'*64,'GH_TOKEN':'SYNTHETIC_GITHUB_TOKEN'}
        opener=mock.Mock();opener.open.side_effect=urllib.error.HTTPError('https://api.github.com/',302,'redirect',{'Location':'https://untrusted.example/private'},None)
        with mock.patch.dict(os.environ,env),mock.patch.object(fetch_apk.urllib.request,'build_opener',return_value=opener),mock.patch.object(fetch_apk.urllib.request,'urlopen') as download:
            with self.assertRaises(ValueError):fetch_apk.fetch('unused.apk')
            download.assert_not_called()


class ConfigurationTests(unittest.TestCase):
    def test_codex_bot_curated_image_sources_and_release_version(self):
        expected=('services/codex-bot/relay_bot.py','services/codex-bot/monica_codex_bot.py','services/codex-bot/README.md','services/visual-agent/monica_visual/__init__.py','services/visual-agent/monica_visual/codex_backend.py')
        docker=(HERE/'Dockerfile').read_text();transport=(HERE/'deploy.sh').read_text();workflow=(HERE.parents[1]/'.github/workflows/monica-ecs-deploy.yml').read_text()
        for name in expected:
            self.assertIn(name,docker);self.assertIn(name,transport);self.assertIn(name,workflow)
        self.assertNotIn('COPY services/codex-bot /',docker);self.assertNotIn('COPY services/visual-agent /',docker)
        self.assertIn('COPY services/phone-relay/requirements.lock /app/services/phone-relay/requirements.lock',docker)
        self.assertIn("'consumer_apk_version': '0.8.3'",(HERE/'deploy-configure.py').read_text())

    def test_legacy_endpoint_is_saved_before_pending_http_deploy_and_survives_failure(self):
        value={'operation':'deploy','commit':'a'*40,'run_id':'123-1','public_host':'192.0.2.10'}
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);private=root/'private';private.mkdir()
            with mock.patch.object(configure.os,'chown',create=True):
                configure.configure(root,dict(value))
                legacy=json.loads((private/'input.json').read_text());legacy.pop('public_scheme')
                (private/'input.json').write_text(json.dumps(legacy))
                (private/'installed').touch()
                (private/'config.json').chmod(0o600)
                configure.configure(root,dict(value,public_scheme='http'))
                self.assertEqual(json.loads((private/'public-endpoint.json').read_text())['public_scheme'],'https')
                # No successful deployment finalization: simulate rollback and
                # refresh using only the last installed transport.
                (private/'config.json').chmod(0o600)
                refresh=configure.configure(root,dict(value,operation='bootstrap',public_scheme='http'))
                self.assertEqual(refresh['base_url'],'https://192.0.2.10/monica')
                self.assertIs(refresh['allow_insecure_http'],False)
            for path in private.iterdir():path.chmod(0o600)

    def test_public_http_requires_explicit_scheme_and_bootstrap_reuses_installed_endpoint(self):
        value={'operation':'deploy','commit':'a'*40,'run_id':'123-1','public_host':'192.0.2.10'}
        default=configure.validate_input(dict(value,allow_insecure_http=True))
        self.assertEqual(default['base_url'],'https://192.0.2.10/monica')
        self.assertFalse(default['allow_insecure_http'])
        http=configure.validate_input(dict(value,public_scheme='http'))
        self.assertEqual(http['base_url'],'http://192.0.2.10/monica')
        self.assertEqual(http['curl_resolve'],'192.0.2.10:80:127.0.0.1')
        self.assertEqual(http['tls_mode'],'plaintext-development')
        self.assertIs(http['allow_insecure_http'],True)
        with self.assertRaises(ValueError):configure.validate_input(dict(value,public_scheme='ftp'))
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);private=root/'private';private.mkdir()
            with mock.patch.object(configure.os,'chown',create=True):
                configure.configure(root,dict(value,public_scheme='http'))
                (private/'installed').touch()
                (private/'public-endpoint.json').write_text(json.dumps({'public_host':'192.0.2.10','public_scheme':'http'}))
                (private/'config.json').chmod(0o600)
                refreshed=configure.configure(root,dict(value,operation='bootstrap',public_scheme='https',public_host='different.example.test'))
                self.assertEqual(refreshed['base_url'],'http://192.0.2.10/monica')
            for path in private.iterdir():path.chmod(0o600)

    def test_nginx_dynamic_upstream_keeps_business_start_independent_of_relay_dns(self):
        remote=(HERE/'deploy-remote.sh').read_text()
        edge=remote.split('cat > "$sites/monica-edge.conf" <<EDGE',1)[1].split('\nEDGE',1)[0]
        self.assertIn('upstream monica_relay_backend {',edge)
        self.assertIn('zone monica_relay_backend 64k;',edge)
        self.assertIn('resolver 127.0.0.11 valid=10s ipv6=off;',edge)
        self.assertIn('server monica-relay:8780 resolve;',edge)
        self.assertLess(edge.index('upstream monica_relay_backend'),edge.index('\nserver {'))
        self.assertIn('proxy_pass https://monica_relay_backend/;',remote)
        self.assertNotIn('proxy_pass https://monica-relay:8780/;',remote)
        self.assertIn('proxy_ssl_name monica-relay;',remote)
        self.assertIn('proxy_ssl_verify on;',remote)

    def test_native_tls_probe_is_nonroot_bounded_and_does_not_publish_host_port(self):
        remote=(HERE/'deploy-remote.sh').read_text()
        self.assertNotIn('-p 127.0.0.1:8780:8780',remote)
        self.assertIn('timeout 6s docker exec monica-relay python',remote)
        probe=remote.split("    native_probe='",1)[1].split("'\n    native_ready",1)[0]
        compile(probe,'synthetic-native-probe','exec')
        self.assertIn('os.geteuid()!=10001',probe)
        self.assertIn('ssl.create_default_context',probe)
        self.assertIn('timeout=3',probe)
        self.assertIn('type(error).__name__',probe)
        self.assertNotIn('str(error)',probe)
        self.assertIn('http.client.HTTPSConnection("127.0.0.1",8780',probe)
        self.assertNotIn('urllib.request',probe)
        self.assertIn('verify_message',probe)
        self.assertIn('[:200]',probe)
        for line in remote.splitlines():
            if 'if curl ' in line or line.lstrip().startswith('curl ') or '$(curl ' in line:
                self.assertIn('--connect-timeout 2 --max-time 5',line)
                self.assertIn("--noproxy '*'",line)

    def test_native_probe_connects_directly_and_never_prints_proxy_value_or_body(self):
        remote=(HERE/'deploy-remote.sh').read_text()
        probe=remote.split("    native_probe='",1)[1].split("'\n    native_ready",1)[0]
        connection=mock.Mock()
        connection.getresponse.return_value.status=200
        connection.getresponse.return_value.read.return_value=b'{"protocol":"monica.executor.v1","status":"ok","extra":"SYNTHETIC_BODY_NOT_LOGGED"}'
        output=io.StringIO()
        with mock.patch('http.client.HTTPSConnection',return_value=connection) as factory, \
             mock.patch('ssl.create_default_context',return_value='SYNTHETIC_CA_CONTEXT'), \
             mock.patch('os.geteuid',return_value=10001,create=True), \
             mock.patch.dict(os.environ,{'HTTPS_PROXY':'http://SYNTHETIC_PROXY_NOT_LOGGED:8080'},clear=True), \
             contextlib.redirect_stdout(output):
            exec(compile(probe,'synthetic-native-probe','exec'),{})
        factory.assert_called_once_with('127.0.0.1',8780,context='SYNTHETIC_CA_CONTEXT',timeout=3)
        connection.request.assert_called_once_with('GET','/health',headers={'Accept':'application/json'})
        self.assertIn('proxy_env_present=True',output.getvalue())
        self.assertIn('native TLS health verified',output.getvalue())
        self.assertNotIn('SYNTHETIC_PROXY_NOT_LOGGED',output.getvalue())
        self.assertNotIn('SYNTHETIC_BODY_NOT_LOGGED',output.getvalue())

    def test_nonroot_image_permissions_and_preflight_before_transfer(self):
        dockerfile=(HERE/'Dockerfile').read_text()
        runner=(HERE/'deploy.sh').read_text()
        self.assertLess(dockerfile.index('RUN chmod -R a+rX /app'),dockerfile.index('USER 10001:10001'))
        self.assertNotIn('chmod -R 777',dockerfile)
        self.assertLess(runner.index('Non-root image module/contract/SQL preflight passed'),runner.index('docker save '))
        self.assertIn('--network none --read-only --cap-drop ALL',runner)
        self.assertIn('import monica_relay.db',runner)
        self.assertIn('import monica_relay.app',runner)
        self.assertIn('with_name("schema.sql").read_text()',runner)

    def test_server_never_pulls_or_builds_and_runner_preserves_digest_evidence(self):
        remote=(HERE/'deploy-remote.sh').read_text()
        runner=(HERE/'deploy.sh').read_text()
        self.assertNotIn('docker pull ',remote)
        self.assertNotIn('docker build ',remote)
        for line in remote.splitlines():
            if 'docker run ' in line:self.assertIn('--pull=never',line)
        self.assertIn('docker save python:3.12-slim-bookworm postgres:17-bookworm',runner)
        transfer=(HERE/'deploy-transfer.py').read_text()
        self.assertIn('docker load < ',transfer)
        self.assertIn('deploy-transfer.py "${transfer_args[@]}"',runner)
        self.assertNotIn('Streaming selected compressed Docker archive over SSH',runner)
        self.assertIn('runner_resolved_image_evidence=',remote)
        self.assertIn('deploy-image-evidence.py" verify',remote)

    def test_parallel_transport_preserves_original_ssh_prefix_and_both_archives(self):
        runner=(HERE/'deploy.sh').read_text()
        block=runner.split("<<'SSH_ARGV'\n",1)[1].split('\nSSH_ARGV',1)[0]
        import sys
        with tempfile.TemporaryDirectory() as folder:
            target=Path(folder)/'ssh.json'
            expected=['-F','/dev/null','-o','StrictHostKeyChecking=yes','--','example.invalid']
            with mock.patch.object(sys,'argv',['probe',str(target),*expected]):exec(compile(block,'synthetic-ssh-prefix','exec'),{})
            self.assertEqual(json.loads(target.read_text()),['ssh',*expected])
        self.assertIn('--payload "$private/payload.tar.gz"',runner)
        self.assertIn('--images "$selected_bundle"',runner)

    def test_addresses_and_no_configuration_injection(self):
        valid={'operation':'deploy','commit':'a'*40,'run_id':'123-1','public_host':'192.0.2.10'}
        self.assertEqual(configure.validate_input(dict(valid))['san'],'IP:192.0.2.10')
        self.assertEqual(configure.validate_input(dict(valid,public_host='relay.example.test'))['base_url'],'https://relay.example.test/monica')
        self.assertEqual(configure.validate_input(dict(valid,public_host='2001:db8::1'))['base_url'],'https://[2001:db8::1]/monica')
        for field,bad in (('public_host','host; include /secret;'),('public_host','a\nserver {}'),('operation','destroy'),('run_id','../../x'),('commit','HEAD;evil')):
            with self.assertRaises(ValueError):configure.validate_input(dict(valid,**{field:bad}))

    def test_private_configuration_is_separate_from_admin_credentials(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'private').mkdir()
            # Windows has no chown; exercise serialization with an inert owner hook.
            chown=getattr(configure.os,'chown',None)
            configure.os.chown=lambda *args:None
            try:
                configure.configure(root,{'operation':'deploy','commit':'a'*40,'run_id':'123-1','public_host':'192.0.2.10'})
                first=(root/'private/app-password').read_bytes()
                self.assertNotEqual(first,(root/'private/admin-password').read_bytes())
                self.assertIn('@monica-pg:5432/monica_relay',(root/'private/config.json').read_text())
                self.assertNotIn('monica_admin',(root/'private/config.json').read_text())
                # Windows emulates chmod(400) with the read-only attribute; the
                # real deployment runs as Linux root and may rewrite its file.
                (root/'private/config.json').chmod(0o600)
                configure.configure(root,{'operation':'bootstrap','commit':'a'*40,'run_id':'124-1','public_host':'192.0.2.10'})
                self.assertEqual(first,(root/'private/app-password').read_bytes())
            finally:
                if chown is None:del configure.os.chown
                else:configure.os.chown=chown
                for path in (root/'private').iterdir():path.chmod(0o600)


@unittest.skipUnless(BASH,'Bash required')
class ShellTests(unittest.TestCase):
    def test_rendered_http_route_is_optin_and_upstream_tls_is_preserved(self):
        source=(HERE/'deploy-remote.sh').read_text()
        block='    cat > "$snippets/monica-http-block.conf"'+source.split('    cat > "$snippets/monica-http-block.conf"',1)[1].split('    if ! grep -Fxq',1)[0]
        for scheme in ('https','http'):
            with tempfile.TemporaryDirectory(prefix='monica-route-test-') as folder:
                case=Path(folder);(case/'snippets').mkdir();(case/'sites').mkdir()
                script='''set -euo pipefail
case_dir=$1;public_scheme=$2;public_host=example.test
if command -v cygpath >/dev/null;then case_dir=$(cygpath -u "$case_dir");fi
snippets="$case_dir/snippets";sites="$case_dir/sites"
'''+block
                result=subprocess.run([BASH,'-c',script,'route-test',folder,scheme],capture_output=True,text=True)
                self.assertEqual(result.returncode,0,result.stderr)
                http=(case/'snippets/monica-http-block.conf').read_text()
                if scheme=='https':self.assertEqual(http.count('return 404;'),2)
                else:
                    self.assertIn('include /etc/nginx/snippets/monica-routes.conf;',http)
                    self.assertNotIn('return 404;',http)
                routes=(case/'snippets/monica-routes.conf').read_text()
                self.assertIn('proxy_pass https://monica_relay_backend/;',routes)
                self.assertIn('proxy_ssl_verify on;',routes)
                self.assertIn('proxy_ssl_name monica-relay;',routes)
                self.assertIn('proxy_set_header Upgrade $http_upgrade;',routes)

    def test_shell_syntax(self):
        for name in ('deploy.sh','deploy-remote.sh','deploy-pg-init.sh','deploy-tls.sh'):
            result=subprocess.run([BASH,'-n',name],cwd=HERE,capture_output=True)
            self.assertEqual(result.returncode,0,result.stderr.decode())

    def rollback_case(self,initial):
        source=(HERE/'deploy-remote.sh').read_text()
        rollback='rollback() {'+source.split('rollback() {',1)[1].split('\ntrap rollback EXIT',1)[0]
        with tempfile.TemporaryDirectory(prefix='monica-rollback-') as folder:
            case=Path(folder);(case/'backup').mkdir();(case/'certs').mkdir()
            for name in ('server.pem','server-key.pem'):
                (case/'certs'/name).write_text('NEW '+name)
            if not initial:
                for index,name in enumerate(('server.pem','server-key.pem')):
                    (case/'backup'/('{}.exists'.format(index))).touch()
                    (case/'backup'/('{}.file'.format(index))).write_text('OLD '+name)
            script='''case_dir=$1
if command -v cygpath >/dev/null; then case_dir=$(cygpath -u "$case_dir"); fi
backup="$case_dir/backup"; certs="$case_dir/certs"; web=badminton-web
successful=0; nginx_changed=1; relay_changed=1; connected=1; old=monica-relay-old
cert_dir_created=INITIAL
edge_files=("$certs/server.pem" "$certs/server-key.pem")
managed() { return 0; }; exists() { return 0; }
docker() { printf '%s\\n' "$*" >> "$case_dir/docker.log"; }
'''.replace('INITIAL','1' if initial else '0')+rollback+'\nfalse\nrollback\n'
            result=subprocess.run([BASH,'-c',script,'rollback-test',folder],capture_output=True,text=True)
            self.assertEqual(result.returncode,1,result.stderr)
            log=(case/'docker.log').read_text()
            self.assertLess(log.index('start monica-relay'),log.index('exec badminton-web nginx -t'))
            self.assertIn('network disconnect monica-relay-edge badminton-web',log)
            if initial:self.assertFalse((case/'certs').exists())
            else:
                for name in ('server.pem','server-key.pem'):
                    self.assertEqual((case/'certs'/name).read_text(),'OLD '+name)

    def test_upgrade_rollback_restores_cert_and_key_after_relay(self):self.rollback_case(False)
    def test_initial_rollback_removes_cert_directory_for_retry(self):self.rollback_case(True)


class EncryptionTests(unittest.TestCase):
    @unittest.skipUnless(BASH,'Bash required')
    def test_owner_setup_is_encrypted_and_plaintext_removed_before_delivery(self):
        openssl=shutil.which('openssl')
        if not openssl and os.name=='nt':
            candidate=Path('C:/Program Files/Git/mingw64/bin/openssl.exe')
            if candidate.is_file():openssl=str(candidate)
        if not openssl:self.skipTest('OpenSSL required')
        source=(HERE/'deploy-remote.sh').read_text()
        block='setup_file="$root/data/product-private/setup-$run_id.json"'+source.split('setup_file="$root/data/product-private/setup-$run_id.json"',1)[1].split('\ncp "$root/private/edge-ca.pem"',1)[0]
        script=r'''set -euo pipefail
umask 077
root=$1; recipient=$2; run_id=98765-1
if command -v cygpath >/dev/null; then root=$(cygpath -u "$root");recipient=$(cygpath -u "$recipient");fi
delivery="$root/delivery";mkdir -p "$delivery"
python3() { "$TEST_PYTHON" "$@"; }
fail() { printf '%s\n' "$1" >&2;exit 1; }
'''+block
        with tempfile.TemporaryDirectory(prefix='monica-tmpfs-test-') as folder:
            case=Path(folder);key=case/'recipient-key.pem';cert=case/'recipient.pem'
            result=subprocess.run([openssl,'req','-x509','-newkey','rsa:2048','-nodes','-days','1','-subj','/CN=synthetic-test','-keyout',str(key),'-out',str(cert)],capture_output=True)
            self.assertEqual(result.returncode,0,'Synthetic recipient creation failed')
            plain='{"setup_token":"SYNTHETIC_OWNER_SETUP_NOT_FOR_LOGS","setup_url":"http://192.0.2.10/monica/#setup=SYNTHETIC_OWNER_SETUP_NOT_FOR_LOGS"}'
            setup_dir=case/'data/product-private';setup_dir.mkdir(parents=True)
            (setup_dir/'setup-98765-1.json').write_text(plain)
            import sys
            env=dict(os.environ,TEST_PYTHON=sys.executable.replace('\\','/'))
            result=subprocess.run([BASH,'-c',script,'tmpfs-test',folder,str(cert)],env=env,text=True,capture_output=True)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertNotIn('SYNTHETIC_OWNER_SETUP_NOT_FOR_LOGS',result.stdout+result.stderr)
            self.assertFalse((setup_dir/'setup-98765-1.json').exists())
            decrypted=case/'decrypted.json'
            result=subprocess.run([openssl,'cms','-decrypt','-binary','-inform','DER','-in',str(case/'delivery/setup.enc'),'-inkey',str(key),'-out',str(decrypted)],capture_output=True)
            self.assertEqual(result.returncode,0,'Synthetic bootstrap CMS decryption failed')
            self.assertEqual(json.loads(decrypted.read_text()),json.loads(plain))

    @unittest.skipUnless(BASH,'Bash required')
    def test_real_openssl_chain_cache_and_controlled_ca_repair_preserve_keys(self):
        script=r'''set -euo pipefail
root=$1; helper=$2
if command -v cygpath >/dev/null; then root=$(cygpath -u "$root");helper=$(cygpath -u "$helper");fi
mkdir -p "$root/private"
cat > "$root/default.cnf" <<'CONFIG'
[req]
distinguished_name=dn
x509_extensions=wrong_default
[dn]
CN=wrong-default
[wrong_default]
basicConstraints=critical,CA:FALSE
CONFIG
export OPENSSL_CONF="$root/default.cnf"
source "$helper"
run_id=1-1
ca upstream-ca '/CN=Monica Relay Internal CA'
ca edge-ca '/CN=Monica Development Edge CA'
leaf server upstream-ca '/CN=monica-relay' 'DNS:monica-relay,DNS:localhost,IP:127.0.0.1'
leaf edge-server edge-ca '/CN=Monica Development Relay' 'IP:192.0.2.10'
tls_ca_valid upstream-ca; tls_ca_valid edge-ca
tls_leaf_valid server upstream-ca 'DNS:monica-relay,DNS:localhost,IP:127.0.0.1'
tls_leaf_valid edge-server edge-ca 'IP:192.0.2.10'
cp "$root/private/upstream-ca-key.pem" "$root/original-ca-key"
cp "$root/private/server-key.pem" "$root/original-leaf-key"
cp "$root/private/server.pem" "$root/original-leaf"
ca upstream-ca '/CN=Monica Relay Internal CA'
leaf server upstream-ca '/CN=monica-relay' 'DNS:monica-relay,DNS:localhost,IP:127.0.0.1'
cmp -s "$root/private/server.pem" "$root/original-leaf"
# Replace only the CA public cert with an invalid non-CA, retaining its key.
openssl req -new -x509 -sha256 -days 3650 -key "$root/private/upstream-ca-key.pem" \
    -config "$root/default.cnf" -extensions wrong_default -subj '/CN=Monica Relay Internal CA' \
    -out "$root/private/upstream-ca.pem" >/dev/null 2>&1
if tls_ca_valid upstream-ca; then exit 81; fi
run_id=2-1
ca upstream-ca '/CN=Monica Relay Internal CA'
cmp -s "$root/private/upstream-ca-key.pem" "$root/original-ca-key"
test -s "$root/private/tls-backups/2-1/upstream-ca.pem"
test -s "$root/private/tls-backups/2-1/upstream-ca-key.pem"
leaf server upstream-ca '/CN=monica-relay' 'DNS:monica-relay,DNS:localhost,IP:127.0.0.1'
cmp -s "$root/private/server.pem" "$root/original-leaf"
# A still-unexpired but wrong-SAN leaf must not be reused.
run_id=3-1
leaf server upstream-ca '/CN=monica-relay' 'DNS:wrong.example.test'
if tls_leaf_valid server upstream-ca 'IP:127.0.0.1'; then exit 82; fi
run_id=4-1
leaf server upstream-ca '/CN=monica-relay' 'DNS:monica-relay,DNS:localhost,IP:127.0.0.1'
cmp -s "$root/private/server-key.pem" "$root/original-leaf-key"
test -s "$root/private/tls-backups/4-1/server.pem"
test -s "$root/private/tls-backups/4-1/server-key.pem"
tls_ca_valid upstream-ca; tls_ca_valid edge-ca
tls_leaf_valid server upstream-ca 'DNS:monica-relay,DNS:localhost,IP:127.0.0.1'
tls_leaf_valid edge-server edge-ca 'IP:192.0.2.10'
cp "$root/private/upstream-ca.pem" "$root/ca-before-mismatched-key"
cp "$root/private/edge-ca-key.pem" "$root/private/upstream-ca-key.pem"
run_id=5-1
if ca upstream-ca '/CN=Monica Relay Internal CA'; then exit 83; fi
cmp -s "$root/private/upstream-ca.pem" "$root/ca-before-mismatched-key"
cp "$root/original-ca-key" "$root/private/upstream-ca-key.pem"
tls_ca_valid upstream-ca
openssl version
printf '%s\n' 'Real OpenSSL chain/unique extensions/SAN/cache/CA-key-retention checks passed'
'''
        with tempfile.TemporaryDirectory(prefix='monica-real-tls-') as folder:
            env=dict(os.environ)
            if os.name=='nt':env['MSYS2_ARG_CONV_EXCL']='/CN='
            result=subprocess.run([BASH,'-c',script,'tls-test',folder,str(HERE/'deploy-tls.sh')],
                                  text=True,capture_output=True,env=env)
            self.assertEqual(result.returncode,0,result.stdout+'\n'+result.stderr)
            self.assertIn('Real OpenSSL chain/unique extensions/SAN/cache/CA-key-retention checks passed',result.stdout)

    def test_cms_recipient_roundtrip_keeps_plaintext_out_of_ciphertext(self):
        openssl=shutil.which('openssl')
        if not openssl and os.name=='nt':
            candidate=Path('C:/Program Files/Git/mingw64/bin/openssl.exe')
            if candidate.is_file():openssl=str(candidate)
        if not openssl:self.skipTest('OpenSSL required')
        with tempfile.TemporaryDirectory(prefix='monica-cms-test-') as folder:
            case=Path(folder);plain=case/'synthetic.json';key=case/'key.pem';cert=case/'cert.pem'
            encrypted=case/'bootstrap.enc';decrypted=case/'decrypted.json'
            plain.write_bytes(b'{"agent_key":"SYNTHETIC_TEST_CREDENTIAL_NOT_REAL"}')
            commands=[['req','-x509','-newkey','rsa:2048','-nodes','-days','1','-subj','/CN=synthetic-test','-keyout',str(key),'-out',str(cert)],
                      ['cms','-encrypt','-binary','-aes256','-outform','DER','-in',str(plain),'-out',str(encrypted),str(cert)],
                      ['cms','-decrypt','-binary','-inform','DER','-in',str(encrypted),'-inkey',str(key),'-out',str(decrypted)]]
            for command in commands:
                result=subprocess.run([openssl]+command,capture_output=True)
                self.assertEqual(result.returncode,0,'Synthetic CMS operation failed')
            self.assertEqual(plain.read_bytes(),decrypted.read_bytes())
            self.assertNotIn(b'SYNTHETIC_TEST_CREDENTIAL_NOT_REAL',encrypted.read_bytes())


class ImageEvidenceTests(unittest.TestCase):
    def test_base_cache_requires_both_exact_images_and_final_verify_is_unchanged(self):
        with tempfile.TemporaryDirectory() as folder:
            archive,records,actual=self.fixture(folder,containerd=True)
            evidence=image_evidence.from_archive(archive,records)
            self.assertTrue(image_evidence.cached_bases_match(evidence,[actual,actual]))
            for bad in (dict(actual,Id='sha256:'+'e'*64),dict(actual,Architecture='arm64'),
                        dict(actual,Os='windows'),dict(actual,RootFS={'Type':'layers','Layers':[]})):
                self.assertFalse(image_evidence.cached_bases_match(evidence,[actual,bad]))
            self.assertFalse(image_evidence.cached_bases_match(evidence,[]))  # first install/missing cache
            self.assertFalse(image_evidence.cached_bases_match(evidence,[actual]))  # partial cache
            self.assertFalse(image_evidence.cached_bases_match(evidence[1:],[actual,actual]))
            # A tag race after the read-only cache check still fails the full
            # final verification; cached base equality never skips that gate.
            with contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaises(ValueError):
                    image_evidence.verify(evidence,'a'*40,lambda tag:dict(actual,Id='sha256:'+'f'*64) if tag=='postgres:17-bookworm' else actual)

    def test_cache_cli_is_private_bounded_and_selection_defaults_to_full(self):
        import sys
        runner=(HERE/'deploy.sh').read_text()
        remote=(HERE/'deploy-remote.sh').read_text()
        self.assertIn('selected_bundle="$private/images.tar.gz"',runner)
        self.assertIn('timeout 12s ssh ',runner)
        self.assertIn('timeout 6s docker image inspect --format',runner)
        self.assertIn('> "$private/base-cache.jsonl"',runner)
        self.assertIn('docker save "monica-relay:$GITHUB_SHA"',runner)
        self.assertIn('deploy-image-evidence.py" verify',remote)
        with tempfile.TemporaryDirectory() as folder:
            archive,records,actual=self.fixture(folder)
            evidence=image_evidence.from_archive(archive,records)
            expected=Path(folder)/'evidence.json';expected.write_text(json.dumps(evidence))
            cached=Path(folder)/'cache.jsonl';cached.write_text(json.dumps(actual)+'\n'+json.dumps(actual)+'\n')
            command=[sys.executable,str(HERE/'deploy-image-evidence.py'),'cache',str(expected),str(cached)]
            result=subprocess.run(command,capture_output=True)
            self.assertEqual(result.returncode,0)
            self.assertEqual(result.stdout,b'')
            cached.write_bytes(b' '*(10*1024*1024+1))
            result=subprocess.run(command,capture_output=True)
            self.assertNotEqual(result.returncode,0)
            self.assertEqual(result.stdout,b'')

    def fixture(self,folder,containerd=False,attestation=False):
        tags=['python:3.12-slim-bookworm','postgres:17-bookworm','monica-relay:'+'a'*40]
        config={'architecture':'amd64','os':'linux','rootfs':{'type':'layers','diff_ids':['sha256:'+'b'*64]},'config':{}}
        raw=json.dumps(config,separators=(',',':')).encode()
        digest=hashlib.sha256(raw).hexdigest()
        config_name=('blobs/sha256/'+digest) if containerd else (digest+'.json')
        archive_tags=['docker.io/library/'+tag for tag in tags] if containerd else tags
        manifest=[{'Config':config_name,'RepoTags':archive_tags,'Layers':['layer.tar']}]
        files={config_name:raw}
        if attestation:
            unknown=b'{"architecture":"unknown","os":"unknown","rootfs":{"type":"layers","diff_ids":[]}}'
            files['unknown.json']=unknown
            manifest.append({'Config':'unknown.json','RepoTags':tags,'Layers':[]})
        files['manifest.json']=json.dumps(manifest).encode()
        archive=Path(folder)/'images.tar.gz'
        with tarfile.open(archive,'w:gz') as stream:
            for name,data in files.items():
                member=tarfile.TarInfo(name);member.size=len(data);stream.addfile(member,io.BytesIO(data))
        runner_id='sha256:'+('c'*64 if containerd else digest)
        records=[{'tag':tag,'image_id':runner_id,'repo_digests':['example@sha256:'+'d'*64]} for tag in tags]
        actual={'Id':'sha256:'+digest,'Architecture':'amd64','Os':'linux','RootFS':{'Type':'layers','Layers':config['rootfs']['diff_ids']}}
        return archive,records,actual

    def test_classic_store_config_id_roundtrip(self):
        with tempfile.TemporaryDirectory() as folder:
            archive,records,actual=self.fixture(folder)
            evidence=image_evidence.from_archive(archive,records)
            self.assertTrue(all(image_evidence.matches(row,actual) for row in evidence))
            self.assertEqual(evidence[0]['image_id'],evidence[0]['config_digest'])

    def test_containerd_index_id_differs_but_native_config_matches_not_attestation(self):
        with tempfile.TemporaryDirectory() as folder:
            archive,records,actual=self.fixture(folder,containerd=True,attestation=True)
            evidence=image_evidence.from_archive(archive,records)
            self.assertTrue(all(image_evidence.matches(row,actual) for row in evidence))
            self.assertNotEqual(evidence[0]['image_id'],evidence[0]['config_digest'])
            self.assertEqual(evidence[0]['repo_digests'],records[0]['repo_digests'])
            self.assertFalse(image_evidence.matches(evidence[0],dict(actual,Id='sha256:'+'e'*64)))
            self.assertFalse(image_evidence.matches(evidence[0],dict(actual,Architecture='arm64')))
            self.assertFalse(image_evidence.matches(evidence[0],dict(actual,RootFS={'Type':'layers','Layers':[]})))


if __name__=='__main__':unittest.main(verbosity=2)
