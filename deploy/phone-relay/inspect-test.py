"""Local synthetic checks only: no SSH connection or real server/secret access."""
import os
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
