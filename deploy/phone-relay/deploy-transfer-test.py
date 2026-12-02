"""Bounded transfer regression tests; only local synthetic SSH processes are used.

Run with Python 3.12+. No Docker daemon, ECS connection or deployment credential
is read. Temporary local files belong exclusively to each test.
"""
from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import tarfile
import time
import unittest
from unittest import mock
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
TEST_TEMP = HERE.parents[1] / "artifacts" / "deploy-transfer-tests"
TEST_TEMP.mkdir(parents=True, exist_ok=True)
spec = importlib.util.spec_from_file_location("deploy_transfer_under_test", HERE / "deploy-transfer.py")
transfer = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = transfer
spec.loader.exec_module(transfer)

MIB = 1024 * 1024
STAGE = "/tmp/monica-transfer.Ab12Cd34"
SENTINEL = "SYNTHETIC_PRIVATE_STDERR_AND_CREDENTIAL_DO_NOT_DISCLOSE"


@contextlib.contextmanager
def database_connection(path, timeout=20):
    connection = sqlite3.connect(path, timeout=timeout)
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def fake_ssh_main():
    """Strict local implementation of the documented transfer protocol only."""
    root = Path(sys.argv[sys.argv.index("--fake-ssh") + 1]).resolve()
    command = sys.argv[-1]
    match = re.search(r"# monica-transfer: (create|probe|chunk|assemble|cleanup|apply|extract|idle)\b", command)
    if not match:
        print(SENTINEL, file=sys.stderr)
        return 31
    operation = match.group(1)
    control = json.loads((root / "control.json").read_text())
    database = root / "trace.sqlite"
    with database_connection(database) as db:
        db.execute("UPDATE metrics SET active=active+1")
        db.execute("UPDATE metrics SET peak=max(peak,active)")
        db.execute("INSERT INTO calls(operation,detail) VALUES(?,?)", (operation, "started"))
    target = root / "active-stage"
    try:
        time.sleep(control.get("delay_seconds", 0.04))
        raw = sys.stdin.buffer.read(8 * MIB + 1) if operation in {"probe", "chunk"} else b""
        tokens = shlex.split(command)
        arguments = tokens[tokens.index("-c") + 2:] if "-c" in tokens else []
        if operation == "create":
            target.mkdir(exist_ok=True)
            print(control.get("stage_reply", STAGE))
        elif operation == "probe":
            if len(raw) != MIB:
                return 32
            print("probe_ok")
        elif operation == "idle":
            print(json.dumps({"loads": control.get("loads", [])}))
        elif operation == "chunk":
            stage, kind, index, size, digest = arguments[-5:]
            if stage != STAGE or kind not in {"images", "payload"} or not 0 <= int(index) < 64:
                return 33
            if len(raw) != int(size) or hashlib.sha256(raw).hexdigest() != digest or len(raw) > 8 * MIB:
                return 34
            if control.get("failure") == "chunk_corrupt":
                print(SENTINEL, file=sys.stderr)
                return 35
            folder = target / kind
            folder.mkdir(parents=True, exist_ok=True)
            (folder / ("%04d.part" % int(index))).write_bytes(raw)
            with database_connection(database) as db:
                db.execute("INSERT INTO parts(kind,part,size_bytes,sha256) VALUES(?,?,?,?)", (kind, int(index), len(raw), digest))
            print("part_ok")
        elif operation == "assemble":
            stage, kind, parts, size, digest = arguments[-5:]
            if stage != STAGE or kind not in {"images", "payload"}:
                return 36
            result = b"".join((target / kind / ("%04d.part" % index)).read_bytes() for index in range(int(parts)))
            actual = hashlib.sha256(result).hexdigest()
            if len(result) != int(size) or actual != digest:
                return 37
            (target / (kind + ".tar.gz")).write_bytes(result)
            if control.get("failure") == "wrong_assemble_receipt":
                actual = "0" * 64
            print(json.dumps({"size_bytes": len(result), "sha256": actual, "parts": int(parts)}))
        elif operation == "cleanup":
            if not arguments or arguments[-1] != STAGE:
                return 38
            # The fake only deletes its own explicit test-local staging path.
            if target.resolve().parent != root:
                return 39
            if target.exists():
                shutil.rmtree(target)
        elif operation == "apply":
            # No shell, Docker or actual deployment entry point is executed.
            (root / "apply-requested").write_text("synthetic-only")
        elif operation == "extract":
            (root / "extract-requested").write_text("synthetic-only")
        return 0
    except Exception:
        print(SENTINEL, file=sys.stderr)
        return 40
    finally:
        with database_connection(database) as db:
            db.execute("UPDATE metrics SET active=active-1")


class FakeSshFixture(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(dir=TEST_TEMP)
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.control = {"delay_seconds": 0.08}
        self.write_control()
        (self.root / "old-service.keep").write_text("previous service untouched")
        with database_connection(self.root / "trace.sqlite") as db:
            db.executescript("CREATE TABLE metrics(active INTEGER,peak INTEGER);INSERT INTO metrics VALUES(0,0);"
                             "CREATE TABLE calls(operation TEXT,detail TEXT);"
                             "CREATE TABLE parts(kind TEXT,part INTEGER,size_bytes INTEGER,sha256 TEXT);")
        self.prefix = [sys.executable, str(Path(__file__).resolve()), "--fake-ssh", str(self.root)]
        self.client = transfer.Transport(self.prefix, deadline=time.time() + 180)

    def write_control(self):
        (self.root / "control.json").write_text(json.dumps(self.control))

    def rows(self, query):
        with database_connection(self.root / "trace.sqlite") as db:
            return db.execute(query).fetchall()

    def payloads(self):
        # Incompressibility is irrelevant: these are ordinary complete input
        # archives from the transport's point of view, never recompressed parts.
        paths = {}
        for kind, size, byte in (("images", 4 * 8 * MIB + 17, b"I"), ("payload", 8 * MIB + 31, b"P")):
            path = self.root / (kind + ".source.tar.gz")
            with path.open("wb") as stream:
                block = byte * MIB
                while size > 0:
                    stream.write(block[:min(MIB, size)])
                    size -= min(MIB, size)
            paths[kind] = path
        return paths


class TransferValidationTests(unittest.TestCase):
    def test_exact_size_and_piece_limits_and_combined_bounds(self):
        def archive(size):
            return SimpleNamespace(is_symlink=lambda:False, is_file=lambda:True,
                                   stat=lambda:SimpleNamespace(st_size=size))
        maximum = archive(512 * MIB)
        self.assertEqual(transfer.CHUNK_BYTES, 8 * MIB)
        self.assertEqual(transfer.MAX_WORKERS, 4)
        with mock.patch.object(transfer, "Path", side_effect=lambda p:p), mock.patch.object(transfer, "file_sha", return_value="a" * 64):
            self.assertEqual(transfer.plan_files({"payload": maximum})["payload"]["parts"], 64)
            for paths in ({"payload": archive(512 * MIB + 1)},
                          {"images": maximum, "payload": archive(1)},
                          {"images": archive(63 * 8 * MIB + 1), "payload": archive(1)}):
                with self.subTest(sizes=[p.stat().st_size for p in paths.values()]), self.assertRaises(transfer.TransferError):
                    transfer.plan_files(paths)

    def test_stage_is_a_single_fixed_prefix_path(self):
        self.assertEqual(transfer.validate_stage(STAGE), STAGE)
        for value in ("/", "/tmp", "/tmp/monica-transfer.Ab12Cd34/", "/tmp/monica-transfer.Ab12Cd34/../old",
                      "/tmp/monica-transfer.Ab12Cd34; touch /old", "/tmp/monica-transfer.Ab12Cd34\n",
                      "/tmp/monica-transfer.Ab12Cd3", "/tmp/monica-transfer.Ab12Cd345", "relative/path", "",
                      "/tmp/monica-transfer.________", "/tmp/monica-deploy.Ab12Cd34", None, 123):
            with self.subTest(path=value), self.assertRaises((transfer.TransferError, ValueError, TypeError)):
                transfer.validate_stage(value)

    def test_cleanup_rejects_unrelated_paths_before_running_ssh(self):
        client = transfer.Transport(["ssh", "--", "synthetic.invalid"], deadline=time.time() + 120)
        with mock.patch.object(client, "remote") as remote:
            for value in ("/opt/monica-relay", "/tmp", STAGE + "/../previous", STAGE + ";exit 0"):
                with self.subTest(path=value), self.assertRaises((transfer.TransferError, ValueError, TypeError)):
                    client.cleanup(value)
            remote.assert_not_called()

    def test_invalid_input_kinds_rejected_before_any_transfer(self):
        with tempfile.TemporaryDirectory(dir=TEST_TEMP) as directory:
            path = Path(directory) / "synthetic-payload.tar.gz"
            path.write_bytes(b"synthetic payload")
            for paths in ({}, {"arbitrary": path}, {"payload": path, "unexpected": path}):
                with self.subTest(paths=list(paths)), self.assertRaises((transfer.TransferError, ValueError, TypeError)):
                    transfer.plan_files(paths)

    def test_missing_directory_and_empty_input_rejected(self):
        with tempfile.TemporaryDirectory(dir=TEST_TEMP) as directory:
            root = Path(directory)
            empty = root / "empty"
            empty.touch()
            for path in (root / "missing", root, empty):
                with self.subTest(path=path.name), self.assertRaises((transfer.TransferError, ValueError, OSError)):
                    transfer.plan_files({"payload": path})


class SshBoundaryTests(unittest.TestCase):
    def test_original_host_key_and_identity_arguments_preserved(self):
        prefix = ["ssh", "-F", "/dev/null", "-i", "synthetic-key-path", "-o", "BatchMode=yes",
                  "-o", "StrictHostKeyChecking=yes", "-o", "UserKnownHostsFile=synthetic-hosts", "--", "synthetic.invalid"]
        original = list(prefix)
        client = transfer.Transport(prefix, deadline=time.time() + 120)
        with mock.patch.object(transfer.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, b"verified", b"")) as run:
            self.assertEqual(client.remote("synthetic static command", data=b"synthetic bytes", timeout=20), b"verified")
        args, kwargs = run.call_args
        self.assertEqual(args[0], original + ["synthetic static command"])
        self.assertEqual(prefix, original)
        self.assertEqual(kwargs["input"], b"synthetic bytes")
        self.assertEqual(kwargs["stdout"], subprocess.PIPE)
        self.assertEqual(kwargs["stderr"], subprocess.PIPE)
        self.assertFalse(kwargs.get("shell", False))
        self.assertGreater(kwargs["timeout"], 0)
        self.assertLessEqual(kwargs["timeout"], 20)

    def test_remote_failure_cannot_echo_ssh_stderr_or_credentials(self):
        prefix = ["ssh", "-i", SENTINEL, "--", "synthetic.invalid"]
        client = transfer.Transport(prefix, deadline=time.time() + 120)
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr), \
             mock.patch.object(transfer.subprocess, "run", return_value=subprocess.CompletedProcess(prefix, 255, SENTINEL.encode(), SENTINEL.encode())):
            with self.assertRaises(transfer.TransferError) as failure:
                client.remote("synthetic static command", data=b"synthetic")
        self.assertNotIn(SENTINEL, str(failure.exception) + stdout.getvalue() + stderr.getvalue())

    def test_timeout_cannot_echo_command_output_or_credentials(self):
        prefix = ["ssh", "-i", SENTINEL, "--", "synthetic.invalid"]
        client = transfer.Transport(prefix, deadline=time.time() + 120)
        error = subprocess.TimeoutExpired(prefix, 1, output=SENTINEL.encode(), stderr=SENTINEL.encode())
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr), \
             mock.patch.object(transfer.subprocess, "run", side_effect=error):
            with self.assertRaises(transfer.TransferError) as failure:
                client.remote("synthetic static command", timeout=1)
        self.assertNotIn(SENTINEL, str(failure.exception) + stdout.getvalue() + stderr.getvalue())

    def test_elapsed_deadline_prevents_starting_ssh(self):
        with mock.patch.object(transfer.subprocess, "run") as run:
            with self.assertRaises(transfer.TransferError):
                transfer.Transport(["ssh", "synthetic.invalid"], deadline=time.time() - 1).remote("synthetic")
            run.assert_not_called()

    def test_invalid_prefixes_and_nonfinite_deadlines_rejected(self):
        for prefix in ([], "ssh synthetic.invalid", ["ssh", ""], ["ssh", None], ["ssh", "nul\0argument"]):
            with self.subTest(prefix=prefix), self.assertRaises(transfer.TransferError):
                transfer.Transport(prefix, deadline=time.time() + 120)
        for deadline in (float("nan"), float("inf"), "future", None):
            with self.subTest(deadline=deadline), self.assertRaises(transfer.TransferError):
                transfer.Transport(["ssh", "synthetic.invalid"], deadline=deadline)

    def test_overall_deadline_is_capped_to_thirty_five_minutes(self):
        self.assertEqual(transfer.CHUNK_TIMEOUT, 600)
        with mock.patch.object(transfer.time, "time", return_value=1000):
            client = transfer.Transport(["ssh", "synthetic.invalid"], deadline=100000)
        self.assertEqual(client.deadline, 3100)
        completed = subprocess.CompletedProcess([], 0, b"ok", b"")
        with mock.patch.object(transfer.subprocess, "run", return_value=completed) as run:
            with mock.patch.object(transfer.time, "time", return_value=1001):
                client.remote("synthetic chunk", timeout=600)
            self.assertEqual(run.call_args.kwargs["timeout"], 600)
            with mock.patch.object(transfer.time, "time", return_value=3093):
                client.remote("synthetic chunk", timeout=600)
            self.assertEqual(run.call_args.kwargs["timeout"], 7)
            run.reset_mock()
            with mock.patch.object(transfer.time, "time", return_value=3100), self.assertRaises(transfer.TransferError):
                client.remote("synthetic chunk", timeout=600)
            run.assert_not_called()


class ParallelTransferTests(FakeSshFixture):
    def test_real_local_process_transfer_matches_both_complete_archives(self):
        paths = self.payloads()
        plans = transfer.plan_files(paths)
        self.assertEqual(plans["images"]["parts"], 5)
        self.assertEqual(plans["payload"]["parts"], 2)
        self.assertEqual(self.client.create_stage(), STAGE)
        probe = self.client.probe()
        self.assertEqual(probe["bytes"], 4 * MIB)
        self.assertGreater(probe["elapsed_ms"], 0)
        self.assertGreater(probe["bytes_per_second"], 0)
        expected_rate = probe["bytes"] / (probe["elapsed_ms"] / 1000)
        self.assertAlmostEqual(probe["bytes_per_second"], expected_rate, delta=expected_rate * 0.01)
        with contextlib.redirect_stdout(io.StringIO()):
            receipts = self.client.upload(paths, STAGE)
        for kind, original in paths.items():
            expected = hashlib.sha256(original.read_bytes()).hexdigest()
            self.assertEqual(receipts[kind], {"sha256": expected, "size_bytes": original.stat().st_size,
                                              "parts": plans[kind]["parts"]})
            self.assertEqual(transfer.file_sha(self.root / "active-stage" / (kind + ".tar.gz")), expected)
        parts = self.rows("SELECT kind,part,size_bytes FROM parts")
        self.assertEqual(len(parts), 7)
        self.assertTrue(all(0 < row[2] <= 8 * MIB for row in parts))
        peak = self.rows("SELECT peak FROM metrics")[0][0]
        self.assertGreaterEqual(peak, 2)
        self.assertLessEqual(peak, 4)
        self.assertFalse((self.root / "apply-requested").exists())
        self.client.cleanup(STAGE)
        self.assertFalse((self.root / "active-stage").exists())
        self.assertEqual((self.root / "old-service.keep").read_text(), "previous service untouched")

    def test_bad_archive_receipt_rejects_before_apply(self):
        self.control["failure"] = "wrong_assemble_receipt"
        self.write_control()
        payload = self.root / "payload"
        payload.write_bytes(b"synthetic payload")
        self.client.create_stage()
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(transfer.TransferError):
            self.client.upload({"payload": payload}, STAGE)
        self.assertFalse((self.root / "apply-requested").exists())
        self.client.cleanup(STAGE)
        self.assertTrue((self.root / "old-service.keep").exists())

    def test_cli_measured_budget_refuses_before_creating_or_loading_stage(self):
        payload = self.root / "payload"
        payload.write_bytes(b"synthetic payload")
        prefix_file = self.root / "ssh-args.json"
        prefix_file.write_text(json.dumps(self.prefix))
        command = [sys.executable, str(HERE / "deploy-transfer.py"), "--ssh-argv", str(prefix_file),
                   "--payload", str(payload), "--deadline", str(time.time() + 301)]
        result = subprocess.run(command, capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 1)
        self.assertIn(b"measured_transfer_exceeds_job_budget", result.stderr)
        calls = self.rows("SELECT operation FROM calls")
        self.assertEqual(calls, [("probe",)] * 4)
        self.assertFalse((self.root / "apply-requested").exists())

    def test_aggregate_thirty_two_kib_per_second_rejects_large_archive_before_stage(self):
        paths = self.payloads()
        # Use the approximate measured deployment size. With the enlarged
        # budget a small synthetic archive would correctly fit even at 32 KiB/s.
        with paths["images"].open("ab") as stream:
            stream.truncate(90 * MIB)
        prefix_file = self.root / "ssh-args.json"
        prefix_file.write_text(json.dumps(self.prefix))
        args = ["deploy-transfer.py", "--ssh-argv", str(prefix_file), "--payload", str(paths["images"]),
                "--deadline", str(time.time() + 2280)]
        probe = {"bytes": 4 * MIB, "elapsed_ms": 128000, "bytes_per_second": 32 * 1024}
        with mock.patch.object(sys, "argv", args), mock.patch.object(transfer.Transport, "probe", return_value=probe), \
             mock.patch.object(transfer.Transport, "create_stage") as create, \
             mock.patch.object(transfer.Transport, "apply") as apply, contextlib.redirect_stdout(io.StringIO()), \
             self.assertRaises(transfer.TransferError) as failure:
            transfer.main()
        self.assertEqual(str(failure.exception), "measured_transfer_exceeds_job_budget")
        create.assert_not_called()
        apply.assert_not_called()

    def test_cli_applies_only_after_both_sha_receipts_and_cleans_own_stage(self):
        paths = self.payloads()
        prefix_file = self.root / "ssh-args.json"
        prefix_file.write_text(json.dumps(self.prefix))
        command = [sys.executable, str(HERE / "deploy-transfer.py"), "--ssh-argv", str(prefix_file),
                   "--payload", str(paths["payload"]), "--images", str(paths["images"]),
                   "--deadline", str(time.time() + 600)]
        result = subprocess.run(command, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf8", "replace"))
        calls = [row[0] for row in self.rows("SELECT operation FROM calls")]
        self.assertEqual(calls.count("assemble"), 2)
        self.assertLess(max(i for i, value in enumerate(calls) if value == "assemble"), calls.index("extract"))
        self.assertLess(calls.index("extract"), calls.index("apply"))
        self.assertEqual(calls[-1], "cleanup")
        self.assertFalse((self.root / "active-stage").exists())
        self.assertEqual((self.root / "old-service.keep").read_text(), "previous service untouched")
        self.assertNotIn(SENTINEL.encode(), result.stdout + result.stderr)

    def test_cli_chunk_failure_cleans_only_its_stage_and_never_applies(self):
        self.control["failure"] = "chunk_corrupt"
        self.write_control()
        payload = self.root / "payload"
        payload.write_bytes(b"synthetic payload")
        prefix_file = self.root / "ssh-args.json"
        prefix_file.write_text(json.dumps(self.prefix))
        command = [sys.executable, str(HERE / "deploy-transfer.py"), "--ssh-argv", str(prefix_file),
                   "--payload", str(payload), "--deadline", str(time.time() + 600)]
        result = subprocess.run(command, capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 1)
        calls = [row[0] for row in self.rows("SELECT operation FROM calls")]
        self.assertEqual(calls[-1], "cleanup")
        self.assertNotIn("apply", calls)
        self.assertNotIn("extract", calls)
        self.assertFalse((self.root / "active-stage").exists())
        self.assertTrue((self.root / "old-service.keep").exists())
        self.assertNotIn(SENTINEL.encode(), result.stdout + result.stderr)


    def test_corrupted_chunk_and_private_stderr_rejected_before_apply(self):
        self.control["failure"] = "chunk_corrupt"
        self.write_control()
        payload = self.root / "payload"
        payload.write_bytes(b"synthetic payload")
        self.client.create_stage()
        output, errors = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors), self.assertRaises(transfer.TransferError) as failure:
            self.client.upload({"payload": payload}, STAGE)
        self.assertNotIn(SENTINEL, str(failure.exception) + output.getvalue() + errors.getvalue())
        self.assertFalse((self.root / "apply-requested").exists())
        self.client.cleanup(STAGE)

    def test_untrusted_mktemp_reply_is_not_used_as_a_remote_path(self):
        self.control["stage_reply"] = "/tmp/monica-transfer.Ab12Cd34; touch /old-service"
        self.write_control()
        with self.assertRaises(transfer.TransferError):
            self.client.create_stage()
        self.assertEqual(self.rows("SELECT operation FROM calls"), [("create",)])

    def test_real_process_timeout_is_bounded(self):
        self.control["delay_seconds"] = 2
        self.write_control()
        before = time.monotonic()
        with self.assertRaises(transfer.TransferError) as failure:
            self.client.remote("# monica-transfer: idle\ntrue", timeout=0.2)
        self.assertLess(time.monotonic() - before, 2)
        self.assertNotIn(SENTINEL, str(failure.exception))

    def test_existing_docker_load_aborts_without_stopping_anything(self):
        self.control["loads"] = [{"pid": 123, "start_ticks": 456, "state": "S"}]
        self.write_control()
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(transfer.TransferError):
            self.client.guard_idle()
        self.assertEqual(self.rows("SELECT operation FROM calls"), [("idle",)])
        self.assertTrue((self.root / "old-service.keep").exists())


class RemoteProgramTests(unittest.TestCase):
    def run_piece_program(self, code, root, arguments, data=b""):
        namespace = {}
        exec(transfer.GUARD, namespace)
        namespace["guard"] = lambda value:root
        output = io.StringIO()
        with mock.patch.object(sys, "argv", ["remote-program", STAGE, *arguments]), \
             mock.patch.object(sys, "stdin", SimpleNamespace(buffer=io.BytesIO(data))), \
             mock.patch.object(os, "O_NOFOLLOW", getattr(os, "O_NOFOLLOW", 0), create=True), \
             contextlib.redirect_stdout(output):
            exec(code, namespace)
        return output.getvalue()

    def test_production_piece_and_assembly_programs_preserve_exact_bytes(self):
        with tempfile.TemporaryDirectory(dir=TEST_TEMP) as folder:
            root = Path(folder)
            parts = [b"synthetic first chunk" * 100, b"synthetic last chunk"]
            original = b"".join(parts)
            for index, raw in enumerate(parts):
                self.assertEqual(self.run_piece_program(transfer.CHUNK, root,
                    ["payload", str(index), str(len(raw)), hashlib.sha256(raw).hexdigest()], raw).strip(), "part_ok")
            digest = hashlib.sha256(original).hexdigest()
            receipt = json.loads(self.run_piece_program(transfer.ASSEMBLE, root,
                ["payload", "2", str(len(original)), digest]))
            self.assertEqual(receipt, {"sha256": digest, "parts": 2, "size_bytes": len(original)})
            self.assertEqual((root / "payload.tar.gz").read_bytes(), original)
            self.assertEqual(list(root.glob("*.part")), [])

    def test_production_whole_hash_failure_removes_partial_archive(self):
        with tempfile.TemporaryDirectory(dir=TEST_TEMP) as folder:
            root = Path(folder)
            original = b"synthetic input"
            digest = hashlib.sha256(original).hexdigest()
            self.run_piece_program(transfer.CHUNK, root, ["images", "0", str(len(original)), digest], original)
            (root / "images-0000.part").write_bytes(b"X" * len(original))
            with self.assertRaises(ValueError):
                self.run_piece_program(transfer.ASSEMBLE, root, ["images", "1", str(len(original)), digest])
            self.assertFalse((root / "images.tar.gz").exists())
            self.assertFalse((root / "images.tar.gz.tmp").exists())

    def test_production_piece_hash_and_exclusive_file_reject_corruption_and_replay(self):
        with tempfile.TemporaryDirectory(dir=TEST_TEMP) as folder:
            root = Path(folder)
            raw = b"synthetic input"
            digest = hashlib.sha256(raw).hexdigest()
            with self.assertRaises(ValueError):
                self.run_piece_program(transfer.CHUNK, root, ["payload", "0", str(len(raw)), "0" * 64], raw)
            self.assertFalse((root / "payload-0000.part").exists())
            self.run_piece_program(transfer.CHUNK, root, ["payload", "0", str(len(raw)), digest], raw)
            with self.assertRaises(FileExistsError):
                self.run_piece_program(transfer.CHUNK, root, ["payload", "0", str(len(raw)), digest], raw)

    def test_create_uses_valid_alphanumeric_names_and_retries_only_collisions(self):
        namespace = {}
        exec(transfer.GUARD, namespace)
        namespace["guard"] = transfer.validate_stage
        output = io.StringIO()
        with mock.patch.object(os, "geteuid", return_value=0, create=True), \
             mock.patch.object(os, "umask"), mock.patch.object(os, "mkdir", side_effect=[FileExistsError(), None]) as mkdir, \
             mock.patch.object(namespace["secrets"], "token_hex", side_effect=["abcd1234", "abcd5678"]), \
             mock.patch.object(tempfile, "mkdtemp", return_value="/tmp/monica-transfer.bad_name") as random_temp, \
             contextlib.redirect_stdout(output):
            exec(transfer.CREATE, namespace)
        self.assertEqual(output.getvalue().strip(), "/tmp/monica-transfer.abcd5678")
        self.assertEqual([call.args for call in mkdir.call_args_list],
                         [("/tmp/monica-transfer.abcd1234", 0o700), ("/tmp/monica-transfer.abcd5678", 0o700)])
        random_temp.assert_not_called()

    def test_idle_program_detects_real_nul_delimited_docker_load_arguments(self):
        with tempfile.TemporaryDirectory(dir=TEST_TEMP) as folder:
            proc = Path(folder)
            process = proc / "123"
            process.mkdir()
            (process / "cmdline").write_bytes(b"/usr/bin/docker\0load\0")
            fields = ["S"] + ["0"] * 18 + ["456"]
            (process / "stat").write_text("123 (docker) " + " ".join(fields))
            namespace = {}
            exec(transfer.GUARD, namespace)
            namespace["Path"] = lambda value:proc if value == "/proc" else Path(value)
            output = io.StringIO()
            with mock.patch.object(os, "readlink", return_value="/usr/bin/docker"), contextlib.redirect_stdout(output):
                exec(transfer.IDLE, namespace)
            self.assertEqual(json.loads(output.getvalue()), {"loads": [{"pid": 123, "start_ticks": 456, "state": "S"}]})

    def test_remote_guard_rejects_wrong_owner_mode_symlink_and_realpath(self):
        namespace = {}
        exec(transfer.GUARD, namespace)
        good = SimpleNamespace(st_mode=stat.S_IFDIR | 0o700, st_uid=0)
        with mock.patch.object(os, "lstat", return_value=good), \
             mock.patch.object(os.path, "realpath", return_value=STAGE), \
             mock.patch.object(os, "geteuid", return_value=0, create=True):
            self.assertEqual(namespace["guard"](STAGE).as_posix(), STAGE)
            for info in (SimpleNamespace(st_mode=stat.S_IFDIR | 0o755, st_uid=0),
                         SimpleNamespace(st_mode=stat.S_IFDIR | 0o700, st_uid=1000),
                         SimpleNamespace(st_mode=stat.S_IFLNK | 0o700, st_uid=0),
                         SimpleNamespace(st_mode=stat.S_IFREG | 0o700, st_uid=0)):
                with self.subTest(mode=info.st_mode, uid=info.st_uid), mock.patch.object(os, "lstat", return_value=info), self.assertRaises(ValueError):
                    namespace["guard"](STAGE)
            with mock.patch.object(os.path, "realpath", return_value="/tmp/other"), self.assertRaises(ValueError):
                namespace["guard"](STAGE)
            with mock.patch.object(os, "geteuid", return_value=1000, create=True), self.assertRaises(ValueError):
                namespace["guard"](STAGE)

    def extract(self, root, members):
        with tarfile.open(root / "payload.tar.gz", "w:gz") as archive:
            for member, content in members:
                archive.addfile(member, io.BytesIO(content) if member.isfile() else None)
        namespace = {}
        exec(transfer.GUARD, namespace)
        namespace["guard"] = lambda value:root
        with mock.patch.object(sys, "argv", ["remote-script", STAGE]):
            exec(transfer.EXTRACT, namespace)

    def test_normal_payload_extracts_without_running_its_script(self):
        with tempfile.TemporaryDirectory(dir=TEST_TEMP) as folder:
            root = Path(folder)
            raw = b"echo SYNTHETIC_SCRIPT_NEVER_EXECUTED\n"
            info = tarfile.TarInfo("deploy/phone-relay/deploy-remote.sh")
            info.size = len(raw)
            self.extract(root, [(info, raw)])
            self.assertEqual((root / "source/deploy/phone-relay/deploy-remote.sh").read_bytes(), raw)

    def test_payload_traversal_absolute_and_links_rejected(self):
        for name, kind in (("../outside", tarfile.REGTYPE), ("/absolute", tarfile.REGTYPE),
                           ("deploy/linked", tarfile.SYMTYPE), ("deploy/hardlink", tarfile.LNKTYPE)):
            with self.subTest(name=name), tempfile.TemporaryDirectory(dir=TEST_TEMP) as folder:
                root = Path(folder)
                info = tarfile.TarInfo(name)
                info.type = kind
                info.linkname = "../outside"
                if info.isfile():info.size = 1
                with self.assertRaises(ValueError):
                    self.extract(root, [(info, b"x")])
                self.assertFalse((root / "outside").exists())

    def test_apply_has_only_fixed_guarded_archive_and_entrypoint(self):
        client = transfer.Transport(["ssh", "--", "synthetic.invalid"], deadline=time.time() + 600)
        with mock.patch.object(client, "guard_idle") as idle, mock.patch.object(client, "remote", return_value=b"") as remote:
            client.apply(STAGE, True)
        idle.assert_called_once()
        self.assertEqual(len(remote.call_args_list), 3)
        extract, load, deploy = [call.args[0] for call in remote.call_args_list]
        self.assertIn("# monica-transfer: extract", extract)
        self.assertIn("timeout 120s docker load < " + STAGE + "/images.tar.gz", load)
        self.assertIn("timeout 180s bash " + STAGE + "/source/deploy/phone-relay/deploy-remote.sh " + STAGE + "/source", deploy)
        self.assertLess(load.index("guard(sys.argv[1])"), load.index("docker load"))
        self.assertLess(deploy.index("guard(sys.argv[1])"), deploy.index("timeout 180s bash"))
        for command in (load, deploy):
            for value in ("docker pull", "docker build", "ssh ", "kill ", "eval "):
                self.assertNotIn(value, command)



if __name__ == "__main__":
    if "--fake-ssh" in sys.argv:
        raise SystemExit(fake_ssh_main())
    unittest.main(verbosity=2)
