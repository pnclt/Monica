import importlib.util
import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("monica", str(Path(__file__).resolve().parents[1] / "monica.py"))
monica = importlib.util.module_from_spec(spec)
spec.loader.exec_module(monica)


class ControlCliTests(unittest.TestCase):
    def test_bundle_json_preserves_unicode_and_nested_values(self):
        payload = {"api_version": 1, "ok": True, "apps": [{"label": "微信", "package": "com.tencent.mm"}],
                   "status": {"state": "stopped", "selected_packages": []}}
        output = "Result: Bundle[{result=" + json.dumps(payload, ensure_ascii=False) + "}]\n"
        self.assertEqual(monica.parse_result(output), payload)

    def test_app_failure_does_not_appear_successful(self):
        with self.assertRaises(monica.ControlError):
            monica.parse_result('Result: Bundle[{result={"api_version":1,"ok":false,"error":"bad package"}}]')

    def test_adb_exception_with_zero_exit_is_not_json_success(self):
        with self.assertRaises(monica.ControlError):
            monica.parse_result("java.lang.SecurityException: Permission Denial")

    def test_invalid_packages_rejected_before_any_adb_mutation(self):
        args = monica.parser().parse_args(["setup", "--packages", "com.tencent.mm;reboot"])
        with patch.object(monica.subprocess, "run") as run:
            with self.assertRaises(monica.ControlError):
                monica.execute(args)
            run.assert_not_called()

    def test_remote_unicode_argument_is_shell_quoted(self):
        with patch.object(monica.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "ok", "")) as run:
            monica.Client("adb", user=0).shell("content", "call", "--arg", "微信 $(reboot)")
            self.assertEqual(run.call_args[0][0][-1], "content call --arg '微信 $(reboot)'")

    def test_stop_timeout_returns_failure_with_actual_status(self):
        client = monica.Client("adb", user=0, wait_seconds=0)
        state = {"api_version": 1, "ok": True, "status": {"listener_connected": True, "component_enabled": True}}
        with patch.object(client, "call", return_value=state):
            with self.assertRaises(monica.ControlError) as raised:
                client.service(False)
            self.assertEqual(raised.exception.result, state)

    def test_packages_are_deduplicated_and_sorted(self):
        self.assertEqual(monica.validate_packages(["com.tencent.mm", "com.android.shell", "com.tencent.mm"]),
                         "com.android.shell,com.tencent.mm")

    def test_permission_waits_for_asynchronous_system_update(self):
        client = monica.Client("adb", user=0)
        old = {"api_version": 1, "ok": True, "status": {"permission_granted": True}}
        new = {"api_version": 1, "ok": True, "status": {"permission_granted": False}}
        with patch.object(client, "shell"), patch.object(client, "call", side_effect=[old, new]), patch.object(monica.time, "sleep"):
            self.assertFalse(client.permission(False)["status"]["permission_granted"])


if __name__ == "__main__":
    unittest.main()
