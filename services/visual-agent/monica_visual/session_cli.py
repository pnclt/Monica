from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

from .session_client import SessionClient

DEFAULT_DIRECTORY = Path("artifacts/visual-agent/session-service")


def add_commands(commands):
    serve = commands.add_parser("session-serve", help="Run the loopback text-and-image session test API")
    serve.add_argument("--state-dir", type=Path, default=DEFAULT_DIRECTORY)
    serve.add_argument("--port", type=int, default=8765)
    serve.add_argument("--codex")
    serve.add_argument("--timeout", type=float)
    serve.add_argument("--config", type=Path)
    start = commands.add_parser("session-start", help="Start the session API as a hidden background process")
    start.add_argument("--state-dir", type=Path, default=DEFAULT_DIRECTORY)
    start.add_argument("--port", type=int, default=8765)
    start.add_argument("--codex")
    start.add_argument("--timeout", type=float)
    start.add_argument("--config", type=Path)
    for command in ("session-stop", "session-create", "session-send", "session-history", "session-turn"):
        parser = commands.add_parser(command)
        parser.add_argument("--state-dir", type=Path, default=DEFAULT_DIRECTORY)
        if command == "session-create":
            parser.add_argument("--instructions")
        elif command == "session-send":
            parser.add_argument("--session", required=True)
            parser.add_argument("--text", default="")
            parser.add_argument("--image", type=Path, action="append", default=[])
            parser.add_argument("--request-id")
            parser.add_argument("--wait", action="store_true")
        elif command == "session-history":
            parser.add_argument("session_id")
        elif command == "session-turn":
            parser.add_argument("turn_id")


def start_service(directory: Path, port: int, codex: str | None = None, timeout: float | None = None, config_path: Path | None = None) -> dict:
    directory = directory.resolve()
    directory.mkdir(parents=True, exist_ok=True)
    previous_boot = None
    try:
        client = SessionClient.from_directory(directory)
        health = client.request("GET", "/health")
        info = json.loads((directory / "service.json").read_text(encoding="utf8"))
        previous_boot = info.get("boot_id")
        if health.get("boot_id") == info.get("boot_id"):
            return {**info, "status": "already_running"}
    except (OSError, ValueError, RuntimeError):
        pass
    from .chat_model import load_config
    load_config(directory, config_path, codex, timeout)
    command = [sys.executable, "-m", "monica_visual", "session-serve", "--state-dir", str(directory), "--port", str(port)]
    if codex is not None:
        command.extend(["--codex", codex])
    if timeout is not None:
        command.extend(["--timeout", str(timeout)])
    if config_path is not None:
        command.extend(["--config", str(config_path.resolve())])
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    with (directory / "stdout.log").open("ab") as stdout, (directory / "stderr.log").open("ab") as stderr:
        process = subprocess.Popen(command,
                    stdout=stdout, stderr=stderr, stdin=subprocess.DEVNULL, creationflags=flags,
                    start_new_session=os.name != "nt")
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError("Session service exited; inspect " + str(directory / "stderr.log"))
        try:
            client = SessionClient.from_directory(directory)
            health = client.request("GET", "/health")
            info = json.loads((directory / "service.json").read_text(encoding="utf8"))
            # Windows virtualenv launchers may use a different PID from the Python server.
            if health.get("boot_id") == info.get("boot_id") and info.get("boot_id") != previous_boot:
                return {**info, "status": "running"}
        except (OSError, ValueError, RuntimeError):
            pass
        time.sleep(.2)
    raise RuntimeError("Timed out starting local session service; inspect its local logs")


def execute(args):
    if args.command in {"session-serve", "session-start"}:
        if not 1 <= args.port <= 65535 or (args.timeout is not None and not 1 <= args.timeout <= 600):
            raise ValueError("Invalid service port or model timeout")
    if args.command == "session-serve":
        from .session_service import serve
        serve(args.state_dir, args.port, args.codex, args.timeout, args.config)
        return {"status": "stopped"}
    if args.command == "session-start":
        return start_service(args.state_dir, args.port, args.codex, args.timeout, args.config)
    client = SessionClient.from_directory(args.state_dir)
    if args.command == "session-stop":
        return client.request("POST", "/admin/shutdown", {})
    if args.command == "session-create":
        return client.create(args.instructions)
    if args.command == "session-send":
        turn = client.send(args.session, args.text, args.image, args.request_id)
        return client.wait(turn["turn_id"]) if args.wait else turn
    if args.command == "session-history":
        return client.request("GET", "/v1/sessions/" + args.session_id)
    if args.command == "session-turn":
        return client.request("GET", "/v1/turns/" + args.turn_id)
    raise ValueError("Unknown session command")
