"""Local synthetic checks only: no SSH connection or real server/secret access."""
import os
import io
import contextlib
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


HERE = Path(__file__).resolve().parent
BASH = os.environ.get("INSPECT_TEST_BASH") or shutil.which("bash")
if not BASH and os.name == "nt":
    candidate = Path("C:/Program Files/Git/bin/bash.exe")
    if candidate.is_file():
        BASH = str(candidate)


@unittest.skipUnless(BASH, "Bash required for shell/awk checks")
class InspectionTests(unittest.TestCase):
    def test_managed_metadata_projection_is_read_only_bounded_and_excludes_content(self):
        source=(HERE/'inspect-remote.sh').read_text(encoding='utf8')
        block=source.split("section 'Managed Agent allowlisted metadata only'",1)[1].split("section 'Service states'",1)[0]
        query=block.split("<<'MANAGED_METADATA_SQL'\n",1)[1].split('\nMANAGED_METADATA_SQL',1)[0]
        self.assertTrue(query.startswith('BEGIN READ ONLY;'));self.assertTrue(query.rstrip().endswith('ROLLBACK;'))
        self.assertIn("statement_timeout = '2500ms'",query);self.assertIn("lock_timeout = '500ms'",query)
        self.assertIn('FROM public.managed_agents a',query);self.assertIn('FROM public.managed_agent_runs',query)
        self.assertIn('LIMIT 24',query);self.assertEqual(query.count('LIMIT 10'),2)
        for field in ('account_id','agent_id','device_id','config_version','enabled','model_provider','model_transport','bot_identity_id','reason_code','notification_chat_check_failed','notification_chat_waiting','perception_trustworthy','chat_title_present','visible_line_count'):
            self.assertIn(field,query)
        for forbidden in ('role_prompt','model_secret','api_key','config_snapshot','feedback','notification_key','visible_text_lines','sender','raw','messages','.turns','SELECT *'):
            self.assertNotIn(forbidden,query)
        import re
        self.assertIsNone(re.search(r'\b(?:INSERT|UPDATE|DELETE|CREATE|ALTER|DROP|GRANT|REVOKE|COPY|CALL|DO)\b',query,re.I))
        self.assertIn('timeout 8s docker exec -i --user postgres monica-pg',block)
        self.assertIn('psql -X -w -q -t -A --username monica_admin --dbname monica_relay',block)
        self.assertIn('--set ON_ERROR_STOP=1 2>/dev/null',block)
        for forbidden in ('config.json','password','PGPASSWORD','--env','cat /run/secrets'):
            self.assertNotIn(forbidden,block.split("<<'MANAGED_METADATA_SQL'",1)[0].split('\n',3)[-1])

    @unittest.skipUnless((Path('artifacts/phone-relay/dev/infra.json')).is_file(),'Local disposable PostgreSQL required')
    def test_managed_metadata_sql_executes_and_excludes_synthetic_private_fields(self):
        import json,uuid
        import psycopg
        from psycopg import sql
        from psycopg.types.json import Jsonb
        source=(HERE/'inspect-remote.sh').read_text(encoding='utf8')
        query=source.split("<<'MANAGED_METADATA_SQL'\n",1)[1].split('\nMANAGED_METADATA_SQL',1)[0]
        schema='inspect_meta_'+uuid.uuid4().hex
        dsn=json.loads(Path('artifacts/phone-relay/dev/infra.json').read_text())['database_url']
        agent,identity,device,run=[str(uuid.uuid4()) for _ in range(4)]
        with psycopg.connect(dsn,autocommit=True,connect_timeout=3) as connection:
            connection.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))
            try:
                connection.execute(sql.SQL('CREATE TABLE {}.managed_agents(account_id text,agent_id text,identity_id text,device_id text,enabled boolean,allow_reply boolean,updated_at_ms bigint,model jsonb,role_prompt text,model_secret text)').format(sql.Identifier(schema)))
                connection.execute(sql.SQL('CREATE TABLE {}.managed_agent_runs(account_id text,run_id text,agent_id text,device_id text,config_version bigint,state text,reason_code text,started_at_ms bigint,finished_at_ms bigint,elapsed_ms bigint,stages jsonb,feedback jsonb)').format(sql.Identifier(schema)))
                connection.execute(sql.SQL('INSERT INTO {}.managed_agents VALUES(%s,%s,%s,%s,true,true,1,%s,%s,%s)').format(sql.Identifier(schema)),('owner',agent,identity,device,Jsonb({'provider':'codex_bot','transport':'relay','model':'codex','bot_identity_id':identity,'api_key':'SYNTHETIC_PRIVATE_KEY'}),'SYNTHETIC_PRIVATE_ROLE','SYNTHETIC_PRIVATE_SECRET'))
                stages=[{'stage':'notification_chat_check_failed','at_ms':100+i,'reason_code':'notification_message_unverified','perception_trustworthy':True,'chat_title_present':True,'visible_line_count':12,'text':'SYNTHETIC_PRIVATE_NOTICE'} for i in range(30)]
                stages[-1]['stage']='notification_chat_waiting'
                stages.append({'stage':'PRIVATE_STAGE','text':'SYNTHETIC_PRIVATE_NOTICE'})
                connection.execute(sql.SQL('INSERT INTO {}.managed_agent_runs VALUES(%s,%s,%s,%s,1,%s,%s,100,200,100,%s,%s)').format(sql.Identifier(schema)),('owner',run,agent,device,'failed','notification_message_unverified',Jsonb(stages),Jsonb({'text':'SYNTHETIC_PRIVATE_FEEDBACK'})))
                cursor=connection.execute(query.replace('public.managed_',schema+'.managed_'))
                records=[]
                while True:
                    if cursor.description:records.extend(row[0] for row in cursor.fetchall())
                    if not cursor.nextset():break
                self.assertEqual(len(records),2);self.assertTrue(records[0]['enabled']);self.assertEqual(records[0]['model_ref'],'codex')
                self.assertEqual(records[1]['agent_id'],agent);self.assertEqual(records[1]['device_id'],device);self.assertEqual(records[1]['reason_code'],'notification_message_unverified')
                self.assertEqual(len(records[1]['stages']),24);self.assertEqual(records[1]['stages'][0]['at_ms'],106)
                self.assertEqual(records[1]['stages'][-1]['stage'],'notification_chat_waiting')
                self.assertNotIn('SYNTHETIC_PRIVATE_',json.dumps(records))
            finally:
                connection.execute('ROLLBACK')
                connection.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))

    def test_deploy_stage_whitelists_metadata_and_exact_docker_load_only(self):
        import json
        source=(HERE/'inspect-remote.sh').read_text(encoding='utf8')
        probe=source.split("deployment_stage_probe='",1)[1].split("'\nif ! timeout 12s",1)[0]
        namespace={'__name__':'synthetic_probe'}
        exec(compile(probe,'synthetic-deployment-stage','exec'),namespace)
        identify=namespace['is_docker_load']
        self.assertTrue(identify('/usr/bin/docker',[b'docker',b'load']))
        self.assertTrue(identify('/usr/bin/docker',[b'docker',b'--host',b'unix:///test.sock',b'image',b'load']))
        self.assertFalse(identify('/usr/bin/python3',[b'python3',b'-c',b'docker load']))
        self.assertFalse(identify('/usr/bin/docker-proxy',[b'docker-proxy',b'load']))
        self.assertFalse(identify('/usr/bin/docker',[b'docker',b'exec',b'example',b'echo',b'load']))
        self.assertFalse(identify('/usr/bin/docker',[b'docker',b'logs',b'load']))
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            (root/'current-commit').write_text('a'*40)
            (root/'input.json').write_text(json.dumps({'commit':'b'*40,'run_id':'123-2','operation':'deploy','secret':'SYNTHETIC_PRIVATE_FIELD','public_host':'198.51.100.99'}))
            output=io.StringIO()
            with contextlib.redirect_stdout(output):namespace['metadata'](folder)
            text=output.getvalue()
            self.assertIn('deployed_current_commit='+'a'*40,text)
            self.assertIn('deployment_input_commit='+'b'*40,text)
            self.assertIn('deployment_input_run_id=123-2',text)
            self.assertNotIn('SYNTHETIC_PRIVATE_FIELD',text)
            self.assertNotIn('198.51.100.99',text)
            (root/'current-commit').write_text('BAD_PRIVATE_COMMIT')
            (root/'input.json').write_text(json.dumps({'commit':'BAD_PRIVATE_COMMIT','run_id':'PRIVATE_RUN','operation':'PRIVATE_OPERATION'}))
            output=io.StringIO()
            with contextlib.redirect_stdout(output):namespace['metadata'](folder)
            self.assertNotIn('BAD_PRIVATE_COMMIT',output.getvalue())
            self.assertNotIn('PRIVATE_RUN',output.getvalue())
            self.assertNotIn('PRIVATE_OPERATION',output.getvalue())

    def test_load_progress_uses_same_pid_and_only_numeric_proc_counters(self):
        from unittest import mock
        source=(HERE/'inspect-remote.sh').read_text(encoding='utf8')
        probe=source.split("deployment_stage_probe='",1)[1].split("'\nif ! timeout 12s",1)[0]
        namespace={'__name__':'synthetic_probe'};exec(compile(probe,'synthetic-progress','exec'),namespace)
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);process=root/'123';process.mkdir();(root/'uptime').write_text('30.0 9.0')
            fields=['S']+['0']*21;fields[11]='20';fields[12]='10';fields[19]='1000'
            (process/'stat').write_text('123 (PRIVATE_COMMAND_NAME) '+' '.join(fields))
            (process/'io').write_text('rchar: 100\nwchar: 200\nread_bytes: 999\n')
            sample=namespace['load_sample'](folder,123,100)
            self.assertEqual(sample,{'pid':123,'start_ticks':1000,'cpu_ms':300,'elapsed_ms':20000,'rchar':100,'wchar':200})
        end=dict(sample,rchar=150,wchar=250,cpu_ms=301,elapsed_ms=25000)
        output=io.StringIO()
        with mock.patch.dict(namespace,{'load_sample':mock.Mock(side_effect=[sample,end])}),mock.patch.object(namespace['time'],'sleep') as sleep,contextlib.redirect_stdout(output):namespace['load_progress']('/synthetic',123)
        self.assertIn('"byte_progress_observed": true',output.getvalue());self.assertNotIn('PRIVATE_COMMAND_NAME',output.getvalue());sleep.assert_called_once_with(5)
        output=io.StringIO()
        with mock.patch.dict(namespace,{'load_sample':mock.Mock(side_effect=[sample,FileNotFoundError()])}),mock.patch.object(namespace['time'],'sleep'),contextlib.redirect_stdout(output):namespace['load_progress']('/synthetic',123)
        self.assertIn('same_process_available=False',output.getvalue())

    def test_docker_storage_reports_only_available_total_bytes(self):
        from unittest import mock
        from types import SimpleNamespace
        import sys
        source=(HERE/'inspect-remote.sh').read_text(encoding='utf8')
        probe=source.split("<<'STORAGE_PROBE'\n",1)[1].split('\nSTORAGE_PROBE',1)[0]
        output=io.StringIO()
        with mock.patch.object(os,'statvfs',return_value=SimpleNamespace(f_bavail=10,f_frsize=4096,f_blocks=100),create=True),mock.patch.object(sys,'argv',['probe','PRIVATE_STORAGE_PATH']),contextlib.redirect_stdout(output):exec(compile(probe,'synthetic-storage','exec'),{})
        self.assertIn('docker_storage_available_bytes=40960 docker_storage_total_bytes=409600',output.getvalue());self.assertNotIn('PRIVATE_STORAGE_PATH',output.getvalue())

    def test_firewall_parser_reports_only_target_semantics_without_addresses_or_comments(self):
        source=(HERE/'inspect-remote.sh').read_text(encoding='utf8')
        parser=source.split("firewall_parser='",1)[1].split("'\nfor binary in iptables",1)[0]
        fixture='''-P INPUT DROP
-A INPUT -s 203.0.113.99/32 -p tcp --dport 443 -m comment --comment "PRIVATE_COMMENT -j DROP" -j ACCEPT
-A INPUT -p tcp --dport 22 -j ACCEPT
-A INPUT -p udp --dport 443 -j DROP
-A INPUT -p tcp -m multiport --dports 80,443 -j DROP
'''
        import sys
        from unittest import mock
        output=io.StringIO()
        with mock.patch.object(sys,'argv',['probe','iptables','INPUT']),mock.patch.object(sys,'stdin',io.StringIO(fixture)),contextlib.redirect_stdout(output):
            exec(compile(parser,'synthetic-firewall-parser','exec'),{})
        summary=output.getvalue()
        self.assertIn('policy=DROP',summary)
        self.assertIn('tcp_dest_ports=443 action=ACCEPT source_scoped=True',summary)
        self.assertIn('tcp_dest_ports=80,443 action=DROP',summary)
        self.assertNotIn('203.0.113.99',summary)
        self.assertNotIn('PRIVATE_COMMENT',summary)
        self.assertNotIn('tcp_dest_ports=22',summary)

    def test_imds_probe_has_only_role_list_endpoint_and_never_prints_token_or_body(self):
        source=(HERE/'inspect-remote.sh').read_text(encoding='utf8')
        probe=source.split("timeout 7s python3 -c '",1)[1].split("' 2>/dev/null; then",1)[0]
        compile(probe,'synthetic-imds-probe','exec')
        self.assertIn('/latest/meta-data/ram/security-credentials/",headers=headers',probe)
        for line in probe.splitlines():
            if 'print(' in line:
                self.assertNotIn('token',line)
                self.assertNotIn('body',line)
        self.assertNotIn('security-credentials/ROLE',probe)

    def test_certificate_diagnostics_use_only_four_public_pems_and_real_verify(self):
        source=(HERE/'inspect-remote.sh').read_text(encoding='utf8')
        block=source.split("section 'Monica public certificate facts only'",1)[1].split("section 'Monica bounded read-only diagnostics'",1)[0]
        self.assertIn('for certificate in upstream-ca server edge-ca edge-server;',block)
        self.assertIn('basicConstraints,subjectKeyIdentifier,authorityKeyIdentifier',block)
        self.assertIn('-verify_ip 127.0.0.1',block)
        self.assertIn('-purpose sslserver',block)
        for line in block.splitlines():
            if not line.lstrip().startswith('#'):
                self.assertNotIn('-key.pem',line)
                self.assertNotIn('config.json',line)
                self.assertNotIn('edge-host',line)

    def test_monica_probes_are_bounded_without_private_config_or_error_text(self):
        source=(HERE/'inspect-remote.sh').read_text(encoding='utf8')
        probe=source.split("    tls_probe='",1)[1].split("'\n    if ! timeout",1)[0]
        compile(probe,'synthetic-probe','exec')
        self.assertIn('timeout=3',probe)
        self.assertIn('type(error).__name__',probe)
        self.assertNotIn('str(error)',probe)
        self.assertNotIn('config.json',probe)
        self.assertIn('timeout 6s docker exec monica-relay python',source)
        self.assertIn('timeout 6s python3 -c',source)

    def test_shell_syntax(self):
        for script in ("inspect.sh", "inspect-remote.sh"):
            result = subprocess.run([BASH, "-n", script], cwd=HERE, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr.decode())

    def test_allowlist_handles_blocks_quotes_and_multiline_without_secret_output(self):
        source = (HERE / "inspect-remote.sh").read_text(encoding="utf8")
        lexer = source.split("    awk '\n", 1)[1].split("\n    '\n", 1)[0]
        fixture = r'''
# configuration file /etc/nginx/nginx.conf:
env OTHER_APP_SECRET=DO_NOT_LOG_1;
http { include /etc/nginx/conf.d/*.conf;
server { listen 443 ssl; server_name example.test *.example.test;
ssl_certificate "/etc/tls/cert;bundle.pem"; set $secret DO_NOT_LOG_2;
ssl_certificate_key /etc/tls/private.pem;
include ${prefix}/per-site/*.conf;
proxy_set_header Authorization "Bearer DO_NOT_LOG_3";
ssl_certificate data:DO_NOT_LOG_4;
server_name
    second.example.test;
}}
# include DO_NOT_LOG_5;
'''
        result = subprocess.run([BASH, "-c", 'awk "$1"', "inspect-test", lexer],
                                input=fixture, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        for expected in ("config_file: /etc/nginx/nginx.conf", "directive: listen 443 ssl",
                         "directive: server_name example.test *.example.test",
                         "directive: include /etc/nginx/conf.d/*.conf",
                         "directive: ssl_certificate /etc/tls/cert;bundle.pem",
                         "directive: ssl_certificate_key /etc/tls/private.pem",
                         "directive: include ${prefix}/per-site/*.conf",
                         "directive: server_name second.example.test",
                         "[inline certificate value redacted]"):
            self.assertIn(expected, result.stdout)
        self.assertNotIn("DO_NOT_LOG", result.stdout)
        self.assertNotIn("proxy_set_header", result.stdout)
        self.assertNotIn("OTHER_APP_SECRET", result.stdout)
        self.assertIn("[context=root/http#1/server#1]", result.stdout)

    def test_docker_metadata_is_explicit_and_not_full_inspect(self):
        source = (HERE / "inspect-remote.sh").read_text(encoding="utf8")
        # Safety check the finite Docker query templates. Container environments,
        # labels and process arguments must never be selected for logging.
        for line in source.splitlines():
            if "docker inspect " in line and not line.lstrip().startswith("#"):
                self.assertIn("--format ", line)
                for forbidden in (".Config.Env", ".Config.Labels", ".Config.Cmd", ".Config.Entrypoint"):
                    self.assertNotIn(forbidden, line)
        self.assertIn("docker ps --format 'name={{.Names}} image={{.Image}} ports={{.Ports}}'", source)
        self.assertIn("docker network ls --format 'name={{.Name}} driver={{.Driver}}'", source)
        self.assertIn("docker compose version --short", source)

    def test_invalid_targets_are_rejected_without_echoing_input(self):
        for host, user, port in (("-oProxyCommand=BAD_INPUT", "root", "22"),
                                 ("example.test;BAD_INPUT", "root", "22"),
                                 ("root@example.test:22", "root", "22"),
                                 ("root@@example.test", "root", "22"),
                                 ("example.test", "root;BAD_INPUT", "22"),
                                 ("example.test", "root", "65536"),
                                 ("example.test", "root", "0"),
                                 ("example.test", "root", "22;BAD_INPUT")):
            env = dict(os.environ, SERVER_HOST=host, SERVER_USER=user, SERVER_PORT=port,
                       SERVER_SSH_KEY="SYNTHETIC_NOT_A_PRIVATE_KEY")
            result = subprocess.run([BASH, "inspect.sh"], cwd=HERE, env=env,
                                    text=True, capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Inspection error:", result.stderr)
            self.assertNotIn("BAD_INPUT", result.stdout + result.stderr)
            self.assertNotIn("SYNTHETIC_NOT_A_PRIVATE_KEY", result.stdout + result.stderr)

    def test_bad_key_cleans_temporary_files_and_preserves_secrecy(self):
        with tempfile.TemporaryDirectory(prefix="inspect-check-") as folder:
            # Git Bash accepts a Windows forward-slash temp path.
            env = dict(os.environ, SERVER_HOST="root@example.test", SERVER_PORT="22",
                       SERVER_SSH_KEY="SYNTHETIC_NOT_A_PRIVATE_KEY", RUNNER_TEMP=folder.replace("\\", "/"))
            result = subprocess.run([BASH, "inspect.sh"], cwd=HERE, env=env,
                                    text=True, capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("SSH key is invalid or passphrase-protected", result.stderr)
            self.assertNotIn("SYNTHETIC_NOT_A_PRIVATE_KEY", result.stdout + result.stderr)
            self.assertEqual(list(Path(folder).iterdir()), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
