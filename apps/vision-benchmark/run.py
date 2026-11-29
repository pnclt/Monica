"""Run the offline replay APK on an explicitly selected, authorized Android device."""
import argparse
import hashlib
import json
import pathlib
import shlex
import subprocess
import time
import uuid

PACKAGE = 'com.monica.visionbenchmark'
ROOT = pathlib.Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--device', required=True)
    parser.add_argument('--data', type=pathlib.Path, required=True)
    parser.add_argument('--profiles', type=pathlib.Path, help='Override dataset profiles with a versioned profile JSON')
    parser.add_argument('--threads', type=int, choices=(1, 2, 4), default=2)
    parser.add_argument('--runs', type=int, default=20)
    parser.add_argument('--install', action='store_true')
    parser.add_argument('--adaptive', action='store_true', help='Use width-scaled movable-toolbar matching; preserves the fixed-ROI baseline by default')
    args = parser.parse_args()
    adb = ['adb', '-s', args.device]
    if args.install:
        subprocess.check_call(adb + ['install', '-r', str(ROOT / 'build/outputs/monica-vision-benchmark-debug.apk')])
    config = json.loads((args.data / 'dataset.json').read_text(encoding='utf8'))
    if args.profiles:
        config['profiles'] = json.loads(args.profiles.read_text(encoding='utf8'))['profiles']
    config_bytes = json.dumps(config, ensure_ascii=False, indent=2).encode('utf8')
    destination = args.data / ('results-t{}-{}'.format(args.threads, time.strftime('%Y%m%d-%H%M%S')))
    destination.mkdir()
    (destination / 'dataset.json').write_bytes(config_bytes)
    subprocess.check_call(adb + ['shell', 'run-as', PACKAGE, 'mkdir', '-p', 'files'])
    names = {'dataset.json'}
    names.update(p['source'] for p in config['profiles'])
    names.update(c['image'] for c in config['cases'])
    for name in sorted(names):
        if pathlib.PurePath(name).name != name:
            raise ValueError('Dataset filenames must be plain basenames')
        data = config_bytes if name == 'dataset.json' else (args.data / name).read_bytes()
        source_path = destination / 'dataset.json' if name == 'dataset.json' else args.data / name
        temporary = '/data/local/tmp/monica-vision-' + uuid.uuid4().hex + '.bin'
        try:
            subprocess.check_call(adb + ['push', str(source_path), temporary], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            remote = 'cat {} | run-as {} tee {} > /dev/null'.format(shlex.quote(temporary), PACKAGE, shlex.quote('files/' + name))
            subprocess.check_call(adb + ['shell', remote])
        finally:
            subprocess.check_call(adb + ['shell', 'rm', '-f', temporary])
        remote_hash = subprocess.check_output(adb + ['shell', 'run-as', PACKAGE, 'sha256sum', 'files/' + name]).decode().split()[0]
        if remote_hash != hashlib.sha256(data).hexdigest():
            raise RuntimeError('Transfer hash mismatch: ' + name)
    run_id = uuid.uuid4().hex
    started = time.monotonic()
    process = subprocess.run(adb + ['shell', 'am', 'instrument', '-w', '-e', 'threads', str(args.threads),
                                  '-e', 'runs', str(args.runs), '-e', 'adaptive', str(args.adaptive).lower(), '-e', 'run_id', run_id, PACKAGE + '/.VisionBenchmark'],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=300)
    (destination / 'instrumentation.txt').write_bytes(process.stdout)
    result_bytes = subprocess.check_output(adb + ['exec-out', 'run-as', PACKAGE, 'cat', 'files/result.json'])
    (destination / 'result.json').write_bytes(result_bytes)
    result = json.loads(result_bytes.decode('utf8'))
    if result.get('run_id') != run_id or not result.get('ok') or b'VISION_BENCH_OK' not in process.stdout:
        raise RuntimeError('Benchmark failed; inspect ' + str(destination))
    summary = {'output': str(destination), 'host_elapsed_seconds': time.monotonic()-started,
               'threads': args.threads, 'matching_strategy': result.get('matching_strategy'), 'cold_first_ocr_ms': result.get('cold_first_ocr_ms'),
               'sampled_peak_rss_kb': result['sampled_peak_rss_kb'], 'cases': []}
    for case in result['cases']:
        item = {'name': case['name'], 'expected': case['expected_page'], 'page': case['page'],
                'cv_p50_ms': case['cv_ms']['p50'], 'cv_p95_ms': case['cv_ms']['p95']}
        if 'ocr_ms' in case:
            item.update(ocr_p50_ms=case['ocr_ms']['p50'], ocr_p95_ms=case['ocr_ms']['p95'], lines=case['ocr_result']['line_count'])
        summary['cases'].append(item)
    (destination / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf8')
    print(json.dumps(summary, ensure_ascii=True, indent=2), flush=True)


if __name__ == '__main__':
    main()
