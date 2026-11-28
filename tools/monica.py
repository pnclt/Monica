#!/usr/bin/env python3
"""Control Monica over an already-authorized ADB connection. Python 3.7+, stdlib only."""
import argparse
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import time

AUTHORITY = "com.monica.notificationlogger.control"
COMPONENT = "com.monica.notificationlogger/.NotificationCaptureService"
PACKAGE_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)+\Z")


class ControlError(Exception):
    def __init__(self, message, result=None):
        super().__init__(message)
        self.result = result


def parse_result(output):
    match = re.search(r"result=(\{.*\})\}\]", output, re.DOTALL)
    if not match:
        raise ControlError("App did not return a control result. Install v0.2.0+ and check ADB authorization. " + output.strip())
    try:
        result = json.loads(match.group(1))
    except ValueError as error:
        raise ControlError("Invalid JSON response: " + str(error))
    if not isinstance(result, dict) or result.get("api_version") != 1 or not isinstance(result.get("ok"), bool):
        raise ControlError("Unsupported or malformed control response")
    if not result["ok"]:
        raise ControlError(result.get("error", "App command failed"), result)
    return result


def validate_packages(packages):
    for package in packages:
        if not PACKAGE_RE.fullmatch(package):
            raise ControlError("Invalid package name: " + package)
    if len(set(packages)) > 256:
        raise ControlError("At most 256 packages can be monitored")
    return ",".join(sorted(set(packages)))


def find_adb(explicit):
    if explicit:
        return explicit
    found = shutil.which("adb")
    if found:
        return found
    for key in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        sdk = os.environ.get(key)
        if sdk:
            candidate = Path(sdk) / "platform-tools" / ("adb.exe" if os.name == "nt" else "adb")
            if candidate.is_file():
                return str(candidate)
    raise ControlError("adb not found. Set ANDROID_HOME, add adb to PATH, or pass --adb.")


class Client:
    def __init__(self, adb, device=None, user=None, wait_seconds=8):
        self.prefix = [adb] + (["-s", device] if device else [])
        self.user = user
        self.wait_seconds = wait_seconds

    def shell(self, *arguments):
        # ADB joins shell arguments into a remote shell command. Quote every token for that shell.
        command = " ".join(shlex.quote(str(arg)) for arg in arguments)
        try:
            result = subprocess.run(self.prefix + ["shell", command], stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, encoding="utf-8", errors="replace", timeout=30)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise ControlError(str(error))
        if result.returncode:
            raise ControlError((result.stderr or result.stdout).strip() or "ADB command failed")
        # 'content' sometimes reports an exception on stdout with an exit code of zero.
        return result.stdout + result.stderr

    def current_user(self):
        if self.user is None:
            value = self.shell("am", "get-current-user").strip()
            if not value.isdigit():
                raise ControlError("Cannot determine the current Android user: " + value)
            self.user = int(value)
        return self.user

    def call(self, method, argument=None):
        args = ["content", "call", "--user", self.current_user(), "--uri", "content://" + AUTHORITY,
                "--method", method]
        if argument is not None:
            args.extend(["--arg", argument])
        return parse_result(self.shell(*args))

    def permission(self, grant):
        # Special notification access is not a runtime permission and cannot be set with pm grant.
        self.shell("cmd", "notification", "allow_listener" if grant else "disallow_listener",
                   COMPONENT, self.current_user())
        result = self.call("status")
        deadline = time.monotonic() + self.wait_seconds
        while result["status"]["permission_granted"] != grant:
            if time.monotonic() >= deadline:
                raise ControlError("The device did not change notification access. This Android build may require system settings.", result)
            time.sleep(0.2)
            result = self.call("status")
        result["command"] = "permission_grant" if grant else "permission_revoke"
        return result

    def service(self, start):
        result = self.call("service_start" if start else "service_stop")
        deadline = time.monotonic() + self.wait_seconds
        while True:
            status = result["status"]
            if start and not status["permission_granted"]:
                raise ControlError("Notification access is required. Run permission grant or authorize in Android settings.", result)
            if start and status["listener_connected"] and status["component_enabled"]:
                break
            if not start and not status["listener_connected"] and not status["component_enabled"]:
                break
            if time.monotonic() >= deadline:
                raise ControlError("Timed out waiting for the listener to " + ("connect" if start else "stop"), result)
            time.sleep(0.2)  # Bounded command completion check; never polls for new notifications.
            result = self.call("status")
        result["command"] = "service_start" if start else "service_stop"
        return result


def parser():
    root = argparse.ArgumentParser(description=__doc__)
    root.add_argument("--adb", help="Path to adb")
    root.add_argument("--device", help="ADB device serial; required if several devices are connected")
    root.add_argument("--user", type=int, help="Android user ID (default: current user)")
    root.add_argument("--wait", type=float, default=8, help="Seconds to wait for service transitions (default: 8)")
    commands = root.add_subparsers(dest="command", required=True)
    commands.add_parser("status", help="Return permission, service state and selected packages")
    commands.add_parser("api-help", help="List the App's control methods")
    permission = commands.add_parser("permission", help="Grant or revoke notification access using ADB shell")
    permission.add_argument("operation", choices=["grant", "revoke"])
    service = commands.add_parser("service", help="Start or stop the actual listener component")
    service.add_argument("operation", choices=["start", "stop"])
    recording = commands.add_parser("recording", help="Pause or resume logging without disconnecting the listener")
    recording.add_argument("operation", choices=["pause", "resume"])
    content = commands.add_parser("content", help="Include or omit notification title/body in future logs")
    content.add_argument("mode", choices=["on", "off"])
    apps = commands.add_parser("apps", help="Find Apps by name/package and edit the monitor list")
    operations = apps.add_subparsers(dest="operation", required=True)
    listing = operations.add_parser("list")
    listing.add_argument("--search", default="", help="App label or package substring, including Chinese names")
    operations.add_parser("clear", help="Clear the monitor list")
    for name in ("set", "add", "remove"):
        operation = operations.add_parser(name)
        operation.add_argument("packages", nargs="+", help="Exact package names returned by apps list")
    setup = commands.add_parser("setup", help="Grant access, set packages, resume logging and start listening")
    setup.add_argument("--packages", nargs="+", required=True)
    setup.add_argument("--content", choices=["on", "off"], help="Optional; otherwise preserve the existing content setting")
    return root


def execute(args):
    # Validate complete setup input before changing permissions or configuration.
    packages = validate_packages(args.packages) if hasattr(args, "packages") else None
    if args.wait < 0 or args.wait > 60:
        raise ControlError("--wait must be between 0 and 60 seconds")
    if args.user is not None and args.user < 0:
        raise ControlError("--user must be non-negative")
    client = Client(find_adb(args.adb), args.device, args.user, args.wait)
    if args.command == "status":
        return client.call("status")
    if args.command == "api-help":
        return client.call("help")
    if args.command == "permission":
        return client.permission(args.operation == "grant")
    if args.command == "service":
        return client.service(args.operation == "start")
    if args.command == "recording":
        return client.call("recording_" + args.operation)
    if args.command == "content":
        return client.call("content_" + args.mode)
    if args.command == "apps":
        if args.operation == "list":
            return client.call("apps", args.search)
        if args.operation == "clear":
            return client.call("packages_set", "")
        return client.call("packages_" + args.operation, packages)
    client.call("status")  # Fail early if the App is missing or its control API is unavailable.
    client.permission(True)
    client.call("packages_set", packages)
    if args.content is not None:
        client.call("content_" + args.content)
    client.call("recording_resume")
    result = client.service(True)
    result["command"] = "setup"
    return result


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        result = execute(args)
    except ControlError as error:
        result = dict(error.result or {})
        result.update(ok=False, error=str(error))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
