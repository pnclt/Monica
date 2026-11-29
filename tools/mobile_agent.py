#!/usr/bin/env python3
"""Read/export native control and Agent task evidence; never drives phone actions."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import struct
import subprocess

PACKAGE = "com.monica.agent"
UUID = re.compile(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}\Z")
PNG = re.compile(r"[a-f0-9-]{36}\.png\Z")


def evaluate_report(value, verified_screenshots, apk_hash):
    """Check recorded effects as well as the terminal flag; callers verify PNG bytes first."""
    events = value.get("events", [])
    def details(stage):
        return [event.get("detail", {}) for event in events if event.get("stage") == stage]
    taps, inputs, swipes = (details(stage) for stage in ("tap_effect_verified", "input_effect_verified", "swipe_effect_verified"))
    labels = {screenshot["label"] for screenshot in verified_screenshots}
    screenshot_ok = {"baseline", "after_click", "after_chinese_input", "before_swipe", "after_swipe"}.issubset(labels)
    tap_ok = len(taps) == 1 and type(taps[0].get("actual_click_count")) is int and taps[0]["actual_click_count"] == taps[0].get("expected_click_count") == 1
    input_ok = len(inputs) == 1 and isinstance(inputs[0].get("expected"), str) and bool(inputs[0]["expected"]) and inputs[0].get("actual") == inputs[0]["expected"]
    input_ok = input_ok and any(item.get("input_verified") is True and item.get("text") == inputs[0]["expected"] for item in details("input_verified"))
    swipe_ok = len(swipes) == 1 and all(type(swipes[0].get(key)) is int for key in ("before_scroll_y", "after_scroll_y", "delta_pixels"))
    swipe_ok = swipe_ok and swipes[0]["after_scroll_y"] - swipes[0]["before_scroll_y"] == swipes[0]["delta_pixels"] and swipes[0]["delta_pixels"] >= 40
    stages = {event.get("stage") for event in events}
    abilities = value.get("status") == "passed" and value.get("runtime") == "android_native" and screenshot_ok and tap_ok and input_ok and swipe_ok and "run_failed" not in stages
    samples = [value.get("transport_at_start", {}), value.get("transport_at_finish", {})] + [event.get("transport", {}) for event in events]
    detached = value.get("mode") == "detached" and abilities and all(
        sample.get("usb_state_known") is True and sample.get("usb_connected") is False
        and sample.get("wireless_debugging_enabled") == 0
        and sample.get("last_usb_connected_elapsed_ms", value["started_elapsed_ms"] + 1) <= value["started_elapsed_ms"]
        for sample in samples)
    matches = bool(apk_hash and apk_hash == value.get("apk_sha256"))
    return {"four_abilities_passed": bool(abilities), "physical_usb_detached_verified": bool(detached),
            "matches_local_apk": matches, "detached_acceptance_passed": bool(detached and matches)}


def summarize_agent_trace(value):
    """Describe the loop without treating model claims or gesture callbacks as verified business success."""
    if value.get('mode') != 'agent':
        return None
    events = value.get('events', [])
    def rows(stage):
        return [event.get('detail', {}) for event in events if event.get('stage') == stage]
    receipts = rows('action_receipt')
    perception = [row.get('state', {}) for row in rows('perception')]
    payloads = rows('model_request_payload')
    learning = rows('page_learning_model_request_started')
    learning_counts_complete = not rows('page_learning_request') or bool(learning)
    planner_count = len(rows('model_request_started'))
    return {'observations': len(rows('observation')), 'model_responses': len(rows('model_response')),
            # Preserve old planner-only fields for the 0.3.0 comparison; totals include learning/repair.
            'model_requests_started': planner_count,
            'planner_model_requests_started': planner_count,
            'learning_model_requests_started': len(learning) if learning_counts_complete else None,
            'total_model_requests_started': planner_count + len(learning) if learning_counts_complete else None,
            'learning_request_counts_complete': learning_counts_complete,
            'total_image_model_requests': (sum(row.get('image_count', 0) > 0 for row in payloads)
                                           + sum(row.get('image_count', 0) > 0 for row in learning)) if learning_counts_complete else None,
            'image_model_requests': sum(row.get('image_count', 0) > 0 for row in payloads),
            'text_only_model_requests': sum(row.get('image_count', 0) == 0 for row in payloads),
            'native_action_submissions': len(rows('action_dispatched')),
            'perception_count': len(perception), 'ocr_runs': sum(row.get('ocr_runs', 0) for row in perception),
            'ocr_cache_hits': sum(row.get('ocr_cache_hits', 0) for row in perception),
            'local_read_workflows_verified': len(rows('local_read_workflow_verified')),
            'executed_actions': len([row for row in receipts if row.get('execution_status') == 'executed']),
            'uncertain_or_failed_actions': len([row for row in receipts if row.get('execution_status') != 'executed']),
            'discarded_stale_actions': len(rows('model_action_discarded')),
            'model_finish_claims': rows('model_finish_claim'), 'business_effect_verified': False,
            'model_reasoning_quality_tested': False,
            'fixture_effects': {stage: rows(stage) for stage in ('fixture_click', 'fixture_text', 'fixture_scroll')}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("list", "export"))
    parser.add_argument("--adb", default=shutil.which("adb"))
    parser.add_argument("--device", required=True)
    parser.add_argument("--run", default="latest")
    parser.add_argument("--out", type=Path, default=Path("artifacts/mobile-agent/exports"))
    parser.add_argument("--apk", type=Path, default=Path("apps/mobile-agent/build/outputs/monica-mobile-agent-debug.apk"))
    args = parser.parse_args()
    if not args.adb:
        parser.error("adb not found; provide --adb")
    prefix = [args.adb, "-s", args.device, "exec-out", "run-as", PACKAGE]

    def read(*command):
        result = subprocess.run(prefix + list(command), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
        if result.returncode:
            raise RuntimeError(result.stderr.decode("utf8", "replace") or result.stdout.decode("utf8", "replace"))
        return result.stdout

    if args.command == 'export' and args.run != 'latest':
        if not UUID.fullmatch(args.run):
            raise ValueError('Invalid requested run identity')
        ids = [args.run]
    else:
        ids = [value for value in read("ls", "files/runs").decode("utf8").split() if UUID.fullmatch(value)]
    reports = []
    for identity in ids:
        raw = read("cat", "files/runs/" + identity + "/run.json")
        value = json.loads(raw.decode("utf8"))
        if value.get("id") != identity:
            raise RuntimeError("Run identity mismatch")
        reports.append((value, raw))
    reports.sort(key=lambda row: row[0]["started_ms"])
    if args.command == "list":
        print(json.dumps([{"id": row[0]["id"], "mode": row[0]["mode"], "status": row[0]["status"],
                           "duration_ms": row[0].get("duration_ms")} for row in reports], ensure_ascii=True, indent=2))
        return
    matches = reports[-1:] if args.run == "latest" else [row for row in reports if row[0]["id"] == args.run]
    if not matches:
        raise RuntimeError("Requested run was not found")
    value, raw = matches[0]
    directory = args.out.resolve() / value["id"]
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "run.json").write_bytes(raw)
    if value.get('mode') == 'agent':
        names = read('ls', 'files/runs/' + value['id']).decode('utf8').split()
        if 'context.json' in names:
            context = read('cat', 'files/runs/' + value['id'] + '/context.json')
            parsed = json.loads(context.decode('utf8'))
            if parsed.get('schema_version') != 1 or not isinstance(parsed.get('entries'), list):
                raise ValueError('Invalid persisted task context')
            (directory / 'context.json').write_bytes(context)
        # A task may stop before its first observation/context is saved.
    screenshots = []
    for event in value["events"]:
        if event["stage"] != "screenshot_saved":
            continue
        frame = event["detail"]["frame"]
        name = frame["path"].rsplit("/", 1)[-1]
        if not PNG.fullmatch(name):
            raise RuntimeError("Unexpected frame filename")
        data = read("cat", "files/runs/" + value["id"] + "/" + name)
        if hashlib.sha256(data).hexdigest() != frame["sha256"]:
            raise RuntimeError("Screenshot hash mismatch")
        if data[:8] != b"\x89PNG\r\n\x1a\n" or struct.unpack(">II", data[16:24]) != (frame["width"], frame["height"]):
            raise RuntimeError("Screenshot dimensions/type mismatch")
        (directory / name).write_bytes(data)
        screenshots.append({"label": event["detail"]["label"], "file": str(directory / name),
                            "width": frame["width"], "height": frame["height"], "sha256": frame["sha256"],
                            "capture_and_save_ms": event["detail"]["capture_and_save_ms"]})
    apk_hash = hashlib.sha256(args.apk.read_bytes()).hexdigest() if args.apk.is_file() else None
    summary = {"id": value["id"], "mode": value["mode"], "status": value["status"], **evaluate_report(value, screenshots, apk_hash),
               "duration_ms": value.get("duration_ms"), "screenshots": screenshots,
               "effects": [event["detail"] for event in value["events"] if event["stage"] in {"tap_effect_verified", "input_effect_verified", "swipe_effect_verified"}],
               "limits": "USB state and wireless-debugging setting are OS observations; connected mode is not physical-detachment proof."}
    if value.get('mode') == 'agent':
        summary['agent_trace'] = summarize_agent_trace(value)
        summary['limits'] += ' Agent loop traces do not establish model reasoning quality or independent API connectivity.'
    (directory / "verification.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf8")
    compact = {key: item for key, item in summary.items() if key not in {"screenshots", "effects", "agent_trace"}}
    if 'agent_trace' in summary:
        compact['agent_trace'] = {key: item for key, item in summary['agent_trace'].items() if key not in {'fixture_effects', 'model_finish_claims'}}
    print(json.dumps(compact, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
