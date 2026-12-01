"""Fetch one pinned private draft-release asset; never forward API credentials.

The release remains a distribution staging object, not a published GitHub release.
Only the installed APK is copied onto ECS. Private state and signing keys stay local.
"""
import hashlib
import os
from pathlib import Path
import re
import sys
import urllib.error
import urllib.parse
import urllib.request


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch(destination):
    asset = os.environ.get('MONICA_APK_ASSET_ID', '')
    expected = os.environ.get('MONICA_APK_SHA256', '')
    token = os.environ.get('GH_TOKEN', '')
    if not re.fullmatch(r'[0-9]{1,20}', asset) or not re.fullmatch(r'[0-9a-f]{64}', expected) or not token:
        raise ValueError('Pinned product APK asset ID/SHA256 and Actions token required')
    request = urllib.request.Request('https://api.github.com/repos/pnclt/Monica/releases/assets/' + asset,
        headers={'Authorization': 'Bearer ' + token, 'Accept': 'application/octet-stream',
                 'X-GitHub-Api-Version': '2022-11-28', 'User-Agent': 'Monica-product-delivery'})
    try:
        response = urllib.request.build_opener(NoRedirect).open(request, timeout=30)
    except urllib.error.HTTPError as error:
        if error.code not in (301, 302, 303, 307, 308):
            raise ValueError('GitHub APK asset unavailable') from None
        location = error.headers.get('Location', '')
        url = urllib.parse.urlsplit(location)
        if url.scheme != 'https' or url.hostname not in ('release-assets.githubusercontent.com', 'objects.githubusercontent.com') or url.username or url.password:
            raise ValueError('Unexpected APK asset redirect') from None
        # New request contains no GitHub Authorization header.
        response = urllib.request.urlopen(urllib.request.Request(location, headers={'User-Agent':'Monica-product-delivery'}), timeout=60)
    target = Path(destination)
    temporary = target.with_suffix('.part')
    digest = hashlib.sha256()
    size = 0
    try:
        with response, temporary.open('wb') as stream:
            while True:
                chunk = response.read(1024*1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > 80*1024*1024:
                    raise ValueError('APK asset exceeds limit')
                if size == len(chunk) and not chunk.startswith(b'PK\x03\x04'):
                    raise ValueError('Asset is not an APK archive')
                stream.write(chunk)
                digest.update(chunk)
        if size < 1024*1024 or digest.hexdigest() != expected:
            raise ValueError('Pinned APK digest mismatch')
        temporary.replace(target)
        print('Pinned consumer APK verified: sha256=' + expected + ' bytes=' + str(size))
    finally:
        if temporary.exists():
            temporary.unlink()


if __name__ == '__main__':
    try:
        fetch(sys.argv[1])
    except Exception:
        sys.exit('Consumer APK delivery failed; credentials and download URLs omitted')
