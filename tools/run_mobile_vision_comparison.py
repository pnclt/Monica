#!/usr/bin/env python3
"""Developer runner: opens local experiment buttons and reads results, never drives task actions.

Requires the phone API configuration to be set beforehand. Host CV is ONLY a before/after test
check outside the measured run; perception, model requests and all task actions run in the APK.
"""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
import unicodedata

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'services/visual-agent'))
from monica_visual.assistant.vision import PageMatcher, CpuOcr, read_image
import cv2
import numpy as np


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--adb', required=True)
    parser.add_argument('--device', required=True)
    parser.add_argument('--modes', nargs='+', choices=('screenshot', 'perception', 'local_tools'),
                        default=['screenshot','local_tools','perception','perception','screenshot','local_tools','local_tools','perception','screenshot'])
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--allow-initial-unknown', action='store_true', help='Separate fallback experiment; never mix with matched-home comparison')
    parser.add_argument('--truth', type=Path, default=ROOT/'artifacts/mobile-agent/vision-reading-truth.json')
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    truth = json.loads(args.truth.read_text(encoding='utf8'))
    def normalized(value):
        return ''.join(unicodedata.normalize('NFKC',value).split())
    (args.out/'plan.json').write_text(json.dumps({'modes': args.modes, 'allow_initial_unknown': args.allow_initial_unknown,
        'host_role':'setup UI and pre/post QA only', 'runtime':'android_native', 'planned_before_runs': True,
        'truth_sha256':hashlib.sha256(args.truth.read_bytes()).hexdigest()}, indent=2), encoding='utf8')
    adb = [args.adb, '-s', args.device]
    matcher = PageMatcher(ROOT/'artifacts/pixel6-vision', ROOT/'apps/mobile-agent/profiles/wechat-static-icons-v2.json')
    qa_ocr = CpuOcr(ROOT/'apps/vision-benchmark/build/assets')
    def shell(*items):
        subprocess.run(adb+['shell']+list(items), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
    def read(name):
        return subprocess.run(adb+['exec-out','run-as','com.monica.agent','cat',name], stdout=subprocess.PIPE, check=True).stdout
    def identity():
        return next(node.text for node in ET.fromstring(read('shared_prefs/agent.xml')) if node.get('name') == 'last_run')
    def screen(name):
        data = subprocess.run(adb+['exec-out','screencap','-p'], stdout=subprocess.PIPE, check=True).stdout
        (args.out/name).write_bytes(data)
        page = matcher.classify(cv2.imdecode(np.frombuffer(data,np.uint8),cv2.IMREAD_COLOR))['page']
        return {'page':page,'sha256':hashlib.sha256(data).hexdigest()}
    for index, mode in enumerate(args.modes):
        before = screen('%02d-start.png'%index)
        if before['page'] != 'wechat.home' and not (args.allow_initial_unknown and index == 0):
            raise RuntimeError('Start page is not verified WeChat home; prepare the page outside the experiment')
        old_id = identity()
        shell('am','start','-f','0x10008000','-n','com.monica.agent/.MainActivity');time.sleep(.7)
        shell('input','tap','540','1596');time.sleep(.7)
        shell('input','tap','540',{'screenshot':'723','perception':'849','local_tools':'975'}[mode]);time.sleep(2)
        run_id = identity()
        if run_id == old_id:
            raise RuntimeError('Local task button did not start a new run')
        deadline = time.monotonic()+315
        while True:
            run = json.loads(read('files/runs/'+run_id+'/run.json').decode('utf8'))
            if run.get('mode') != 'agent' or run.get('perception_mode') != mode or run.get('read_only') is not True:
                raise RuntimeError('Unexpected phone task or mode')
            if run['status'] != 'running':
                break
            if time.monotonic() > deadline:
                raise RuntimeError('Phone task exceeded its runtime deadline')
            time.sleep(1)
        # Everything above the terminal report is captured by native wall_ms. This QA is outside it.
        after = screen('%02d-end.png'%index)
        export = subprocess.run([sys.executable,str(ROOT/'tools/mobile_agent.py'),'export','--run',run_id,'--adb',args.adb],
                                cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)
        verification = json.loads(export.stdout.decode('utf8'))
        details = json.loads((ROOT/'artifacts/mobile-agent/exports'/run_id/'verification.json').read_text(encoding='utf8'))
        visited_target = False
        for shot in details['screenshots']:
            image = read_image(Path(shot['file']))
            if matcher.classify(image)['page'] == 'wechat.chat':
                h,w = image.shape[:2]
                header = qa_ocr(image,(round(w*.09),round(h*.0533),round(w*.88),round(h*.1075)))
                if any(normalized(line['text']) == normalized(truth['chat_name']) for line in header['lines']):
                    visited_target = True
                    break
        claims = [event['detail'].get('message','') for event in run['events'] if event['stage'] == 'model_finish_claim']
        copied_text = bool(claims and normalized(truth['visible_text']) in normalized(claims[-1]))
        row = {'index':index,'mode':mode,'id':run_id,'status':run['status'],'duration_ms':run.get('duration_ms'),
               'start':before,'end':after,'matches_local_apk':verification['matches_local_apk'],
               'visited_target_chat_verified_after_run':visited_target,'finish_contains_expected_visible_text':copied_text,
               'host_control_during_task':False}
        with (args.out/'runs.jsonl').open('a',encoding='utf8') as out:out.write(json.dumps(row)+'\n')
        print(json.dumps(row),flush=True)
        if after['page'] != 'wechat.home':
            raise RuntimeError('Task did not return to verified home; failed run retained, do not silently reset/retry')


if __name__ == '__main__':
    main()
