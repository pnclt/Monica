"""Real-device checks. Requires installed APK; opens system panels and ends on Home."""
import argparse
import concurrent.futures
import json
import pathlib
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from bridge import Bridge


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--device')
    parser.add_argument('--adb', default='adb')
    parser.add_argument('--output', default=str(pathlib.Path(__file__).resolve().parents[1] / 'output' / 'smoke'))
    args = parser.parse_args()
    bridge = Bridge(args.adb, args.device, args.output)
    bridge.select_device()
    checks = []

    def check(name, passed):
        checks.append({'name': name, 'passed': bool(passed)})
        if not passed:
            raise AssertionError(name)

    def active_package(report):
        nodes = report['snapshot']['nodes']
        return nodes[0]['package'] if nodes else ''

    try:
        home, _ = bridge.run('control', label='home', action='home', samples=1)
        check('default_launcher_resolved', bool(home['device']['home_package']))
        check('home_reached', active_package(home) == home['device']['home_package'])
        check('home_has_visible_nodes', home['snapshot']['visible_nodes'] > 1)

        initial, directory = bridge.run('snapshot', label='snapshot', samples=3)
        check('binary_png_valid', (directory / 'screen.png').read_bytes().startswith(b'\x89PNG\r\n\x1a\n'))
        check('repeat_metrics_recorded', len(initial['repeat_samples']) == 2)
        check('multiple_windows_available', len(initial['windows']) >= 1)

        try:
            bridge.run('control', label='invalid-coordinate', action='tap', x=initial['device']['width'], y=1)
        except RuntimeError as error:
            check('out_of_range_coordinate_rejected', 'IllegalArgumentException' in str(error) and 'x must be' in str(error))
        else:
            check('out_of_range_coordinate_rejected', False)

        try:
            bridge.run('control', label='missing-selector', action='click', text='__MONICA_NONEXISTENT_NODE_71f8c5__')
        except RuntimeError as error:
            check('missing_node_rejected', 'IllegalArgumentException' in str(error) and 'found 0' in str(error))
        else:
            check('missing_node_rejected', False)

        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            observing = pool.submit(bridge.run, 'observe', label='observe', seconds=4, samples=1)
            time.sleep(1.5)
            # Separate ADB action while the sole Instrumentation observes.
            bridge.command(['shell', 'cmd', 'statusbar', 'expand-notifications'])
            observation, _ = observing.result(timeout=65)
        check('system_panel_reached', active_package(observation) == 'com.android.systemui')
        check('system_changes_observed', any(event['type'] in ('TYPE_WINDOW_STATE_CHANGED', 'TYPE_WINDOWS_CHANGED', 'TYPE_WINDOW_CONTENT_CHANGED') for event in observation['events']))

        bridge.run('control', label='collapse', action='collapse', samples=1)
        final, _ = bridge.run('control', label='home-final', action='home', samples=1)
        check('returned_home', active_package(final) == final['device']['home_package'])
    finally:
        bridge.output.mkdir(parents=True, exist_ok=True)
        (bridge.output / 'checks.json').write_text(json.dumps(checks, indent=2), encoding='utf8')
        # Cleanup uses fixed ADB commands so failed Instrumentation does not hide checks.
        bridge.command(['shell', 'cmd', 'statusbar', 'collapse'])
        bridge.command(['shell', 'input', 'keyevent', 'KEYCODE_HOME'])
    print('PASS: {} real-device checks'.format(len(checks)))


if __name__ == '__main__':
    main()
