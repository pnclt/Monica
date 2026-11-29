"""Generate only Monica-owned configuration; compatible with host Python 3.6+."""
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import sys


def validate_input(value):
    if value.get('operation') not in ('deploy', 'bootstrap'):
        raise ValueError('Unsupported operation')
    if not re.fullmatch(r'[a-f0-9]{40}', value.get('commit', '')):
        raise ValueError('Invalid commit')
    if not re.fullmatch(r'[0-9]+-[0-9]+', value.get('run_id', '')):
        raise ValueError('Invalid run identity')
    host = value.get('public_host', '')
    try:
        address = ipaddress.ip_address(host)
        value['san'] = 'IP:' + str(address)
        url_host = '[' + host + ']' if address.version == 6 else host
    except ValueError:
        if len(host) > 253 or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.-]*[A-Za-z0-9]', host):
            raise ValueError('Invalid public host')
        value['san'] = 'DNS:' + host
        url_host = host
    value['base_url'] = 'https://' + url_host + '/monica'
    value['curl_resolve'] = url_host + ':443:127.0.0.1'
    return value


def write_private(path, text, owner=False):
    path.write_text(text, encoding='utf8')
    os.chmod(str(path), 0o400 if owner else 0o600)
    if owner:
        os.chown(str(path), 10001, 10001)


def configure(root, inputs):
    value = validate_input(inputs)
    private = root / 'private'
    password_file = private / 'app-password'
    for name in ('app-password', 'admin-password'):
        secret_file = private / name
        if not secret_file.exists():
            write_private(secret_file, secrets.token_hex(32) + '\n')
        if not re.fullmatch(r'[a-f0-9]{64}', secret_file.read_text(encoding='utf8').strip()):
            raise ValueError('Unexpected private password format')
        os.chmod(str(secret_file), 0o444)  # host private/ remains 700
    # Hex alphabet is URL-safe; password never enters argv or Docker Env.
    password = password_file.read_text(encoding='utf8').strip()
    if not re.fullmatch(r'[a-f0-9]{64}', password):
        raise ValueError('Unexpected private password format')
    config = {'database_url': 'postgresql://monica:' + password + '@monica-pg:5432/monica_relay',
              'artifacts_dir': '/var/lib/monica/artifacts',
              'ssl_certfile': '/run/monica/server.pem', 'ssl_keyfile': '/run/monica/server-key.pem'}
    write_private(private / 'config.json', json.dumps(config), owner=True)
    write_private(private / 'input.json', json.dumps(value))
    return value


if __name__ == '__main__':
    try:
        configure(Path(sys.argv[1]), json.loads(Path(sys.argv[2]).read_text(encoding='utf8')))
    except Exception:
        print('Invalid deployment configuration or inaccessible private state', file=sys.stderr)
        sys.exit(1)
