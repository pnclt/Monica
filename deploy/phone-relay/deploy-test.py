"""Synthetic validation/rollback checks only; never connect to Docker or ECS."""
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

HERE=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('configure',HERE/'deploy-configure.py')
configure=importlib.util.module_from_spec(spec);spec.loader.exec_module(configure)
BASH=shutil.which('bash') or (str(Path('C:/Program Files/Git/bin/bash.exe')) if os.name=='nt' else None)


class ConfigurationTests(unittest.TestCase):
    def test_server_never_pulls_or_builds_and_runner_preserves_digest_evidence(self):
        remote=(HERE/'deploy-remote.sh').read_text()
        runner=(HERE/'deploy.sh').read_text()
        self.assertNotIn('docker pull ',remote)
        self.assertNotIn('docker build ',remote)
        for line in remote.splitlines():
            if 'docker run ' in line:self.assertIn('--pull=never',line)
        self.assertIn('docker save python:3.12-slim-bookworm postgres:17-bookworm',runner)
        self.assertIn('docker load >/dev/null',runner)
        self.assertIn('runner_resolved_image_evidence=',remote)
        self.assertIn("actual['Id']!=row['image_id']",remote)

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
    def test_shell_syntax(self):
        for name in ('deploy.sh','deploy-remote.sh','deploy-pg-init.sh'):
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


if __name__=='__main__':unittest.main(verbosity=2)
