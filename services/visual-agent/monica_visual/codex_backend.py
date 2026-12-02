"""Dialogue-only Codex CLI backend, using explicit persisted thread IDs."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path


INSTRUCTIONS = (
    "You are the dialogue backend for Monica's local test API. Handle the complete conversation, "
    "including attached screenshots, previous user messages, and your previous replies. "
    "Follow the session instructions and answer the latest user message. "
    "This is a conversation-only backend: do not call tools, inspect the computer or repository, "
    "modify files, operate apps, or send messages to other people. Describe or propose actions as text "
    "when requested; do not execute them. Do not claim images or facts that were not supplied. "
    "Return the requested answer directly, without coding-agent progress messages."
)


class BackendError(RuntimeError):
    def __init__(self, message: str, thread_id: str | None = None, uncertain: bool = True, response_text: str | None = None):
        super().__init__(message)
        self.thread_id = thread_id
        self.uncertain = uncertain
        self.response_text = response_text


@dataclass(frozen=True)
class DialogueReply:
    text: str
    thread_id: str
    usage: dict


class CodexBackend:
    def __init__(self, executable: str = "codex", timeout: float = 180):
        self.executable = shutil.which(executable) or executable
        self.timeout = timeout

    def command(self, thread_id: str | None, images: list[Path]) -> list[str]:
        command = [self.executable, "exec"]
        if thread_id:
            command.append("resume")
        command += ["--json", "--ignore-user-config", "--skip-git-repo-check"]
        overrides = {
            "sandbox_mode": "read-only", "approval_policy": "never", "web_search": "disabled",
            "developer_instructions": INSTRUCTIONS,
            "features.shell_tool": False, "features.apps": False, "features.plugins": False,
            "features.browser_use": False, "features.browser_use_external": False,
            "features.computer_use": False, "features.multi_agent": False,
            "features.multi_agent_v2": False, "features.hooks": False,
            "features.image_generation": False, "features.view_image": False,
        }
        for key, value in overrides.items():
            command.extend(["-c", key + "=" + json.dumps(value, ensure_ascii=False)])
        for image in images:
            command.extend(["--image", str(image)])
        command.append("--")
        if thread_id:
            command.append(thread_id)
        command.append("-")
        return command

    @staticmethod
    def parse_events(raw: bytes, existing_thread: str | None, exit_code: int) -> DialogueReply:
        thread_id, text, usage, completed = existing_thread, "", {}, False
        tool_used = False
        for line in raw.decode("utf8", "replace").splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if event.get("type") == "thread.started":
                actual = event.get("thread_id")
                if existing_thread and actual != existing_thread:
                    raise BackendError("Backend resumed a different thread", existing_thread)
                thread_id = actual
            if event.get("type") == "turn.completed":
                completed, usage = True, event.get("usage", {})
            item = event.get("item", {})
            if event.get("type") == "item.completed" and item.get("type") == "agent_message":
                text = item.get("text", "")
            if item.get("type") in {"command_execution", "file_change", "mcp_tool_call", "web_search"}:
                tool_used = True
        if tool_used:
            raise BackendError("Dialogue-only backend attempted a tool operation", thread_id)
        if exit_code or not completed or not thread_id or not text:
            raise BackendError("Codex turn did not complete; inspect the local backend logs", thread_id)
        return DialogueReply(text, thread_id, usage)

    def reply(self, *, thread_id: str | None, instructions: str, text: str, images: list[Path], work: Path, logs: Path) -> DialogueReply:
        work.mkdir(parents=True, exist_ok=True)
        logs.mkdir(parents=True, exist_ok=True)
        prompt = text
        if not thread_id:
            prompt = "SESSION INSTRUCTIONS\n" + instructions + "\n\nUSER MESSAGE\n" + text
        environment = os.environ.copy()
        # Each API session has its own explicit CLI thread, independent of the development chat.
        environment.pop("CODEX_THREAD_ID", None)
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        try:
            process = subprocess.Popen(self.command(thread_id, images), stdin=subprocess.PIPE,
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=work,
                                       env=environment, creationflags=flags)
        except OSError as error:
            raise BackendError("Cannot start Codex CLI", thread_id, uncertain=False) from error
        try:
            stdout, stderr = process.communicate(prompt.encode("utf8"), timeout=self.timeout)
        except (KeyboardInterrupt, SystemExit):
            process.kill()
            process.communicate()
            raise
        except subprocess.TimeoutExpired:
            process.kill()
            stdout, stderr = process.communicate()
            (logs / "events.jsonl").write_bytes(stdout)
            (logs / "stderr.log").write_bytes(stderr)
            raise BackendError("Codex turn timed out; session needs recovery", thread_id)
        (logs / "events.jsonl").write_bytes(stdout)
        (logs / "stderr.log").write_bytes(stderr)
        return self.parse_events(stdout, thread_id, process.returncode)
