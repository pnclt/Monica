"""Portable image identity from docker-save config bytes, not store-specific IDs.

Archive parsing never extracts files or consults a registry. Verification is
compatible with the ECS host Python 3.6 and Docker classic image store.
"""
import hashlib
import json
import re
import subprocess
import sys
import tarfile

SHA = re.compile(r'^sha256:[a-f0-9]{64}$')


def read_members(archive, names):
    found = {}
    with tarfile.open(str(archive), mode='r|gz') as stream:
        for member in stream:
            if member.name not in names:
                continue
            if member.name in found or not member.isfile() or member.size > 4 * 1024 * 1024:
                raise ValueError('Invalid/duplicate/oversized archive metadata member')
            found[member.name] = stream.extractfile(member).read()
    if set(found) != set(names):
        raise ValueError('Required archive metadata member missing')
    return found


def from_archive(archive, records):
    tags = set(row['tag'] for row in records)
    if len(tags) != len(records):
        raise ValueError('Duplicate runner image tag')
    manifest = json.loads(read_members(archive, {'manifest.json'})['manifest.json'])
    if not isinstance(manifest, list) or len(manifest) > 64:
        raise ValueError('Invalid docker-save manifest')
    references = {}
    for entry in manifest:
        archive_tags = [tag[len('docker.io/library/'):] if tag.startswith('docker.io/library/') else tag
                        for tag in (entry.get('RepoTags') or [])]
        associated = tags.intersection(archive_tags)
        if associated:
            name = entry['Config']
            if not isinstance(name, str) or len(name) > 512:
                raise ValueError('Invalid archive config reference')
            references.setdefault(name, set()).update(associated)
    if not references or len(references) > 32:
        raise ValueError('No bounded tagged image configurations found')
    configs = read_members(archive, set(references))
    selected = {}
    for name, raw in configs.items():
        config = json.loads(raw)
        # Containerd archives may include other platforms and attestations.
        # Only the selected tag-associated native linux/amd64 image qualifies.
        if config.get('architecture') != 'amd64' or config.get('os') != 'linux':
            continue
        rootfs = config.get('rootfs')
        if not isinstance(rootfs, dict) or rootfs.get('type') != 'layers' or not isinstance(rootfs.get('diff_ids'), list):
            raise ValueError('Invalid native rootfs evidence')
        if any(not isinstance(value, str) or not SHA.fullmatch(value) for value in rootfs['diff_ids']):
            raise ValueError('Invalid rootfs layer digest')
        portable = {'config_digest': 'sha256:' + hashlib.sha256(raw).hexdigest(),
                    'config_architecture': 'amd64', 'config_os': 'linux',
                    'config_rootfs': rootfs}
        for tag in references[name]:
            if tag in selected and selected[tag] != portable:
                raise ValueError('Ambiguous tagged native image configurations')
            selected[tag] = portable
    if set(selected) != tags:
        raise ValueError('Required tagged linux/amd64 configuration missing')
    return [dict(row, **selected[row['tag']]) for row in records]


def matches(row, actual):
    rootfs = actual.get('RootFS') or {}
    return (actual.get('Id') == row['config_digest']
            and actual.get('Architecture') == row['config_architecture'] == 'amd64'
            and actual.get('Os') == row['config_os'] == 'linux'
            and rootfs.get('Type') == row['config_rootfs']['type']
            and rootfs.get('Layers') == row['config_rootfs']['diff_ids'])


def cached_bases_match(records, actuals):
    """Fail closed unless BOTH queried base images exactly match full evidence."""
    base_tags = ('python:3.12-slim-bookworm', 'postgres:17-bookworm')
    try:
        by_tag = {row['tag']: row for row in records}
        if len(records) != 3 or len(by_tag) != 3 or len(actuals) != 2:
            return False
        return all(matches(by_tag[tag], actual) for tag, actual in zip(base_tags, actuals))
    except (KeyError, TypeError, AttributeError):
        return False


def verify(records, commit, inspect):
    expected = set(('python:3.12-slim-bookworm', 'postgres:17-bookworm', 'monica-relay:' + commit))
    if len(records) != 3 or set(row['tag'] for row in records) != expected:
        raise ValueError('Unexpected image evidence tags')
    for row in records:
        if not SHA.fullmatch(row['config_digest']):
            raise ValueError('Invalid portable config digest')
        actual = inspect(row['tag'])
        actual_id = actual.get('Id', '')
        if not isinstance(actual_id, str) or not SHA.fullmatch(actual_id):
            actual_id = '[invalid-or-missing]'
        print('image: tag={0} expected_config={1} actual_config={2} rootfs_arch_os_match={3}'.format(
            row['tag'], row['config_digest'], actual_id, matches(row, actual)))
        if not matches(row, actual):
            raise ValueError('Portable config/rootfs/architecture verification failed')


def inspect_local(tag):
    return json.loads(subprocess.check_output(['docker', 'image', 'inspect', tag], stderr=subprocess.DEVNULL))[0]


def main():
    if sys.argv[1] == 'archive':
        with open(sys.argv[3]) as stream:
            records = json.load(stream)
        result = from_archive(sys.argv[2], records)
        with open(sys.argv[3], 'w') as stream:
            json.dump(result, stream, indent=2)
    elif sys.argv[1] == 'verify':
        with open(sys.argv[2]) as stream:
            verify(json.load(stream), sys.argv[3], inspect_local)
        print('All three loaded config digests, linux/amd64 architecture and rootfs match archive evidence')
    elif sys.argv[1] == 'cache':
        with open(sys.argv[2]) as stream:
            records = json.load(stream)
        with open(sys.argv[3], 'rb') as stream:
            raw = stream.read(10 * 1024 * 1024 + 1)
        if len(raw) > 10 * 1024 * 1024:
            sys.exit(1)
        actuals = [json.loads(line) for line in raw.decode('utf8').splitlines() if line.strip()]
        sys.exit(0 if cached_bases_match(records, actuals) else 1)
    else:
        raise ValueError('Unsupported image evidence operation')


if __name__ == '__main__':
    try:
        main()
    except Exception:
        print('Portable Docker archive/loaded-image validation failed', file=sys.stderr)
        sys.exit(1)
