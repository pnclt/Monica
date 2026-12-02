"""Bounded parallel SSH transport of unchanged, fully hashed Docker archives.

No shell interpolation from remote replies, layer rewriting, public pulls, or
image builds. Remote temporary files contain public reviewed code/APK/images.
"""
from __future__ import annotations
import argparse
from concurrent.futures import ThreadPoolExecutor,as_completed
import hashlib
import json
import math
from pathlib import Path
import re
import shlex
import subprocess
import sys
import time

CHUNK_BYTES=8*1024*1024
MAX_BYTES=512*1024*1024
MAX_CHUNKS=64
MAX_WORKERS=4
CHUNK_TIMEOUT=300
MAX_TOTAL_SECONDS=1320
PROBE_BYTES=1024*1024
PROBE_TIMEOUT=75


class TransferError(ValueError):pass


def validate_stage(value):
    if not isinstance(value,str) or not re.fullmatch(r'/tmp/monica-transfer\.[A-Za-z0-9]{8}',value):raise TransferError('invalid_remote_stage')
    return value


def file_sha(path):
    digest=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda:stream.read(1024*1024),b''):digest.update(chunk)
    return digest.hexdigest()


def plan_files(paths):
    if not isinstance(paths,dict) or not paths or set(paths)-{'images','payload'}:raise TransferError('invalid_archive_names')
    result={};total=0;parts=0
    for kind,value in paths.items():
        path=Path(value)
        if path.is_symlink() or not path.is_file():raise TransferError('invalid_local_archive')
        size=path.stat().st_size
        if not 0<size<=MAX_BYTES:raise TransferError('archive_size_exceeded')
        count=math.ceil(size/CHUNK_BYTES);total+=size;parts+=count
        if total>MAX_BYTES or parts>MAX_CHUNKS:raise TransferError('archive_total_bound_exceeded')
        result[kind]={'path':path,'size_bytes':size,'sha256':file_sha(path),'parts':count}
    return result


GUARD=r'''
import hashlib,json,os,re,secrets,shutil,stat,sys
from pathlib import Path,PurePosixPath
def guard(value):
    if not re.fullmatch(r"/tmp/monica-transfer\.[A-Za-z0-9]{8}",value):raise ValueError("stage")
    path=Path(value);info=os.lstat(value)
    if os.path.realpath(value)!=value or not stat.S_ISDIR(info.st_mode) or info.st_uid!=0 or stat.S_IMODE(info.st_mode)!=0o700:raise ValueError("stage")
    if os.geteuid()!=0:raise ValueError("owner")
    return path
def bounded(kind,index):
    if kind not in ("images","payload") or not 0<=index<64:raise ValueError("chunk")
def checksum(path):
    digest=hashlib.sha256()
    with path.open("rb") as stream:
        for data in iter(lambda:stream.read(1048576),b""):digest.update(data)
    return digest.hexdigest()
'''

CREATE='''# monica-transfer: create
if os.geteuid()!=0:raise ValueError("owner")
os.umask(0o077)
for attempt in range(16):
    value="/tmp/monica-transfer."+secrets.token_hex(4)
    try:os.mkdir(value,0o700);break
    except FileExistsError:continue
else:raise ValueError("temporary_collision")
print(str(guard(value)))
'''
CHUNK='''# monica-transfer: chunk
root=guard(sys.argv[1]);kind=sys.argv[2];index=int(sys.argv[3]);size=int(sys.argv[4]);expected=sys.argv[5]
bounded(kind,index)
if not 0<size<=8388608 or not re.fullmatch("[a-f0-9]{64}",expected):raise ValueError("chunk")
data=sys.stdin.buffer.read(size+1)
if len(data)!=size or hashlib.sha256(data).hexdigest()!=expected:raise ValueError("chunk_hash")
fd=os.open(str(root/(kind+"-"+str(index).zfill(4)+".part")),os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
with os.fdopen(fd,"wb") as stream:stream.write(data)
print("part_ok")
'''
ASSEMBLE='''# monica-transfer: assemble
root=guard(sys.argv[1]);kind=sys.argv[2];count=int(sys.argv[3]);size=int(sys.argv[4]);expected=sys.argv[5]
bounded(kind,0)
if not 1<=count<=64 or not 0<size<=536870912 or not re.fullmatch("[a-f0-9]{64}",expected):raise ValueError("archive")
temporary=root/(kind+".tar.gz.tmp");target=root/(kind+".tar.gz")
digest=hashlib.sha256();total=0
fd=os.open(str(temporary),os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
try:
    with os.fdopen(fd,"wb") as output:
        for index in range(count):
            part=root/(kind+"-"+str(index).zfill(4)+".part")
            if part.is_symlink() or not part.is_file() or not 0<part.stat().st_size<=8388608:raise ValueError("part")
            with part.open("rb") as stream:
                for data in iter(lambda:stream.read(1048576),b""):
                    total+=len(data)
                    if total>size:raise ValueError("archive_size")
                    digest.update(data);output.write(data)
    if total!=size or digest.hexdigest()!=expected:raise ValueError("archive_hash")
    os.replace(str(temporary),str(target))
except BaseException:
    if temporary.exists():temporary.unlink()
    raise
for index in range(count):(root/(kind+"-"+str(index).zfill(4)+".part")).unlink()
print(json.dumps({"sha256":digest.hexdigest(),"size_bytes":total,"parts":count},sort_keys=True))
'''
CLEANUP=r'''# monica-transfer: cleanup
if not re.fullmatch(r"/tmp/monica-transfer\.[A-Za-z0-9]{8}",sys.argv[1]):raise ValueError("stage")
if os.path.lexists(sys.argv[1]):shutil.rmtree(str(guard(sys.argv[1])))
'''
IDLE='''# monica-transfer: idle
def is_load(args):
    args=list(args[1:]);values=(b"--config",b"--context",b"-c",b"--host",b"-H",b"--log-level",b"-l",b"--tlscacert",b"--tlscert",b"--tlskey");booleans=(b"--debug",b"-D",b"--tls",b"--tlsverify")
    while args and args[0].startswith(b"-"):
        flag=args[0].split(b"=",1)[0]
        if flag in values:
            count=1 if b"=" in args[0] else 2
            if len(args)<count:return False
            args=args[count:]
        elif flag in booleans:args=args[1:]
        else:return False
    return args[:1]==[b"load"] or args[:2]==[b"image",b"load"]
loads=[]
for path in Path("/proc").iterdir():
    if not path.name.isdigit():continue
    try:
        if os.path.basename(os.readlink(str(path/"exe")))!="docker":continue
        with (path/"cmdline").open("rb") as stream:args=stream.read(8192).rstrip(b"\\0").split(b"\\0")
        if not is_load(args):continue
        with (path/"stat").open("r") as stream:raw=stream.read(8192)
        fields=raw[raw.rfind(")")+1:].split()
        loads.append({"pid":int(path.name),"start_ticks":int(fields[19]),"state":fields[0]})
    except (OSError,ValueError,IndexError):continue
print(json.dumps({"loads":loads[:8]},sort_keys=True))
'''
EXTRACT='''# monica-transfer: extract
import tarfile
root=guard(sys.argv[1]);source=root/"source";source.mkdir(mode=0o700)
count=0;total=0
with tarfile.open(str(root/"payload.tar.gz"),"r:gz") as archive:
    for member in archive:
        count+=1;total+=member.size
        parts=PurePosixPath(member.name).parts
        if count>10000 or total>1073741824 or member.size>268435456 or member.name.startswith("/") or ".." in parts or "\\\\" in member.name or not (member.isdir() or member.isfile()):raise ValueError("payload")
        archive.extract(member,str(source))
'''


class Transport:
    def __init__(self,ssh_prefix,*,deadline):
        if not isinstance(ssh_prefix,list) or not ssh_prefix or any(not isinstance(arg,str) or not arg or '\0' in arg for arg in ssh_prefix):raise TransferError('invalid_ssh_prefix')
        if not isinstance(deadline,(int,float)) or not math.isfinite(deadline) or deadline<=time.time():raise TransferError('invalid_transfer_deadline')
        self.ssh_prefix=ssh_prefix;self.deadline=min(float(deadline),time.time()+MAX_TOTAL_SECONDS)

    def command(self,action,*args):return shlex.join(['python3','-c',GUARD+'\n'+action,*map(str,args)])

    def remote(self,command,data=None,timeout=CHUNK_TIMEOUT):
        remaining=self.deadline-time.time()
        if remaining<=0:raise TransferError('transfer_deadline_exceeded')
        try:result=subprocess.run([*self.ssh_prefix,command],input=data,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=min(timeout,remaining))
        except subprocess.TimeoutExpired:raise TransferError('ssh_transfer_timeout') from None
        except OSError:raise TransferError('ssh_transport_unavailable') from None
        if result.returncode:raise TransferError('remote_transfer_step_failed')
        if len(result.stdout)>2097152:raise TransferError('remote_output_too_large')
        return result.stdout

    def create_stage(self):
        try:value=self.remote(self.command(CREATE),timeout=20).decode('ascii').strip()
        except UnicodeError:raise TransferError('invalid_remote_stage') from None
        return validate_stage(value)

    def guard_idle(self):
        try:value=json.loads(self.remote(self.command(IDLE),timeout=15))
        except (ValueError,TypeError):raise TransferError('invalid_load_guard') from None
        if not isinstance(value,dict) or not isinstance(value.get('loads'),list):raise TransferError('invalid_load_guard')
        if len(value['loads'])>8 or any(not isinstance(item,dict) or set(item)!={'pid','start_ticks','state'} or type(item['pid']) is not int or item['pid']<1 or type(item['start_ticks']) is not int or item['start_ticks']<0 or item['state'] not in {'R','S','D','T','t','Z','X','x','I','K','W','P'} for item in value['loads']):raise TransferError('invalid_load_guard')
        if value['loads']:
            print(json.dumps({'existing_docker_loads':value['loads']}),flush=True)
            raise TransferError('existing_docker_load_active')

    def probe(self):
        began=time.monotonic();data=b'\0'*PROBE_BYTES
        def discard(_):return self.remote('# monica-transfer: probe\ntimeout 65s sh -c '+shlex.quote('cat >/dev/null'),data,PROBE_TIMEOUT)
        with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:list(pool.map(discard,range(MAX_WORKERS)))
        elapsed=max(time.monotonic()-began,.001)
        return {'bytes':PROBE_BYTES*MAX_WORKERS,'elapsed_ms':round(elapsed*1000),'bytes_per_second':round(PROBE_BYTES*MAX_WORKERS/elapsed)}

    def upload(self,paths,stage):
        validate_stage(stage);plans=plan_files(paths);tasks=[]
        for kind,plan in plans.items():
            for index in range(plan['parts']):tasks.append((kind,plan,index))
        def send(item):
            kind,plan,index=item
            with plan['path'].open('rb') as stream:stream.seek(index*CHUNK_BYTES);data=stream.read(min(CHUNK_BYTES,plan['size_bytes']-index*CHUNK_BYTES))
            if not data:raise TransferError('archive_changed_during_transfer')
            output=self.remote(self.command(CHUNK,stage,kind,index,len(data),hashlib.sha256(data).hexdigest()),data,CHUNK_TIMEOUT)
            if output.strip()!=b'part_ok':raise TransferError('invalid_chunk_ack')
            print(json.dumps({'transfer_part':kind,'index':index,'bytes':len(data)}),flush=True)
        with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
            futures=[pool.submit(send,item) for item in tasks]
            try:
                for future in as_completed(futures):future.result()
            except BaseException:
                for future in futures:future.cancel()
                raise
        result={}
        for kind,plan in plans.items():
            output=self.remote(self.command(ASSEMBLE,stage,kind,plan['parts'],plan['size_bytes'],plan['sha256']),timeout=60)
            try:actual=json.loads(output)
            except (ValueError,TypeError):raise TransferError('invalid_archive_ack') from None
            expected={key:plan[key] for key in ('sha256','size_bytes','parts')}
            if actual!=expected:raise TransferError('archive_sha256_verification_failed')
            result[kind]=expected
            print(json.dumps({'verified_archive':kind,**expected}),flush=True)
        return result

    def apply(self,stage,images):
        validate_stage(stage)
        if images:self.guard_idle()
        self.remote(self.command(EXTRACT,stage),timeout=60)
        guard=self.command('guard(sys.argv[1])',stage)+'\n'
        if images:
            print('Remote Docker archive load started (whole archive SHA256 verified)',flush=True)
            command='# monica-transfer: apply load\nset -eu\n'+guard+'timeout 120s docker load < '+shlex.quote(stage+'/images.tar.gz')+' >/dev/null\n'
            self.remote(command,timeout=150)
            print('Remote Docker archive load completed',flush=True)
        print('Remote Monica deployment started (original three-image identity validation retained)',flush=True)
        command='# monica-transfer: apply deployment\nset -eu\n'+guard+'timeout 180s bash '+shlex.quote(stage+'/source/deploy/phone-relay/deploy-remote.sh')+' '+shlex.quote(stage+'/source')
        output=self.remote(command,timeout=190)
        print('Remote Monica deployment completed',flush=True)
        return output

    def cleanup(self,stage):
        validate_stage(stage)
        # Cleanup has its own small grace period, even after transfer deadline.
        try:result=subprocess.run([*self.ssh_prefix,self.command(CLEANUP,stage)],input=None,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=12)
        except (OSError,subprocess.TimeoutExpired):raise TransferError('remote_cleanup_failed') from None
        if result.returncode:raise TransferError('remote_cleanup_failed')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ssh-argv',type=Path,required=True);parser.add_argument('--payload',type=Path,required=True);parser.add_argument('--images',type=Path);parser.add_argument('--deadline',type=float,required=True)
    args=parser.parse_args();paths={'payload':args.payload}
    if args.images:paths={'images':args.images,**paths}
    transport=Transport(json.loads(args.ssh_argv.read_text()),deadline=args.deadline);stage=None
    plans=plan_files(paths);total=sum(plan['size_bytes'] for plan in plans.values())
    try:
        if args.images:transport.guard_idle()
        probe=transport.probe();remaining=transport.deadline-time.time();estimated=math.ceil(total/max(probe['bytes_per_second'],1)*1.35)+60
        print(json.dumps({'parallel_ssh_probe':probe,'archive_total_bytes':total,'estimated_transfer_seconds':estimated,'remaining_seconds':int(remaining),'fits_budget':estimated+240<remaining}),flush=True)
        if estimated+240>=remaining:raise TransferError('measured_transfer_exceeds_job_budget')
        stage=transport.create_stage();transport.upload(paths,stage)
        output=transport.apply(stage,bool(args.images));sys.stdout.buffer.write(output);sys.stdout.flush()
    finally:
        if stage:
            try:transport.cleanup(stage);print('Parallel SSH transfer temporary directory removed',flush=True)
            except TransferError:
                print(json.dumps({'temporary_cleanup_failed':True,'temporary_directory':stage}),flush=True)
                raise
    return 0


if __name__=='__main__':
    try:raise SystemExit(main())
    except (TransferError,ValueError,OSError) as error:
        code=str(error) if isinstance(error,TransferError) else 'local_transfer_failed'
        print('Parallel SSH transfer error: '+code,file=sys.stderr);raise SystemExit(1)
