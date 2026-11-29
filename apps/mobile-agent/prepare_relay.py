#!/usr/bin/env python3
"""Fetch the pinned TLS/WebSocket dependencies into ignored build/relay-libs; no global install."""
import hashlib
import json
from pathlib import Path
import urllib.request

ROOT=Path(__file__).resolve().parent


def main():
    items=json.loads((ROOT/'relay-dependencies.json').read_text(encoding='utf8'))
    directory=ROOT/'build/relay-libs';directory.mkdir(parents=True,exist_ok=True)
    for entry in items:
        path=directory/entry['file']
        if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest()==entry['sha256']:
            continue
        with urllib.request.urlopen(entry['url'],timeout=30) as response:
            value=response.read(8*1024*1024+1)
        if hashlib.sha256(value).hexdigest()!=entry['sha256']:
            raise ValueError('Pinned dependency SHA256 mismatch: '+entry['file'])
        temporary=path.with_suffix('.tmp');temporary.write_bytes(value);temporary.replace(path)
    print('Pinned relay JARs verified: '+str(len(items)))


if __name__=='__main__':main()
