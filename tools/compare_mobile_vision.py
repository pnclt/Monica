#!/usr/bin/env python3
"""Summarize exported real phone runs. Do not infer success from a model completion claim."""
import argparse
import hashlib
import json
from pathlib import Path
import statistics


def summarize(run):
    events = run.get('events', [])
    def rows(stage):
        return [e.get('detail', {}) for e in events if e.get('stage') == stage]
    states = [row['state'] for row in rows('perception')]
    payload = rows('model_request_payload')
    screenshot_ms = sum(row.get('capture_and_save_ms', 0) for row in rows('screenshot_saved'))
    model_ms = sum(row.get('elapsed_ms', 0) for row in rows('model_response'))
    perception_ms = sum(state.get('elapsed_ms', 0) for state in states)
    return {'id': run['id'], 'mode': run.get('perception_mode'), 'status': run['status'], 'goal': run.get('goal'),
            'apk_sha256': run.get('apk_sha256'), 'model': run.get('model'), 'wall_ms': run.get('duration_ms'),
            'model_calls': len(rows('model_request_started')), 'model_responses': len(rows('model_response')),
            'image_calls': sum(row.get('image_count', 0) > 0 for row in payload),
            'text_only_calls': sum(row.get('image_count', 0) == 0 for row in payload),
            'model_ms': model_ms, 'screenshot_ms': screenshot_ms, 'perception_ms': perception_ms,
            'other_ms': None if run.get('duration_ms') is None else run['duration_ms'] - model_ms - screenshot_ms - perception_ms,
            'cv_ms': [s['cv_ms'] for s in states if 'cv_ms' in s],
            'ocr_stage_ms': [r.get('stage_elapsed_ms', 0) for s in states for r in s.get('ocr_regions', [])],
            'ocr_runs': sum(s.get('ocr_runs', 0) for s in states), 'ocr_cache_hits': sum(s.get('ocr_cache_hits', 0) for s in states),
            'pss_kb_samples': [s['pss_kb'] for s in states if 'pss_kb' in s],
            'unknown_observations': sum(s.get('page') == 'unknown' for s in states),
            'discarded_stale_actions': len(rows('model_action_discarded')),
            'native_submissions': len(rows('action_dispatched')), 'local_workflows': len(rows('local_read_workflow_verified')),
            'input_actions': sum(row.get('action', {}).get('kind') == 'input' for row in rows('action_request')),
            'model_finish_claim': rows('model_finish_claim'), 'automatic_business_success_asserted': False}


def aggregate(runs):
    groups = {}
    for row in runs:
        mode = row['mode']
        groups.setdefault(mode, []).append(row)
    output = {}
    for mode, rows in groups.items():
        finished = [row for row in rows if row['wall_ms'] is not None]
        output[mode] = {'n': len(rows), 'statuses': [row['status'] for row in rows],
                        'wall_ms': [row['wall_ms'] for row in rows],
                        'wall_median_ms': statistics.median(row['wall_ms'] for row in finished) if finished else None,
                        'model_calls': [row['model_calls'] for row in rows],
                        'image_calls': [row['image_calls'] for row in rows],
                        'text_only_calls': [row['text_only_calls'] for row in rows]}
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runs', nargs='+', required=True, help='Explicit exported run IDs; include failed trials rather than silently filtering them')
    parser.add_argument('--root', type=Path, default=Path('artifacts/mobile-agent/exports'))
    parser.add_argument('--out', type=Path, default=Path('artifacts/mobile-agent/vision-comparison.json'))
    args = parser.parse_args()
    runs = [summarize(json.loads((args.root / identity / 'run.json').read_text(encoding='utf8'))) for identity in args.runs]
    if len({(r['goal'], r['apk_sha256'], r['model']) for r in runs}) != 1:
        raise ValueError('Comparison requires the same goal, installed APK and model')
    output = {'runs': runs, 'groups': aggregate(runs), 'limits': 'Wall times are real trials, not an OCR-only or vendor-model benchmark. Model claims require independent screenshot/effect review.'}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding='utf8')
    print(json.dumps(output['groups'], ensure_ascii=True, indent=2))


if __name__ == '__main__':
    main()
