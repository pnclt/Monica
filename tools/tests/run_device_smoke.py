"""Opt-in real ADB checks. Run after installing the App and its instrumentation APK."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import monica


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--device", required=True)
    args = parser.parse_args()
    client = monica.Client(monica.find_adb(None), args.device)
    initial = client.call("status")["status"]
    checks = []

    def check(name, passed):
        checks.append({"check": name, "passed": bool(passed)})
        if not passed:
            raise AssertionError(name)

    try:
        client.call("packages_set", "com.android.shell")
        stopped = client.service(False)["status"]
        check("cli_stops_actual_listener", not stopped["listener_connected"] and not stopped["component_enabled"])
        running = client.shell("dumpsys", "activity", "services", "com.monica.notificationlogger")
        check("system_has_no_active_listener_after_stop", "ServiceRecord{" not in running)
        check("adb_can_revoke_notification_access", not client.permission(False)["status"]["permission_granted"])
        try:
            client.service(True)
            raise AssertionError("Starting without access should fail")
        except monica.ControlError as error:
            check("start_reports_missing_permission", error.result["status"]["state"] == "permission_required")
        client.service(False)
        granted = client.permission(True)["status"]
        check("adb_can_grant_while_service_stopped", granted["permission_granted"])
        check("grant_does_not_start_disabled_listener", not granted["service_enabled"] and not granted["component_enabled"])
        client.call("recording_pause")
        check("pause_is_independent_of_service", not client.call("status")["status"]["recording_enabled"])
        setup_args = monica.parser().parse_args(["--device", args.device, "setup", "--packages", "com.android.shell", "--content", "off"])
        configured = monica.execute(setup_args)["status"]
        check("setup_grants_selects_resumes_and_starts", configured["listener_connected"] and configured["recording_enabled"]
              and configured["selected_packages"] == ["com.android.shell"] and not configured["content_enabled"])
        check("cli_can_toggle_content_on", client.call("content_on")["status"]["content_enabled"])
        check("cli_can_toggle_content_off", not client.call("content_off")["status"]["content_enabled"])
        try:
            result = client.shell("run-as", "com.monica.notificationlogger.tests", "/system/bin/content", "call",
                                  "--uri", "content://" + monica.AUTHORITY, "--method", "status")
        except monica.ControlError as error:
            result = str(error)
        check("ordinary_app_uid_cannot_access_control", "Permission Denial" in result or "SecurityException" in result)
    finally:
        # Never leave synthetic sources or altered content settings behind.
        client.permission(initial["permission_granted"])
        client.call("packages_set", ",".join(initial["selected_packages"]))
        client.call("content_on" if initial["content_enabled"] else "content_off")
        client.call("recording_resume" if initial["recording_enabled"] else "recording_pause")
        client.call("service_start" if initial["service_enabled"] else "service_stop")
        restored = client.call("status")["status"]
        keys = ("selected_packages", "content_enabled", "recording_enabled", "service_enabled", "permission_granted")
        check("original_configuration_restored", all(restored[key] == initial[key] for key in keys))
    print(json.dumps({"ok": True, "checks": checks}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    main()
