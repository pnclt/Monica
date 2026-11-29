#!/usr/bin/env python3
"""Read-only developer export of phone page rules; verifies native packs with the Python contract.

Exports contain private source screenshots. Keep the output under ignored artifacts/.
Does not learn, publish, change phone settings or drive the phone UI.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'services/visual-agent'))
from monica_visual.contracts import Frame, LearningRequest, load_json, validate_proposal, crop_anchors
from PIL import Image
import io


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--adb', required=True)
    parser.add_argument('--device', required=True)
    parser.add_argument('--out', type=Path, default=ROOT/'artifacts/mobile-agent/learning-acceptance/rules')
    args = parser.parse_args()
    prefix = [args.adb, '-s', args.device, 'exec-out', 'run-as', 'com.monica.agent']

    def read(*command):
        return subprocess.run(prefix+list(command), check=True, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, timeout=15).stdout

    args.out.mkdir(parents=True, exist_ok=True)
    manifest = json.loads(read('cat', 'files/page-rules-v1/active.json'))
    (args.out/'active.json').write_text(json.dumps(manifest, indent=2), encoding='utf8')
    names = read('ls', 'files/page-rules-v1').decode().split()
    results = []
    incomplete = []
    for identity in names:
        if not re.fullmatch('[a-f0-9-]{36}', identity):
            continue
        base = 'files/page-rules-v1/'+identity+'/'
        files = read('ls', base).decode().split()
        if 'candidate.json' not in files:
            incomplete.append(identity)
            continue
        directory = args.out/identity
        directory.mkdir(exist_ok=True)
        doc = json.loads(read('cat', base+'candidate.json'))
        assert doc['id'] == identity and doc['status'] == 'candidate'
        for name in ('candidate.json','proposal.json','source.png','validation.json'):
            if name in files:
                (directory/name).write_bytes(read('cat', base+name))
        assert hashlib.sha256((directory/'proposal.json').read_bytes()).hexdigest() == doc['proposal_sha256']
        request = doc['request']
        frame = Frame.read(directory/'source.png', request['frame']['frame_id'])
        req = LearningRequest(request['request_id'], request['frame'], str(frame.path), request['environment'])
        proposal = validate_proposal(load_json(directory/'proposal.json'), req, frame)
        expected = crop_anchors(proposal, frame)
        for anchor, sha in doc['crop_sha256'].items():
            assert re.fullmatch('[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}', anchor)
            data = read('cat', base+anchor+'.png')
            assert hashlib.sha256(data).hexdigest() == sha
            (directory/(anchor+'.png')).write_bytes(data)
            with Image.open(io.BytesIO(data)) as actual, Image.open(io.BytesIO(expected[anchor])) as wanted:
                assert actual.convert('RGB').tobytes() == wanted.convert('RGB').tobytes()
        validation = load_json(directory/'validation.json') if 'validation.json' in files else None
        if validation:
            assert validation['proposal_sha256'] == doc['proposal_sha256']
        results.append({'candidate_id': identity, 'page_kind': proposal['page_kind'],
                        'python_contract_passed': True, 'source_and_crops_verified': True,
                        'validation_passed': validation and validation['passed'],
                        'active': identity in manifest['active'].values()})
    result = {'generation': manifest['generation'], 'candidates': results, 'incomplete_candidates': incomplete}
    (args.out/'verification.json').write_text(json.dumps(result, indent=2), encoding='utf8')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
