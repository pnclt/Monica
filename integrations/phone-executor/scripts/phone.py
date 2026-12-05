#!/usr/bin/env python3
"""Authenticated Monica executor client. No ADB, agent, scheduling or mutation retries."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

if sys.version_info < (3, 10):
    raise SystemExit('Python 3.12 recommended (minimum 3.10); install the Skill requirements first')
sys.path.insert(0,str(Path(__file__).resolve().parent))
try:
    import rsa_auth
except ModuleNotFoundError:
    raise SystemExit('Install dependencies: python -m pip install -r requirements.lock') from None

PROTOCOL = 'monica.executor.v1'
LIMIT = 32 * 1024 * 1024
COMMAND_LIMIT = 256 * 1024
RESOURCES = Path(__file__).resolve().parents[1] / 'references'
TERMINAL_STATES = frozenset(('executed', 'failed', 'expired', 'cancelled', 'unknown'))
EXECUTION_STATES = TERMINAL_STATES | frozenset(('accepted', 'prepared', 'dispatched'))
FRAME_ACTIONS = frozenset(('tap', 'swipe', 'back', 'input_text', 'app.background'))
KNOWN_ERRORS = frozenset(('unauthenticated','forbidden','device_offline','lease_conflict',
    'stale_fence','policy_changed','expired','clock_skew','frame_stale','page_changed',
    'wrong_foreground','permission_required','screen_locked','existing_draft','unsupported',
    'effect_unknown','conflict','invalid_request','not_found','invalid_command','invalid_grant',
    'invalid_token','rate_limited','http_error','command_conflict','invalid_cursor',
    'tls_required','storage_unavailable','internal_error','control_paused','replay',
    'signature_expired','invalid_signature','legacy_disabled'))
KNOWN_ERRORS=KNOWN_ERRORS|frozenset(('model_job_cancelled','model_job_expired','model_result_conflict','model_context_too_large','agent_stopped'))
UUID_RE = re.compile(r'^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$')
ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$')
PACKAGE_RE = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)+$')


class RelayError(ValueError):
    """Sanitized API/transport error; no credentials or raw server body retained."""
    def __init__(self, message, code='client_error', status=None, uncertain=False, command_id=None):
        super().__init__(message)
        self.code, self.status, self.uncertain, self.command_id = code, status, uncertain, command_id
    def as_dict(self):
        return {'error': {'code':self.code,'message':str(self),'http_status':self.status,
                         'uncertain':self.uncertain,'command_id':self.command_id,'mutation_retried':False}}


class ReceiptWaitTimeout(RelayError):
    def __init__(self, command_id):
        super().__init__('Receipt wait timed out; query this command ID before continuing',
                         'receipt_timeout', uncertain=True, command_id=command_id)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result: raise ValueError('Duplicate JSON key')
        result[key] = value
    return result


def finite(value, depth=0):
    if depth > 32: raise ValueError('JSON nesting exceeds 32 levels')
    if isinstance(value,float) and not math.isfinite(value): raise ValueError('Nonfinite JSON number')
    if isinstance(value,dict):
        for key,item in value.items():
            if not isinstance(key,str): raise ValueError('JSON object keys must be strings')
            finite(item,depth+1)
    elif isinstance(value,list):
        for item in value: finite(item,depth+1)
    elif value is not None and not isinstance(value,(str,bool,int,float)):
        raise ValueError('Unsupported JSON value')


def parse_json(raw):
    def invalid(_): raise ValueError('Nonfinite JSON number')
    try: value=json.loads(raw,object_pairs_hook=unique_object,parse_constant=invalid)
    except RecursionError: raise ValueError('JSON nesting exceeds limit') from None
    finite(value)
    return value


def read_json(path, limit=COMMAND_LIMIT):
    with Path(path).open('rb') as stream: raw=stream.read(limit+1)
    if len(raw)>limit: raise ValueError('JSON file exceeds allowed size')
    return parse_json(raw.decode('utf-8-sig'))


def write_json(path, value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
    raw=(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False)+'\n').encode('utf8')
    fd=os.open(str(temp),os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    try:
        with os.fdopen(fd,'wb') as stream:
            stream.write(raw);stream.flush();os.fsync(stream.fileno())
        os.replace(str(temp),str(path))
    finally:
        if temp.exists(): temp.unlink()


def _schema_check(value, schema, label='$', depth=0):
    """Bounded interpreter for exactly the keywords used in our frozen command schema."""
    if depth>32: raise ValueError('Schema nesting exceeds limit')
    types=schema.get('type')
    if types:
        types=types if isinstance(types,list) else [types]
        matches={'object':isinstance(value,dict),'array':isinstance(value,list),
                 'string':isinstance(value,str),'boolean':isinstance(value,bool),
                 'integer':isinstance(value,int) and not isinstance(value,bool),
                 'number':isinstance(value,(int,float)) and not isinstance(value,bool),'null':value is None}
        if not any(matches.get(t,False) for t in types): raise ValueError('Invalid type at '+label)
    if 'const' in schema and value!=schema['const']: raise ValueError('Invalid constant at '+label)
    if 'enum' in schema and value not in schema['enum']: raise ValueError('Unsupported value at '+label)
    if isinstance(value,dict):
        props=schema.get('properties',{})
        if any(key not in value for key in schema.get('required',[])): raise ValueError('Missing field at '+label)
        for key,item in value.items():
            if key in props: _schema_check(item,props[key],label+'.'+key,depth+1)
            elif schema.get('additionalProperties') is False: raise ValueError('Unknown field at '+label)
    if isinstance(value,str):
        if not schema.get('minLength',0)<=len(value)<=schema.get('maxLength',sys.maxsize): raise ValueError('Invalid string length at '+label)
        if 'pattern' in schema and re.search(schema['pattern'],value) is None: raise ValueError('Invalid identifier at '+label)
    if isinstance(value,(int,float)) and not isinstance(value,bool):
        if isinstance(value,float) and not math.isfinite(value): raise ValueError('Nonfinite number at '+label)
        if value<schema.get('minimum',-math.inf) or value>schema.get('maximum',math.inf): raise ValueError('Number out of bounds at '+label)
        if 'exclusiveMaximum' in schema and value>=schema['exclusiveMaximum']: raise ValueError('Number out of bounds at '+label)
    for branch in schema.get('allOf',[]): _schema_check(value,branch,label,depth+1)
    if 'if' in schema:
        try: _schema_check(value,schema['if'],label,depth+1)
        except ValueError:
            if 'else' in schema: _schema_check(value,schema['else'],label,depth+1)
        else:
            if 'then' in schema: _schema_check(value,schema['then'],label,depth+1)


def identifier(value, name='identifier', uuid_only=False):
    if not isinstance(value,str) or not (UUID_RE if uuid_only else ID_RE).fullmatch(value): raise ValueError('Invalid '+name)
    return value


def validate_command(value, device, now_ms=None):
    finite(value)
    if len(json.dumps(value,allow_nan=False).encode('utf8'))>COMMAND_LIMIT: raise ValueError('Command body exceeds 256 KiB')
    _schema_check(value,read_json(RESOURCES/'command.schema.json'))
    if value['device_id']!=device: raise ValueError('Command envelope does not match selected device')
    issued,expiry=value['issued_at_ms'],value['expires_at_ms']
    if not 0<expiry-issued<=120000: raise ValueError('Invalid command lifetime')
    now=int(time.time()*1000) if now_ms is None else now_ms
    if expiry<=now or issued>now+30000: raise ValueError('Expired command or clock mismatch; obtain a fresh observation')
    return value


def load_lease(value, now_ms=None):
    if not isinstance(value,dict): raise ValueError('Expected lease object')
    lease_id=identifier(value.get('lease_id'),'lease ID',True)
    if value.get('session_id')!=lease_id: raise ValueError('Lease/session ID mismatch')
    for key in ('fence','expires_at_ms','policy_version'):
        if isinstance(value.get(key),bool) or not isinstance(value.get(key),int) or value[key]<0: raise ValueError('Invalid lease '+key)
    if value['fence']<1: raise ValueError('Invalid lease fence')
    if not isinstance(value.get('target_package'),str) or not PACKAGE_RE.fullmatch(value['target_package']): raise ValueError('Invalid lease target package')
    if not isinstance(value.get('allowed_packages'),list) or not all(isinstance(p,str) and PACKAGE_RE.fullmatch(p) for p in value['allowed_packages']) or value['target_package'] not in value['allowed_packages']: raise ValueError('Lease target package is not granted')
    if not isinstance(value.get('capabilities'),list) or not all(isinstance(c,str) for c in value['capabilities']): raise ValueError('Invalid lease capabilities')
    now=int(time.time()*1000) if now_ms is None else now_ms
    if value['expires_at_ms']<=now: raise ValueError('Lease expired; acquire a new lease and observation')
    return value


def observation_result(value, device=None):
    if not isinstance(value,dict): raise ValueError('Expected observation or executed receipt')
    if 'execution_status' in value:
        if value['execution_status']!='executed': raise ValueError('Observation receipt is not executed')
        if device and value.get('device_id')!=device: raise ValueError('Observation receipt belongs to another device')
        value=value.get('result')
    if not isinstance(value,dict) or not isinstance(value.get('frame'),dict): raise ValueError('Observation has no frame')
    frame=value['frame'];identifier(frame.get('frame_id'),'frame ID',True)
    if not isinstance(frame.get('sha256'),str) or not re.fullmatch('[a-f0-9]{64}',frame['sha256']): raise ValueError('Invalid source frame SHA256')
    if not isinstance(frame.get('package'),str) or not PACKAGE_RE.fullmatch(frame['package']): raise ValueError('Invalid observation package')
    for key in ('width','height','captured_at_ms'):
        if isinstance(frame.get(key),bool) or not isinstance(frame.get(key),int) or frame[key]<1: raise ValueError('Invalid frame '+key)
    epoch=value.get('execution_epoch')
    if isinstance(epoch,bool) or not isinstance(epoch,int) or epoch<1: raise ValueError('Invalid observation execution epoch')
    return value


def build_command(device, lease, name, parameters=None, observation=None, ttl_ms=15000, command_id=None, now_ms=None):
    identifier(device,'device ID');now=int(time.time()*1000) if now_ms is None else now_ms;lease=load_lease(lease,now)
    if isinstance(ttl_ms,bool) or not isinstance(ttl_ms,int) or not 1<=ttl_ms<=120000: raise ValueError('Command TTL must be 1..120000 ms')
    pre={}
    if name in FRAME_ACTIONS:
        source=observation_result(observation,device);frame=source['frame']
        if frame['package']!=lease['target_package']: raise ValueError('Observation foreground differs from leased target')
        if frame['captured_at_ms']>now+30000: raise ValueError('Observation clock ahead; recapture after synchronization')
        pre={'frame_id':frame['frame_id'],'frame_sha256':frame['sha256'],'foreground_package':frame['package'],'execution_epoch':source['execution_epoch']}
    params={} if parameters is None else parameters
    if name=='observe' and parameters is None: params={'include_content':True}
    if name=='app.open':
        if parameters is None: params={'package':lease['target_package']}
        if not isinstance(params,dict) or params.get('package')!=lease['target_package']: raise ValueError('App opening must match leased target')
    value={'protocol':PROTOCOL,'command_id':str(uuid.uuid4()) if command_id is None else command_id,'device_id':device,
           'session_id':lease['session_id'],'issued_at_ms':now,'expires_at_ms':min(now+ttl_ms,lease['expires_at_ms']),
           'name':name,'parameters':params,'preconditions':pre}
    # Fence is supplied by Relay's authenticated delivery envelope, never the Agent command.
    return validate_command(value,device,now)


class Client:
    """Product RSA client. No token/bearer mode or authentication downgrade."""
    def __init__(self, base, identity, device='', ca_file=None, direct=False, timeout=30, allow_insecure_http=False, transport=None):
        if not isinstance(identity,rsa_auth.Identity): raise ValueError('RSA v2 identity required; run init (legacy tokens are not supported)')
        if device: identifier(device,'device ID')
        self.identity,self.device,self.timeout=identity,device,timeout
        self.transport=transport or rsa_auth.Transport(base,allow_insecure_http,ca_file,direct,timeout)
        self.base=self.transport.base

    @classmethod
    def from_state(cls,path=None,device='',ca_file=None,direct=False):
        config,identity,transport=rsa_auth.load_state(path,ca_file,direct)
        return cls(config['server_url'],identity,device,transport=transport)

    def path(self, suffix=''):
        if not self.device: raise ValueError('Select a device with --device or MONICA_DEVICE_ID')
        return '/v1/devices/'+urllib.parse.quote(self.device,safe='')+suffix

    def request(self, method, path, payload=None, binary=False, command_id=None, timeout=None):
        product_agent=(method=='GET' and path in {'/v2/agent/profile','/v2/agent/bot/status'}) or (method=='POST' and (path=='/v2/agent/bot/next' or re.fullmatch(r'/v2/agent/bot/jobs/[a-f0-9-]{36}/result',path)))
        if method not in ('GET','POST','DELETE','HEAD') or not (path.startswith('/v1/') or product_agent): raise ValueError('Only Relay API methods/paths accepted')
        if payload is not None: finite(payload)
        raw=b'' if payload is None else json.dumps(payload,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode('utf8')
        if len(raw)>COMMAND_LIMIT: raise ValueError('Request body exceeds 256 KiB')
        mutating=method not in ('GET','HEAD')
        try:
            proof,jti=self.identity.proof(method,path,raw)
            status,value,headers=self.transport.exchange(method,path,raw,'MonicaRSA '+proof,LIMIT,timeout)
            self.identity.response(headers.get('X-Monica-Response'),jti,status,value)
        except rsa_auth.AuthError as error:
            raise RelayError(str(error)+'; request was not retried','authentication_error',uncertain=mutating,command_id=command_id) from None
        if not 200<=status<300:
            code='http_error'
            try:
                data=parse_json(value.decode('utf8'));candidate=data.get('error',{}).get('code')
                if isinstance(candidate,str) and candidate in KNOWN_ERRORS:code=candidate
            except (ValueError,UnicodeError,AttributeError,TypeError):pass
            raise RelayError('Signed Relay HTTP %d (%s); request was not retried'%(status,code),code,status,mutating and status>=500,command_id)
        if binary:
            if not value.startswith(b'\x89PNG\r\n\x1a\n'):raise RelayError('Expected PNG artifact','invalid_response')
            return value
        try:return parse_json(value.decode('utf8'))
        except (ValueError,UnicodeError):raise RelayError('Invalid finite JSON response','invalid_response',uncertain=mutating,command_id=command_id) from None

    def devices(self): return self.request('GET','/v1/devices')

    def profile(self): return self.request('GET','/v2/agent/profile')

    def capabilities(self):
        value=self.request('GET',self.path('/capabilities'))
        if not isinstance(value,dict) or value.get('protocol')!=PROTOCOL or not isinstance(value.get('commands'),list): raise RelayError('Relay capabilities protocol mismatch','protocol_mismatch')
        if not all(isinstance(name,str) for name in value['commands']): raise RelayError('Invalid command capabilities','invalid_response')
        return value

    def events(self, after=''):
        if not isinstance(after,str) or len(after)>4096: raise ValueError('Invalid event cursor')
        value=self.request('GET',self.path('/events')+'?'+urllib.parse.urlencode({'after':after}))
        if not isinstance(value,dict) or not isinstance(value.get('events'),list) or not isinstance(value.get('next_cursor'),str) or 'gap' not in value: raise RelayError('Invalid events response','invalid_response')
        return value

    @staticmethod
    def _lease_ttl(ttl_ms):
        if isinstance(ttl_ms,bool) or not isinstance(ttl_ms,int) or not 1<=ttl_ms<=90000: raise ValueError('Lease TTL must be 1..90000 ms')

    def acquire_lease(self, job_id, target_package, ttl_ms=90000):
        identifier(job_id,'job ID')
        if not isinstance(target_package,str) or not PACKAGE_RE.fullmatch(target_package): raise ValueError('Invalid target package')
        self._lease_ttl(ttl_ms)
        value=load_lease(self.request('POST',self.path('/leases'),{'job_id':job_id,'target_package':target_package,'ttl_ms':ttl_ms}))
        if value['target_package']!=target_package: raise RelayError('Granted target differs from requested package','invalid_response',uncertain=True)
        return value

    def renew_lease(self, lease_id, ttl_ms=90000):
        identifier(lease_id,'lease ID',True);self._lease_ttl(ttl_ms)
        value=load_lease(self.request('POST',self.path('/leases/'+lease_id+'/renew'),{'ttl_ms':ttl_ms}))
        if value['lease_id']!=lease_id: raise RelayError('Renewed lease identity mismatch','invalid_response',uncertain=True)
        return value

    def release_lease(self, lease_id):
        identifier(lease_id,'lease ID',True)
        return self.request('DELETE',self.path('/leases/'+lease_id))

    def submit(self, value):
        validate_command(value,self.device)
        if value['name'] not in self.capabilities()['commands']: raise ValueError('Device does not advertise this command')
        response=self.request('POST',self.path('/commands'),value,command_id=value['command_id'])
        if not isinstance(response,dict) or response.get('command_id')!=value['command_id'] or ('device_id' in response and response['device_id']!=self.device): raise RelayError('Submitted identity mismatch; query original command ID','invalid_response',uncertain=True,command_id=value['command_id'])
        return response

    def result(self, command_id, timeout=None):
        identifier(command_id,'command ID',True)
        try: value=self.request('GET',self.path('/commands/'+command_id),command_id=command_id,timeout=timeout)
        except RelayError as error:
            error.uncertain=True
            raise
        if not isinstance(value,dict) or value.get('command_id')!=command_id or value.get('device_id')!=self.device or value.get('execution_status') not in EXECUTION_STATES: raise RelayError('Receipt identity/status mismatch','invalid_response',command_id=command_id)
        return value

    def wait(self, command_id, timeout=120, poll_interval=1, on_receipt=None):
        identifier(command_id,'command ID',True)
        if not 0<=timeout<=600 or not .05<=poll_interval<=30: raise ValueError('Invalid wait timeout or poll interval')
        deadline=time.monotonic()+timeout
        while True:
            remaining=deadline-time.monotonic()
            receipt=self.result(command_id,timeout=min(self.timeout,max(.05,remaining)))
            if on_receipt: on_receipt(receipt)
            if receipt['execution_status'] in TERMINAL_STATES: return receipt
            remaining=deadline-time.monotonic()
            if remaining<=0: raise ReceiptWaitTimeout(command_id)
            time.sleep(min(poll_interval,remaining))

    def cancel(self, command_id):
        identifier(command_id,'command ID',True)
        return self.request('POST',self.path('/commands/'+command_id+'/cancel'),{},command_id=command_id)

    def artifact(self, artifact_id):
        identifier(artifact_id,'artifact ID')
        return self.request('GET',self.path('/artifacts/'+urllib.parse.quote(artifact_id,safe='')),binary=True)


def main():
    import getpass
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state-dir',type=Path,help='Private local RSA identity directory, outside the Skill')
    parser.add_argument('--device',default=os.environ.get('MONICA_DEVICE_ID',''))
    parser.add_argument('--allow-insecure-http',action='store_true',help='Explicit HTTP opt-in; payloads remain plaintext')
    parser.add_argument('--ca-file',type=Path,help='Additional trusted CA for HTTPS only')
    parser.add_argument('--direct',action='store_true',help='Explicit direct connection without environment proxies')
    sub=parser.add_subparsers(dest='operation',required=True)
    init=sub.add_parser('init',help='Connect once with a console Agent invitation')
    init.add_argument('--invitation-file',type=Path);init.add_argument('--name',default='Codex')
    init.add_argument('--allow-insecure-http',action='store_true',default=argparse.SUPPRESS)
    sub.add_parser('status');sub.add_parser('devices');sub.add_parser('capabilities');sub.add_parser('profile')
    capture=sub.add_parser('capture',help='Acquire a short read lease, capture, verify and save PNG, then release')
    capture.add_argument('--device',default=argparse.SUPPRESS);capture.add_argument('--package');capture.add_argument('--out',type=Path,required=True)
    events=sub.add_parser('events');events.add_argument('--after',default='');events.add_argument('--out',type=Path)
    leases=sub.add_parser('lease').add_subparsers(dest='lease_operation',required=True)
    acquire=leases.add_parser('acquire');acquire.add_argument('--job-id',required=True);acquire.add_argument('--target-package',required=True);acquire.add_argument('--ttl-ms',type=int,default=90000);acquire.add_argument('--out',type=Path)
    renew=leases.add_parser('renew');renew.add_argument('--lease-id',required=True);renew.add_argument('--ttl-ms',type=int,default=90000);renew.add_argument('--out',type=Path)
    release=leases.add_parser('release');release.add_argument('--lease-id',required=True)
    build=sub.add_parser('build');build.add_argument('--lease-file',type=Path,required=True);build.add_argument('--name',required=True);build.add_argument('--parameters-file',type=Path);build.add_argument('--observation-file',type=Path);build.add_argument('--ttl-ms',type=int,default=15000);build.add_argument('--command-id');build.add_argument('--out',type=Path,required=True)
    submit=sub.add_parser('submit');submit.add_argument('--request-file',type=Path,required=True);submit.add_argument('--wait',action='store_true');submit.add_argument('--timeout',type=float,default=120);submit.add_argument('--poll-interval',type=float,default=1);submit.add_argument('--out',type=Path)
    for name in ('result','cancel','wait'):
        p=sub.add_parser(name);p.add_argument('--command-id',required=True);p.add_argument('--out',type=Path)
        if name=='wait':p.add_argument('--timeout',type=float,default=120);p.add_argument('--poll-interval',type=float,default=1)
    artifact=sub.add_parser('artifact');artifact.add_argument('--artifact-id',required=True);artifact.add_argument('--out',type=Path,required=True);artifact.add_argument('--expected-sha256')
    args=parser.parse_args();device=args.device
    state=rsa_auth.state_path(args.state_dir)
    ca=args.ca_file or os.environ.get('MONICA_RELAY_CA_FILE');direct=args.direct or os.environ.get('MONICA_RELAY_DIRECT')=='1'
    if args.operation=='init':
        raw=args.invitation_file.read_bytes() if args.invitation_file else getpass.getpass('Paste MONICA2 Agent connection code (hidden): ')
        result=rsa_auth.initialize(raw,state,args.name,args.allow_insecure_http or os.environ.get('MONICA_ALLOW_INSECURE_HTTP')=='1',ca,direct)
    elif args.operation=='build':
        params=read_json(args.parameters_file) if args.parameters_file else None
        source=read_json(args.observation_file,LIMIT) if args.observation_file else None
        result=build_command(device,read_json(args.lease_file),args.name,params,source,args.ttl_ms,args.command_id);write_json(args.out,result)
    elif args.operation=='status' and not (state/'agent.json').is_file():
        result={'initialized':False,'next_step':'Download an Agent invitation from the console and run init --invitation-file PATH'}
    else:
        client=Client.from_state(state,device,ca,direct)
        if args.operation=='profile':result=client.profile()
        elif args.operation in ('devices','status'):
            devices=client.devices()
            result=devices if args.operation=='devices' else {'initialized':True,'server_url':client.base,'identity_id':client.identity.identity_id,'authentication':'monica.auth.v2','transport':'http-plaintext' if client.base.startswith('http:') else 'https','devices':devices.get('devices',[])}
        else:
            if not client.device:
                devices=client.devices().get('devices',[])
                if len(devices)!=1:raise ValueError('Choose a phone with --device after listing devices')
                client.device=identifier(devices[0]['device_id'],'device ID')
            if args.operation=='capabilities':result=client.capabilities()
            elif args.operation=='capture':result=capture_once(client,state,args.package,args.out)
            elif args.operation=='events':result=client.events(args.after)
            elif args.operation=='lease':
                if args.lease_operation=='acquire':result=client.acquire_lease(args.job_id,args.target_package,args.ttl_ms)
                elif args.lease_operation=='renew':result=client.renew_lease(args.lease_id,args.ttl_ms)
                else:result=client.release_lease(args.lease_id)
            elif args.operation=='submit':
                command=read_json(args.request_file);result=client.submit(command)
                if args.out:write_json(args.out,result)
                if args.wait:result=client.wait(command['command_id'],args.timeout,args.poll_interval,(lambda r:write_json(args.out,r)) if args.out else None)
            elif args.operation=='artifact':
                value=client.artifact(args.artifact_id);digest=hashlib.sha256(value).hexdigest()
                if args.expected_sha256 and digest!=args.expected_sha256:raise ValueError('Artifact SHA256 mismatch')
                with args.out.open('xb') as stream:stream.write(value)
                result={'saved':str(args.out.resolve()),'bytes':len(value),'sha256':digest}
            elif args.operation=='result':result=client.result(args.command_id)
            elif args.operation=='cancel':result=client.cancel(args.command_id)
            else:result=client.wait(args.command_id,args.timeout,args.poll_interval,(lambda r:write_json(args.out,r)) if args.out else None)
            if getattr(args,'out',None) and args.operation not in ('artifact','capture'):write_json(args.out,result)
    print(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False))
    return 2 if isinstance(result,dict) and result.get('execution_status') in TERMINAL_STATES-{'executed'} else 0


def capture_once(client,state,package,out):
    if out.exists():raise ValueError('Capture destination already exists')
    caps=client.capabilities()
    if 'capture' not in caps['commands']:raise ValueError('Phone does not advertise capture; check its connection and permissions')
    if not package:
        allowed=caps.get('allowed_packages',[])
        if len(allowed)!=1:raise ValueError('Choose --package from the phone capability allowed_packages')
        package=allowed[0]
    work=Path(state)/'receipts';work.mkdir(exist_ok=True);rsa_auth.protect(work,True)
    lease=client.acquire_lease('capture-'+uuid.uuid4().hex,package,90000)
    command=build_command(client.device,lease,'capture');request_file=work/(command['command_id']+'-command.json');receipt_file=work/(command['command_id']+'-receipt.json')
    try:
        rsa_auth.private_write(request_file,rsa_auth.json_bytes(command))
        client.submit(command)
        receipt=client.wait(command['command_id'],60,.25,lambda r:rsa_auth.private_write(receipt_file,rsa_auth.json_bytes(r)))
        if receipt['execution_status']!='executed':return receipt
        frame=observation_result(receipt,client.device)['frame'];png=client.artifact(frame['artifact_id'])
        if hashlib.sha256(png).hexdigest()!=frame['sha256']:raise RelayError('Artifact SHA256 mismatch','invalid_response',command_id=command['command_id'])
        with out.open('xb') as stream:stream.write(png)
        return {'execution_status':'executed','device_id':client.device,'command_id':command['command_id'],'saved':str(out.resolve()),'sha256':frame['sha256'],'receipt_file':str(receipt_file)}
    finally:
        # Keep the original command identity/error if releasing also fails; never retry either mutation.
        failure=sys.exc_info()[1]
        try:client.release_lease(lease['lease_id'])
        except RelayError as release_error:
            if failure is None:
                release_error.command_id=command['command_id'];raise
            if isinstance(failure,RelayError):failure.args=(str(failure)+'; lease release also failed; check original command and lease',)


if __name__=='__main__':
    for stream in (sys.stdout,sys.stderr):
        if hasattr(stream,'reconfigure'):stream.reconfigure(encoding='utf-8')
    try:sys.exit(main())
    except RelayError as error:
        print(json.dumps(error.as_dict(),ensure_ascii=False),file=sys.stderr);sys.exit(1)
    except rsa_auth.AuthError as error:
        print(json.dumps({'error':{'code':'authentication_error','message':str(error),'mutation_retried':False}},ensure_ascii=False),file=sys.stderr);sys.exit(1)
    except (ValueError,OSError,TypeError) as error:
        print(json.dumps({'error':{'code':'client_error','message':str(error),'mutation_retried':False}},ensure_ascii=False),file=sys.stderr);sys.exit(1)
