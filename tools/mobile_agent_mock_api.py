#!/usr/bin/env python3
"""Loopback-only scripted protocol fixture. NOT a model or a visual recognition service.

Phone reaches this development fixture via adb reverse; this does NOT prove independent network access.
Actions apply ONLY to the explicitly selected in-app TaskPracticeActivity. Never point this at a real app.
"""
import argparse
import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import time


def action_for(messages, scenario):
    observations = []
    receipts = []
    goal = None
    image_count = 0
    for item in messages:
        content = item.get('content')
        if isinstance(content, list):
            for part in content:
                if part.get('type') == 'image_url':
                    image = part['image_url']['url']
                    assert image.startswith('data:image/png;base64,')
                    assert base64.b64decode(image.split(',', 1)[1], validate=True).startswith(b'\x89PNG\r\n\x1a\n')
                    image_count += 1
            content = next(part['text'] for part in content if part.get('type') == 'text')
        if not isinstance(content, str):
            continue
        try:
            value = json.loads(content)
        except ValueError:
            continue
        if 'authorized_package' in value:
            assert value['authorized_package'] == 'com.monica.agent', 'Fixture rejects real apps'
            goal = value['goal']
        if 'observation' in value:
            observations.append(value['observation'])
        if 'action_receipt' in value:
            receipts.append(value['action_receipt'])
    assert goal and observations and 1 <= image_count <= 2
    observation = observations[-1]
    assert observation['package'] == 'com.monica.agent'
    n = len(receipts)
    # Coordinates are hand-authored for the Pixel 6 fixture, not inferred from screenshot data.
    actions = [
        {'kind': 'tap', 'x': .5, 'y': .19},
        {'kind': 'tap', 'x': .5, 'y': .255},
        {'kind': 'input', 'text': '\u4f60\u597d\uff0c\u624b\u673a Agent'},
        {'kind': 'back'},
        {'kind': 'swipe', 'x': .45, 'y': .78, 'end_x': .45, 'end_y': .4, 'duration_ms': 400},
        {'kind': 'finish', 'outcome': 'completed', 'message': 'Scripted protocol fixture ended; verify effects separately'},
    ]
    action = dict(actions[min(n, len(actions)-1)])
    action['frame_id'] = observation['frame_id']
    if scenario == 'invalid_coordinate':
        action.update(kind='tap', x=1.5, y=.2)
    elif scenario == 'wrong_frame':
        action['frame_id'] = 'not-the-current-frame'
    elif scenario == 'wait':
        action = {'kind': 'wait', 'frame_id': observation['frame_id'], 'duration_ms': 3000}
    return action, {'observations': len(observations), 'receipts': n, 'images': image_count, 'goal_preserved': bool(goal)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8877)
    parser.add_argument('--scenario', choices=('normal', 'invalid_coordinate', 'wrong_frame', 'wait', 'slow'), default='normal')
    parser.add_argument('--log', type=Path, default=Path('artifacts/mobile-agent/mock-api.jsonl'))
    args = parser.parse_args()
    args.log.parent.mkdir(parents=True, exist_ok=True)

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            if self.path != '/v1/chat/completions':
                self.send_error(404)
                return
            try:
                size = int(self.headers.get('Content-Length', 0))
                if not 0 < size <= 8*1024*1024:
                    raise ValueError('Invalid request length')
                request = json.loads(self.rfile.read(size).decode('utf8'))
                assert request['model'] == 'fixture-not-a-model' and request['stream'] is False
                action, checks = action_for(request['messages'], args.scenario)
                if args.scenario == 'slow':
                    time.sleep(10)
                response = {'id': 'fixture-only', 'object': 'chat.completion', 'choices': [
                    {'index': 0, 'finish_reason': 'stop', 'message': {'role': 'assistant', 'content': json.dumps(action)}}]}
                payload = json.dumps(response).encode('utf8')
                with args.log.open('a', encoding='utf8') as output:
                    output.write(json.dumps({'at': time.time(), 'scenario': args.scenario, 'checks': checks,
                                             'action': action, 'scripted_fixture': True})+'\n')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception:
                self.send_error(400, 'Fixture rejected request')

        def log_message(self, *items):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', args.port), Handler)
    print('Scripted fixture on 127.0.0.1:%s, scenario=%s; not a real model' % (args.port, args.scenario), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == '__main__':
    main()
