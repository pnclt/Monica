"""ADB client for Monica Device Bridge; Python 3.7+, standard library only."""
import argparse
import datetime
import json
import pathlib
import shlex
import subprocess
import sys
import uuid

PACKAGE = 'com.monica.devicebridge'
COMPONENT = PACKAGE + '/' + PACKAGE + '.DeviceBridgeInstrumentation'
ACTIONS = ('home', 'back', 'recents', 'notifications', 'quick-settings', 'collapse',
           'click', 'tap', 'swipe', 'scroll-forward', 'scroll-backward')


class Bridge:
    def __init__(self, adb, serial, output):
        self.adb = adb
        self.serial = serial
        self.output = pathlib.Path(output).resolve()

    def command(self, args, timeout=35):
        command = [self.adb] + (['-s', self.serial] if self.serial else []) + args
        result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
        if result.returncode:
            raise RuntimeError('ADB failed ({}): {}'.format(result.returncode, result.stderr.decode('utf8', 'replace')))
        return result.stdout

    def select_device(self):
        if self.serial:
            state = self.command(['get-state']).decode('utf8', 'replace').strip()
            if state != 'device':
                raise RuntimeError('Device is not ready: ' + state)
            return
        lines = self.command(['devices']).decode('utf8', 'replace').splitlines()[1:]
        devices = [line.split()[0] for line in lines if len(line.split()) >= 2 and line.split()[1] == 'device']
        if len(devices) != 1:
            raise RuntimeError('Expected one authorized device; found {}. Use --device SERIAL.'.format(len(devices)))
        self.serial = devices[0]

    def run(self, mode='snapshot', label=None, **options):
        run_id = uuid.uuid4().hex
        folder = self.output / ((label + '-' if label else '') + run_id)
        folder.mkdir(parents=True, exist_ok=False)
        values = dict(mode=mode, run_id=run_id)
        values.update({key: str(value) for key, value in options.items() if value is not None})
        words = ['am', 'instrument', '-w']
        for key, value in values.items():
            words.extend(['-e', key, value])
        words.append(COMPONENT)
        # adb shell joins arguments remotely; quote every value for Android's shell.
        remote = ' '.join(shlex.quote(word) for word in words)
        raw = self.command(['shell', remote], timeout=int(values.get('seconds', 0)) + 60)
        (folder / 'instrumentation.txt').write_bytes(raw)
        try:
            data = self.command(['exec-out', 'run-as', PACKAGE, 'cat', 'files/result.json'])
            report = json.loads(data.decode('utf8'))
        except Exception as error:
            raise RuntimeError('Could not read result; inspect {}: {}'.format(folder, error))
        if report.get('run_id') != run_id:
            raise RuntimeError('Result belongs to another session; serialize operations on this device.')
        (folder / 'result.json').write_bytes(data)
        if not report.get('ok') or b'DEVICE_BRIDGE_OK' not in raw:
            raise RuntimeError('Device Bridge failed: {} (report: {})'.format(report.get('error'), folder))
        if report.get('screenshot', {}).get('captured'):
            (folder / 'screen.png').write_bytes(self.command(['exec-out', 'run-as', PACKAGE, 'cat', 'files/screen.png']))
        snapshot = report['snapshot']
        print(json.dumps({'output': str(folder), 'mode': mode,
                          'nodes': snapshot['node_count'], 'visible': snapshot['visible_nodes'],
                          'clickable': snapshot['visible_clickable_nodes'],
                          'read_ms': round(snapshot['read_ms'], 2),
                          'events': len(report['events']), 'action': report.get('action')}, ensure_ascii=True), flush=True)
        return report, folder

    def survey(self):
        """Pixel-style system navigation demo. Does not tap tiles or notifications."""
        records = []

        def step(label, action, **kwargs):
            report, folder = self.run('control', label=label, action=action, samples=1, settle_ms=1100, **kwargs)
            def signature(snapshot):
                return [(node['package'], node['class'], node['text'], node['description'], node['bounds'])
                        for node in snapshot['nodes'] if node['visible_in_screen']]
            records.append({'stage': label, 'output': str(folder), 'action': report['action'],
                            'visible_tree_changed': signature(report['before']) != signature(report['snapshot']),
                            'snapshot': {k: v for k, v in report['snapshot'].items() if k != 'nodes'}})
            return report

        try:
            first = step('home', 'home')
            width, height = first['device']['width'], first['device']['height']

            def swipe(label, x1, y1, x2, y2):
                return step(label, 'swipe', x1=int(width*x1), y1=int(height*y1),
                            x2=int(width*x2), y2=int(height*y2), duration_ms=350)

            swipe('home-next', .83, .5, .17, .5)
            swipe('home-back', .17, .5, .83, .5)
            step('home-reset', 'home')
            swipe('drawer-open', .5, .88, .5, .21)
            step('drawer-down', 'scroll-forward')
            step('drawer-boundary', 'scroll-forward')
            step('drawer-up', 'scroll-backward')
            step('home-before-recents', 'home')
            step('recents', 'recents')
            swipe('recents-other-card', .18, .5, .79, .5)
            step('home-before-shade', 'home')
            step('notifications', 'notifications')
            step('notification-scroll', 'scroll-forward')
            step('quick-settings-1', 'quick-settings')
            swipe('quick-settings-2', .79, .44, .18, .44)
            swipe('quick-settings-3', .79, .44, .18, .44)
            swipe('quick-settings-back-2', .18, .44, .79, .44)
            swipe('quick-settings-back-1', .18, .44, .79, .44)
        finally:
            # Only return to Home; never open a hard-coded personal app.
            already_failed = sys.exc_info()[0] is not None
            cleanup_errors = []
            for label, action in (('collapse-final', 'collapse'), ('home-final', 'home')):
                try:
                    step(label, action)
                except (RuntimeError, OSError, subprocess.TimeoutExpired) as error:
                    cleanup_errors.append(str(error))
                    records.append({'stage': label, 'error': str(error)})
            self.output.mkdir(parents=True, exist_ok=True)
            (self.output / 'survey.json').write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding='utf8')
            if cleanup_errors:
                print('Cleanup incomplete: ' + '; '.join(cleanup_errors), file=sys.stderr)
                if not already_failed:
                    raise RuntimeError('Survey finished but cleanup failed; inspect survey.json.')


def parser():
    root = argparse.ArgumentParser(description=__doc__)
    root.add_argument('--device', help='ADB serial; optional only when exactly one authorized device is connected')
    root.add_argument('--adb', default='adb', help='ADB executable or full path')
    stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
    root.add_argument('--output', default=str(pathlib.Path(__file__).resolve().parent / 'output' / stamp))
    sub = root.add_subparsers(dest='command', required=True)
    snapshot = sub.add_parser('snapshot', help='Read the current screen without changing it')
    observe = sub.add_parser('observe', help='Observe accessibility event metadata for 1-60 seconds')
    observe.add_argument('--seconds', type=int, choices=range(1,61), default=10, metavar='1..60')
    control = sub.add_parser('control', help='Explicitly perform one system-level action')
    control.add_argument('action', choices=ACTIONS)
    control.add_argument('--text', help='Exact node text or content description')
    control.add_argument('--resource-id', dest='resource_id')
    for name in ('x', 'y', 'x1', 'y1', 'x2', 'y2'):
        control.add_argument('--' + name, type=int)
    control.add_argument('--duration-ms', type=int, default=350)
    control.add_argument('--settle-ms', type=int, default=900)
    for command in (snapshot, observe, control):
        command.add_argument('--samples', type=int, choices=range(1,11), default=3, metavar='1..10')
        command.add_argument('--no-screenshot', action='store_true')
    sub.add_parser('survey', help='Navigate Home, drawer, recents, shade and quick settings; Pixel-style layout')
    return root


def main(argv=None):
    args = parser().parse_args(argv)
    bridge = Bridge(args.adb, args.device, args.output)
    bridge.select_device()
    if args.command == 'survey':
        bridge.survey()
    else:
        options = vars(args).copy()
        for name in ('adb', 'device', 'output', 'command'):
            options.pop(name)
        options['screenshot'] = 'false' if options.pop('no_screenshot') else 'true'
        bridge.run(args.command, **options)
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (RuntimeError, OSError, subprocess.TimeoutExpired, ValueError) as error:
        print('Device Bridge: ' + str(error), file=sys.stderr)
        sys.exit(1)
