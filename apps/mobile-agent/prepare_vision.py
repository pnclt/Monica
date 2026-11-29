"""Prepare pinned, already downloaded Android vision dependencies; no network requests."""
from pathlib import Path
import hashlib
import json
import zipfile

ROOT = Path(__file__).resolve().parent
SOURCE = ROOT.parent / 'vision-benchmark' / 'build'
EXPECTED = {
    'opencv.aar': 'eb2bdae229c761769d459bd42c991bdcecb4da04f7b54dcb2aa9e2cb1dc68ec0',
    'onnxruntime.aar': '07a8f71ef890afed8c6087a56220e6d558a492804276ee2dd7cb7f6262242027',
    'det.onnx': 'd2a7720d45a54257208b1e13e36a8479894cb74155a5efe29462512d42f49da9',
    'rec.onnx': '48fc40f24f6d2a207a2b1091d3437eb3cc3eb6b676dc3ef9c37384005483683b',
    'keys.txt': 'a1c84d9bdb9ab29043c58896224d32941783eb821629618416dcb08f12886492',
}


def main():
    records = []
    for name, expected in EXPECTED.items():
        path = SOURCE / 'downloads' / name
        if not path.is_file():
            raise RuntimeError('Prepare vision-benchmark dependencies first; missing ' + name)
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != expected:
            raise RuntimeError('Pinned dependency hash mismatch: ' + name)
        records.append({'file': name, 'sha256': expected, 'bytes': len(data)})
        if name.endswith('.aar'):
            dest = ROOT / 'build' / 'vision-libs' / name[:-4]
            with zipfile.ZipFile(str(path)) as archive:
                for member in archive.namelist():
                    if member == 'classes.jar' or (member.startswith('jni/arm64-v8a/') and member.endswith('.so')):
                        target = dest / member
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.write_bytes(archive.read(member))
        else:
            dest = ROOT / 'build' / 'vision-package' / 'assets' / 'vision' / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
    (ROOT / 'build' / 'vision-dependencies.json').write_text(json.dumps(records, indent=2), encoding='utf8')
    print('Verified and prepared OpenCV 4.10.0, ONNX Runtime Android 1.20.0 and PP-OCRv4 assets')


if __name__ == '__main__':
    main()
