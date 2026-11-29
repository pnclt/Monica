from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .contracts import Frame, LearningRequest, ProposalError, load_json, proposal_schema
from .learner import FileProposalModel, learn
from .store import CandidateStore
from .session_cli import add_commands


def write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf8")


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(description="Monica page-learning core and Codex text/image session test service")
    commands = root.add_subparsers(dest="command", required=True)
    request = commands.add_parser("request", help="Create a frame-bound request, prompt, and output schema")
    request.add_argument("--frame", required=True, type=Path)
    request.add_argument("--frame-id", required=True)
    request.add_argument("--package", default="com.tencent.mm")
    request.add_argument("--app-version", default="unknown")
    request.add_argument("--out", required=True, type=Path)
    apply = commands.add_parser("import-proposal", help="Validate external JSON and store candidate crops")
    apply.add_argument("--request", required=True, type=Path)
    apply.add_argument("--response", required=True, type=Path)
    apply.add_argument("--store", required=True, type=Path)
    apply.add_argument("--origin", choices=("external_json", "synthetic"), default="external_json")
    apply.add_argument("--provider", default="unconfigured")
    apply.add_argument("--model", default="unconfigured")
    listing = commands.add_parser("list", help="List stored candidate versions")
    listing.add_argument("--store", required=True, type=Path)
    show = commands.add_parser("show", help="Read a candidate and its evidence references")
    show.add_argument("--store", required=True, type=Path)
    show.add_argument("candidate_id")
    commands.add_parser("schema", help="Print the response JSON Schema")
    add_commands(commands)
    from .assistant.cli import add_commands as add_assistant_commands
    add_assistant_commands(commands)
    return root


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        if args.command.startswith("assistant-"):
            from .assistant.cli import execute
            result = execute(args)
        elif args.command.startswith("session-"):
            from .session_cli import execute
            result = execute(args)
        elif args.command == "request":
            frame = Frame.read(args.frame, args.frame_id)
            request = LearningRequest.create(frame, args.package, args.app_version)
            write_json(args.out, request.to_dict())
            prompt_path = args.out.with_suffix(".prompt.txt")
            schema_path = args.out.with_suffix(".schema.json")
            prompt_path.write_text(request.prompt(), encoding="utf8")
            write_json(schema_path, proposal_schema())
            result = {"request_id": request.request_id, "request": str(args.out),
                      "prompt": str(prompt_path), "schema": str(schema_path), "model_call": False}
        elif args.command == "import-proposal":
            request = LearningRequest.from_dict(load_json(args.request))
            adapter = FileProposalModel(args.response, args.origin, args.provider, args.model)
            result = learn(request, adapter, args.store)
        elif args.command == "list":
            result = {"candidates": CandidateStore(args.store).list()}
        elif args.command == "show":
            result = CandidateStore(args.store).get(args.candidate_id)
        else:
            result = proposal_schema()
        print(json.dumps(result, ensure_ascii=True, indent=2))
        return 0
    except (ProposalError, OSError, KeyError, TypeError, RuntimeError, ValueError) as error:
        print(json.dumps({"error": str(error)}, ensure_ascii=True), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
