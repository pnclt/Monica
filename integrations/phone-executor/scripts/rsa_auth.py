"""monica.auth.v2 client. RSA primitives are provided exclusively by PyCA cryptography."""
import base64
import contextlib
import hashlib
import json
import math
import os
from pathlib import Path
import re
import ssl
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

AUTH_PROTOCOL='monica.auth.v2'
UUID_RE=re.compile(r'^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$')
HEX_RE=re.compile(r'^[a-f0-9]{64}$')


class AuthError(ValueError):
    pass


def sha(raw): return hashlib.sha256(raw).hexdigest()
def b64(raw): return base64.urlsafe_b64encode(raw).decode('ascii').rstrip('=')


def unb64(value,limit=1048576):
    if not isinstance(value,str) or len(value)>((limit+2)//3)*4 or not re.fullmatch(r'[A-Za-z0-9_-]+',value):
        raise AuthError('Invalid bounded base64url data')
    try: raw=base64.b64decode(value+'='*((-len(value))%4),altchars=b'-_',validate=True)
    except (ValueError,TypeError): raise AuthError('Invalid base64url data') from None
    if len(raw)>limit or b64(raw)!=value: raise AuthError('Noncanonical base64url data')
    return raw


def json_bytes(value):
    return json.dumps(value,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode('utf8')


def parse(raw):
    def pairs(items):
        out={}
        for k,v in items:
            if k in out: raise AuthError('Duplicate JSON key')
            out[k]=v
        return out
    def invalid(_): raise AuthError('Nonfinite JSON')
    def check(value,depth=0):
        if depth>32:raise AuthError('Authentication JSON nesting limit exceeded')
        if isinstance(value,float) and not math.isfinite(value):raise AuthError('Nonfinite authentication JSON')
        if isinstance(value,dict):
            for item in value.values():check(item,depth+1)
        elif isinstance(value,list):
            for item in value:check(item,depth+1)
    try:
        result=json.loads(raw,object_pairs_hook=pairs,parse_constant=invalid);check(result);return result
    except (ValueError,UnicodeError,RecursionError): raise AuthError('Invalid authentication JSON') from None


def public_key(pem):
    if not isinstance(pem,str) or len(pem)>8192 or not pem.startswith('-----BEGIN PUBLIC KEY-----'):
        raise AuthError('Expected RSA SubjectPublicKeyInfo PEM')
    try: key=serialization.load_pem_public_key(pem.encode('ascii'))
    except (ValueError,UnicodeError,TypeError): raise AuthError('Invalid RSA public key') from None
    if not isinstance(key,rsa.RSAPublicKey) or not 2048<=key.key_size<=4096 or key.public_numbers().e!=65537:
        raise AuthError('Unsupported RSA public key')
    return key


def public_pem(key):
    if isinstance(key,rsa.RSAPrivateKey): key=key.public_key()
    return key.public_bytes(serialization.Encoding.PEM,serialization.PublicFormat.SubjectPublicKeyInfo).decode('ascii')


def fingerprint(key):
    if isinstance(key,rsa.RSAPrivateKey): key=key.public_key()
    return sha(key.public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo))


def sign(key,typ,kid,claims):
    header={'alg':'RS256','typ':typ,'kid':kid}
    text=b64(json_bytes(header))+'.'+b64(json_bytes(claims))
    signature=key.sign(text.encode('ascii'),padding.PKCS1v15(),hashes.SHA256())
    return text+'.'+b64(signature)


def verify(token,key,typ,kid,issuer,audience,now=None):
    if not isinstance(token,str) or len(token)>2*1048576: raise AuthError('Missing or oversized signed proof')
    parts=token.split('.')
    if len(parts)!=3: raise AuthError('Invalid signed proof')
    header=parse(unb64(parts[0],4096));claims=parse(unb64(parts[1]))
    if header!={'alg':'RS256','typ':typ,'kid':kid} or not isinstance(claims,dict):
        raise AuthError('Signed proof header mismatch')
    try: key.verify(unb64(parts[2],512),(parts[0]+'.'+parts[1]).encode('ascii'),padding.PKCS1v15(),hashes.SHA256())
    except (InvalidSignature,ValueError): raise AuthError('Signed proof verification failed') from None
    if claims.get('iss')!=issuer or claims.get('aud')!=audience or not UUID_RE.fullmatch(str(claims.get('jti',''))):
        raise AuthError('Signed proof identity mismatch')
    iat,exp=claims.get('iat'),claims.get('exp')
    now=time.time() if now is None else now
    if type(iat) is not int or type(exp) is not int or not 0<exp-iat<=60 or iat>now+5 or exp<now-5:
        raise AuthError('Signed proof expired or clock mismatch')
    return claims


def base_url(value,allow_http=False):
    if not isinstance(value,str) or len(value)>2048: raise AuthError('Invalid server address')
    value=value.strip().rstrip('/')
    try:
        p=urllib.parse.urlsplit(value);port=p.port
    except ValueError: raise AuthError('Invalid server address') from None
    if p.scheme not in ('https','http') or not p.hostname or p.username is not None or p.password is not None or p.query or p.fragment:
        raise AuthError('Expected server origin and optional deployment prefix')
    if port is not None and not 1<=port<=65535: raise AuthError('Invalid server port')
    if p.scheme=='http' and allow_http is not True: raise AuthError('HTTP requires explicit --allow-insecure-http')
    if p.path and (not re.fullmatch(r'(?:/[A-Za-z0-9_-]+)+',p.path) or p.path.endswith('/v1') or p.path.endswith('/v2')):
        raise AuthError('Invalid deployment prefix')
    if any(ord(c)<33 or ord(c)>126 for c in value): raise AuthError('Invalid server address')
    return value


def invitation(raw,allow_http=False):
    if isinstance(raw,bytes):
        try: raw=raw.decode('utf-8-sig')
        except UnicodeError: raise AuthError('Invalid invitation file') from None
    if isinstance(raw,str):
        if len(raw)>65536: raise AuthError('Invitation exceeds size limit')
        raw=raw.strip()
        value=parse(unb64(raw[8:],32768)) if raw.startswith('MONICA2.') else parse(raw)
    else: value=raw
    if isinstance(value,dict) and set(value)=={'connection_code'}:
        return invitation(value['connection_code'],allow_http)
    fields={'version','server_url','server_key_id','invitation_token','role','allow_insecure_http'}
    if not isinstance(value,dict) or set(value)!=fields or type(value['version']) is not int or value['version']!=2 or value['role']!='agent':
        raise AuthError('Use a version 2 Agent invitation from the console')
    if type(value['allow_insecure_http']) is not bool or not isinstance(value['server_key_id'],str) or not HEX_RE.fullmatch(value['server_key_id']):
        raise AuthError('Invalid invitation trust settings')
    token=value['invitation_token']
    if not isinstance(token,str) or not 1<=len(token)<=256 or any(ord(c)<33 or ord(c)>126 for c in token):
        raise AuthError('Invalid invitation token')
    result=dict(value)
    result['server_url']=base_url(value['server_url'],allow_http and value['allow_insecure_http'])
    return result


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): return None


class Transport:
    def __init__(self,base,allow_http=False,ca_file=None,direct=False,timeout=30):
        self.base=base_url(base,allow_http);self.timeout=timeout
        if not 0<timeout<=120: raise AuthError('Invalid network timeout')
        if self.base.startswith('http:') and ca_file: raise AuthError('HTTP cannot use a CA file; clear the CA configuration')
        context=ssl.create_default_context()
        if ca_file: context.load_verify_locations(cafile=str(ca_file))
        handlers=[NoRedirect(),urllib.request.HTTPSHandler(context=context)]
        if direct: handlers.append(urllib.request.ProxyHandler({}))
        self.opener=urllib.request.build_opener(*handlers)

    def exchange(self,method,path,raw=b'',authorization=None,limit=32*1048576,timeout=None):
        parsed=urllib.parse.urlsplit(path)
        if not path.startswith(('/v1/','/v2/')) or parsed.scheme or parsed.netloc or parsed.fragment or any(ord(c)<33 or ord(c)>126 for c in path):
            raise AuthError('Only application API paths are allowed')
        headers={'Accept':'application/json, image/png'}
        if raw: headers['Content-Type']='application/json'
        if authorization: headers['Authorization']=authorization
        request=urllib.request.Request(self.base+path,data=raw if method not in ('GET','HEAD') else None,headers=headers,method=method)
        try:
            try: response=self.opener.open(request,timeout=self.timeout if timeout is None else timeout)
            except urllib.error.HTTPError as error: response=error
            with response:
                body=response.read(limit+1)
                if len(body)>limit: raise AuthError('Response exceeds size limit')
                return response.code,body,response.headers
        except (urllib.error.URLError,TimeoutError,OSError):
            raise AuthError('Connection failed; no request was retried') from None


def bootstrap(transport,pin):
    status,raw,_=transport.exchange('GET','/v2/identity',limit=32768)
    if status!=200: raise AuthError('Server identity unavailable; no authentication fallback')
    value=parse(raw)
    if not isinstance(value,dict) or value.get('protocol')!=AUTH_PROTOCOL: raise AuthError('Server identity protocol mismatch')
    profile_raw=unb64(value.get('profile_b64'),16384);profile=parse(profile_raw)
    if not isinstance(profile,dict) or set(profile)!={'server_key_id','signing_public_key','encryption_public_key','server_time_ms'}:
        raise AuthError('Invalid server identity profile')
    signing=public_key(profile['signing_public_key']);encryption=public_key(profile['encryption_public_key'])
    if fingerprint(signing)!=pin or profile['server_key_id']!=pin: raise AuthError('Server fingerprint mismatch; obtain a fresh trusted invitation')
    if fingerprint(signing)==fingerprint(encryption): raise AuthError('Server signing and encryption keys must be separate')
    if type(profile['server_time_ms']) is not int or profile['server_time_ms']<=0: raise AuthError('Invalid signed server time')
    claims=verify(value.get('proof'),signing,'monica-bootstrap+jwt',pin,pin,'monica-bootstrap',profile['server_time_ms']/1000)
    if claims.get('body_sha256')!=sha(profile_raw): raise AuthError('Server identity profile hash mismatch')
    return profile,signing,encryption


class Identity:
    def __init__(self,key,identity_id,pin,server_key,offset=0):
        if not isinstance(key,rsa.RSAPrivateKey) or key.key_size!=3072 or key.public_key().public_numbers().e!=65537:
            raise AuthError('Expected local RSA-3072 Agent key')
        if not isinstance(identity_id,str) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,128}',identity_id): raise AuthError('Invalid Agent identity')
        if fingerprint(server_key)!=pin: raise AuthError('Pinned server key mismatch')
        self.key,self.identity_id,self.pin,self.server_key,self.offset=key,identity_id,pin,server_key,offset
        self.seen={};self.lock=threading.Lock()

    def now(self): return time.time()+self.offset

    def proof(self,method,path,raw):
        now=int(self.now());jti=str(uuid.uuid4())
        claims={'iss':self.identity_id,'sub':self.identity_id,'aud':self.pin,'iat':now,'exp':now+45,'jti':jti,
                'htm':method,'htu':path,'body_sha256':sha(raw)}
        return sign(self.key,'monica-request+jwt',self.identity_id,claims),jti

    def response(self,proof,request_jti,status,raw,audience=None):
        claims=verify(proof,self.server_key,'monica-response+jwt',self.pin,self.pin,audience or self.identity_id,self.now())
        if claims.get('request_jti')!=request_jti or type(claims.get('status')) is not int or claims['status']!=status or claims.get('body_sha256')!=sha(raw):
            raise AuthError('Signed response request/status/body mismatch')
        with self.lock:
            now=self.now();self.seen={k:v for k,v in self.seen.items() if v>=now-5}
            if claims['jti'] in self.seen: raise AuthError('Replayed signed response')
            if len(self.seen)>=4096: raise AuthError('Response replay window full')
            self.seen[claims['jti']]=claims['exp']


def protect(path,directory=False):
    """Keep private state local to the owner; fail closed if ACL installation fails."""
    if os.name!='nt':
        os.chmod(path,0o700 if directory else 0o600);return
    who=subprocess.run(['whoami','/user','/fo','csv','/nh'],capture_output=True,text=True,check=True)
    sid=re.search(r'S-1-\d+(?:-\d+)+',who.stdout)
    if not sid: raise AuthError('Cannot determine private-state owner')
    grant='*'+sid.group(0)+(':(OI)(CI)F' if directory else ':F')
    result=subprocess.run(['icacls',str(path),'/inheritance:r','/grant:r',grant],capture_output=True)
    if result.returncode: raise AuthError('Cannot restrict private-state permissions')


def private_write(path,raw):
    path=Path(path)
    if path.is_symlink(): raise AuthError('Private state must not be a symlink')
    temp=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
    fd=os.open(str(temp),os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    try:
        protect(temp)
        with os.fdopen(fd,'wb') as stream:
            fd=None;stream.write(raw);stream.flush();os.fsync(stream.fileno())
        os.replace(temp,path);protect(path)
    finally:
        if fd is not None: os.close(fd)
        if temp.exists():temp.unlink()


def state_path(value=None):
    path=Path(value or os.environ.get('MONICA_STATE_DIR') or (Path.home()/'.monica'/'phone-executor')).expanduser().resolve()
    # State is never placed inside the installed Skill, including arbitrary custom paths.
    package=Path(__file__).resolve().parents[1]
    if path==package or package in path.parents or path in package.parents: raise AuthError('Choose a private state directory separate from the Skill package')
    return path


@contextlib.contextmanager
def state_lock(path):
    path=Path(path);path.mkdir(parents=True,exist_ok=True);protect(path,True)
    lock=path/'.init.lock'
    if lock.is_symlink():raise AuthError('Private state lock must not be a symlink')
    fd=os.open(str(lock),os.O_CREAT|os.O_RDWR,0o600);locked=False
    try:
        protect(lock)
        if os.fstat(fd).st_size==0:os.write(fd,b'0')
        os.lseek(fd,0,os.SEEK_SET)
        try:
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(fd,msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            locked=True
        except OSError:raise AuthError('Another initialization is running for this private state') from None
        yield
    finally:
        if locked:
            os.lseek(fd,0,os.SEEK_SET)
            if os.name=='nt':msvcrt.locking(fd,msvcrt.LK_UNLCK,1)
            else:fcntl.flock(fd,fcntl.LOCK_UN)
        os.close(fd)


def initialize(raw_invitation,path,name='Codex',allow_http=False,ca_file=None,direct=False):
    invite=invitation(raw_invitation,allow_http)
    if not isinstance(name,str) or not 1<=len(name)<=100 or any(ord(c)<32 for c in name): raise AuthError('Agent name must contain 1..100 readable characters')
    path=state_path(path)
    with state_lock(path):
        config_file=path/'agent.json';pending_file=path/'pending.json';key_file=path/'agent-key.pem'
        if config_file.exists(): raise AuthError('This state is already registered; use status or choose another private state directory')
        if key_file.exists():
            try:key=serialization.load_pem_private_key(key_file.read_bytes(),password=None)
            except (ValueError,TypeError):raise AuthError('Cannot load local Agent private key') from None
        else:
            key=rsa.generate_private_key(public_exponent=65537,key_size=3072)
            private_write(key_file,key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
        if not isinstance(key,rsa.RSAPrivateKey) or key.key_size!=3072:raise AuthError('Invalid local Agent key')
        if pending_file.exists():
            pending=parse(pending_file.read_bytes())
            if pending.get('server_url')!=invite['server_url'] or pending.get('server_key_id')!=invite['server_key_id'] or pending.get('invitation_sha256')!=sha(invite['invitation_token'].encode()):
                raise AuthError('Pending registration belongs to another invitation; use a separate private state directory')
            registration=unb64(pending['registration_b64'],16384)
            if parse(registration).get('public_key')!=public_pem(key):raise AuthError('Pending registration key mismatch')
        else:
            registration=json_bytes({'role':'agent','name':name,'public_key':public_pem(key),'install_id':str(uuid.uuid4())})
            pending={'server_url':invite['server_url'],'server_key_id':invite['server_key_id'],'invitation_sha256':sha(invite['invitation_token'].encode()),'registration_b64':b64(registration)}
            private_write(pending_file,json_bytes(pending))
        transport=Transport(invite['server_url'],allow_http and invite['allow_insecure_http'],ca_file,direct)
        profile,server_key,encryption=bootstrap(transport,invite['server_key_id']);offset=profile['server_time_ms']/1000-time.time()
        plaintext=json_bytes({'token':invite['invitation_token'],'registration_sha256':sha(registration)})
        if len(plaintext)>encryption.key_size//8-66:raise AuthError('Invitation exceeds OAEP plaintext limit')
        ciphertext=encryption.encrypt(plaintext,padding.OAEP(mgf=padding.MGF1(hashes.SHA256()),algorithm=hashes.SHA256(),label=None))
        fp=fingerprint(key);now=int(time.time()+offset);jti=str(uuid.uuid4())
        proof=sign(key,'monica-register+jwt',fp,{'iss':fp,'sub':fp,'aud':invite['server_key_id'],'iat':now,'exp':now+45,'jti':jti,'body_sha256':sha(registration),'invitation_sha256':sha(ciphertext)})
        status,reply,headers=transport.exchange('POST','/v2/register',json_bytes({'protocol':AUTH_PROTOCOL,'registration_b64':b64(registration),'invitation_ciphertext':b64(ciphertext),'proof':proof}),limit=65536)
        verifier=Identity(key,fp,invite['server_key_id'],server_key,offset)
        verifier.response(headers.get('X-Monica-Response'),jti,status,reply,fp)
        if not 200<=status<300:raise AuthError('Signed registration was rejected; request was not retried')
        result=parse(reply)
        if not isinstance(result,dict) or result.get('protocol')!=AUTH_PROTOCOL or result.get('role')!='agent' or result.get('server_key_id')!=invite['server_key_id']:
            raise AuthError('Registration identity mismatch')
        identity=Identity(key,result.get('identity_id'),invite['server_key_id'],server_key,offset)
        config={'protocol':AUTH_PROTOCOL,'server_url':invite['server_url'],'server_key_id':identity.pin,'server_signing_public_key':public_pem(server_key),
                'identity_id':identity.identity_id,'role':'agent','account_id':result.get('account_id'),'allow_insecure_http':invite['server_url'].startswith('http:'),
                'clock_offset':offset,'ca_file':str(Path(ca_file).resolve()) if ca_file else None}
        private_write(config_file,json_bytes(config));pending_file.unlink()
        return {'registered':True,'role':'agent','server_url':identity_url(config),'identity_id':identity.identity_id,'transport':'http-plaintext' if config['allow_insecure_http'] else 'https'}


def identity_url(config): return config['server_url']


def load_state(path,ca_file=None,direct=False):
    path=state_path(path)
    try:
        config=parse((path/'agent.json').read_bytes())
        key=serialization.load_pem_private_key((path/'agent-key.pem').read_bytes(),password=None)
    except (OSError,ValueError,TypeError):raise AuthError('Agent is not initialized or local state is invalid; run init') from None
    if config.get('protocol')!=AUTH_PROTOCOL or config.get('role')!='agent' or type(config.get('allow_insecure_http')) is not bool:
        raise AuthError('Invalid product identity; legacy bearer credentials are not accepted')
    transport=Transport(config['server_url'],config['allow_insecure_http'],ca_file or config.get('ca_file'),direct)
    stored=public_key(config['server_signing_public_key'])
    if fingerprint(stored)!=config['server_key_id']:raise AuthError('Local server pin mismatch')
    profile,server_key,_=bootstrap(transport,config['server_key_id'])
    identity=Identity(key,config['identity_id'],config['server_key_id'],server_key,profile['server_time_ms']/1000-time.time())
    return config,identity,transport
