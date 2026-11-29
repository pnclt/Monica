"""Fetch pinned public Android benchmark dependencies into ignored build/."""
import concurrent.futures
import hashlib
import json
import pathlib
import urllib.request
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent
BUILD = ROOT / 'build'
FILES = {
    'opencv.aar': 'https://repo.maven.apache.org/maven2/org/opencv/opencv/4.10.0/opencv-4.10.0.aar',
    'onnxruntime.aar': 'https://repo.maven.apache.org/maven2/com/microsoft/onnxruntime/onnxruntime-android/1.20.0/onnxruntime-android-1.20.0.aar',
    'det.onnx': 'https://huggingface.co/SWHL/RapidOCR/resolve/main/PP-OCRv4/ch_PP-OCRv4_det_infer.onnx',
    'rec.onnx': 'https://huggingface.co/SWHL/RapidOCR/resolve/main/PP-OCRv4/ch_PP-OCRv4_rec_infer.onnx',
    'keys.txt': 'https://raw.githubusercontent.com/PaddlePaddle/PaddleOCR/release/2.7/ppocr/utils/ppocr_keys_v1.txt',
}


def fetch(item):
    name, url = item
    path = BUILD / 'downloads' / name
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        partial = path.with_suffix(path.suffix + '.partial')
        with urllib.request.urlopen(url, timeout=60) as response, partial.open('wb') as out:
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                out.write(chunk)
        partial.replace(path)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if name == 'det.onnx' and digest != 'd2a7720d45a54257208b1e13e36a8479894cb74155a5efe29462512d42f49da9':
        raise RuntimeError('Unexpected detection model SHA256')
    print('{} {} bytes {}'.format(name, path.stat().st_size, digest), flush=True)
    return {'file': name, 'url': url, 'bytes': path.stat().st_size, 'sha256': digest}


def main():
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        manifest = list(pool.map(fetch, FILES.items()))
    for name in ('opencv', 'onnxruntime'):
        dest = BUILD / name
        with zipfile.ZipFile(str(BUILD / 'downloads' / (name + '.aar'))) as archive:
            for member in archive.namelist():
                if member == 'classes.jar' or member.startswith('jni/arm64-v8a/'):
                    archive.extract(member, str(dest))
    assets = BUILD / 'assets'
    assets.mkdir(parents=True, exist_ok=True)
    for name in ('det.onnx', 'rec.onnx', 'keys.txt'):
        (assets / name).write_bytes((BUILD / 'downloads' / name).read_bytes())
    (BUILD / 'dependencies.json').write_text(json.dumps(manifest, indent=2), encoding='utf8')


if __name__ == '__main__':
    main()
