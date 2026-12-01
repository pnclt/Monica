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


class DeliveryError(ValueError):
    """Controlled diagnostics only; never include redirect URLs or headers."""


def fetch(destination):
    asset = os.environ.get('MONICA_APK_ASSET_ID', '')
    expected = os.environ.get('MONICA_APK_SHA256', '')
    token = os.environ.get('GH_TOKEN', '')
    if not re.fullmatch(r'[0-9]{1,20}', asset) or not re.fullmatch(r'[0-9a-f]{64}', expected):
        raise DeliveryError('Pinned product APK asset ID/SHA256 required')
    location = os.environ.get('MONICA_APK_DOWNLOAD_URL', '')
    if not location:
        if not token:
            raise DeliveryError('A fresh scoped APK download URL is required')
        request = urllib.request.Request('https://api.github.com/repos/pnclt/Monica/releases/assets/' + asset,
            headers={'Authorization': 'Bearer ' + token, 'Accept': 'application/octet-stream',
                     'X-GitHub-Api-Version': '2022-11-28', 'User-Agent': 'Monica-product-delivery'})
        try:
            response = urllib.request.build_opener(NoRedirect).open(request, timeout=30)
        except urllib.error.HTTPError as error:
            if error.code not in (301, 302, 303, 307, 308):
                raise DeliveryError('GitHub APK asset unavailable: HTTP ' + str(error.code)) from None
            location = error.headers.get('Location', '')
    if location:
        url = urllib.parse.urlsplit(location)
        if len(location)>8192 or url.scheme != 'https' or url.hostname not in ('release-assets.githubusercontent.com', 'objects.githubusercontent.com') or url.username or url.password or url.fragment:
            raise DeliveryError('Unexpected APK asset redirect') from None
        # Capability is restricted to this one asset and short lived. No owner
        # token is placed on the runner or forwarded to this download host.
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
                    raise DeliveryError('APK asset exceeds limit')
                if size == len(chunk) and not chunk.startswith(b'PK\x03\x04'):
                    raise DeliveryError('Asset is not an APK archive')
                stream.write(chunk)
                digest.update(chunk)
        if size < 1024*1024 or digest.hexdigest() != expected:
            raise DeliveryError('Pinned APK digest mismatch')
        temporary.replace(target)
        print('Pinned consumer APK verified: sha256=' + expected + ' bytes=' + str(size))
    finally:
        if temporary.exists():
            temporary.unlink()


if __name__ == '__main__':
    try:
        fetch(sys.argv[1])
    except DeliveryError as error:
        sys.exit(str(error) + '; credentials and download URLs omitted')
    except Exception as error:
        sys.exit('Consumer APK delivery failed: ' + type(error).__name__ + '; credentials and download URLs omitted')
