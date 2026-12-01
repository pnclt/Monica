"""Inspect every release assets/res entry without printing contents or suspected secrets."""
import hashlib
import json
from pathlib import Path
import re
import sys
import zipfile

apk=Path(sys.argv[1])
findings=[]
checked=[]
patterns={
    'private_key_pem':rb'-----BEGIN (?:RSA |EC |ENCRYPTED )?PRIVATE KEY-----',
    'model_api_key':rb'(?<![A-Za-z0-9])sk-[A-Za-z0-9_-]{20,}',
    'aws_access_key':rb'AKIA[A-Z0-9]{16}',
    'private_lan_address':rb'(?<![0-9])(?:192\.168\.\d{1,3}\.\d{1,3}|10\.\d{1,3}\.\d{1,3}\.\d{1,3}|172\.(?:1[6-9]|2[0-9]|3[01])\.\d{1,3}\.\d{1,3})(?![0-9])',
}
with zipfile.ZipFile(apk) as archive:
    for name in archive.namelist():
        if name.endswith('/') or not name.startswith(('assets/','res/')):
            continue
        checked.append(name)
        if re.search(r'(?:^|/)(?:vectors|test-only|private|recipient|secrets)(?:/|[-_.])|\.(?:pem|p12|jks|keystore)$',name,re.I):
            findings.append({'file':name,'kind':'forbidden_release_resource'})
        content=archive.read(name)
        for kind,pattern in patterns.items():
            if re.search(pattern,content):findings.append({'file':name,'kind':kind})
        if re.search(rb'"(?:api_key|device_credential|invitation_token|setup_token)"\s*:\s*"[^"\s]{8,}"',content):
            findings.append({'file':name,'kind':'embedded_private_configuration'})
report={'apk_sha256':hashlib.sha256(apk.read_bytes()).hexdigest(),'size':apk.stat().st_size,'assets_res_entries_checked':len(checked),'checked_files':checked,'findings':findings,'scope':'Every assets/res entry; regex/filename scan plus public-resource inventory, not proof against arbitrary concealed secrets.'}
Path(sys.argv[2]).write_text(json.dumps(report,indent=2),encoding='utf8')
print(json.dumps({k:report[k] for k in ('apk_sha256','size','assets_res_entries_checked','findings')},ensure_ascii=True))
sys.exit(bool(findings))
