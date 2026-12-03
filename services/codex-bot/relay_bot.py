"""Outbound RSA Codex Bot connector. No listener, shell tools, ADB or phone actions."""
from __future__ import annotations
import argparse
import contextlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'integrations/phone-executor/scripts'))
from phone import Client,RelayError
import rsa_auth
from monica_codex_bot import BotBackend,BackendError,normalized_messages,INSTRUCTIONS


def emit(event,**fields):
    print(json.dumps({'event':event,**fields,'at_ms':int(time.time()*1000)},ensure_ascii=False),flush=True)


def safe_code(error):
    value=getattr(error,'code','bot_transport_failed')
    return value if isinstance(value,str) and re.fullmatch(r'[a-z0-9_]{1,64}',value) else 'bot_transport_failed'


class Heartbeat:
    def __init__(self,factory):self.factory=factory;self.done=threading.Event();self.thread=None
    def __enter__(self):
        def run():
            while not self.done.wait(5):
                try:self.factory().request('GET','/v2/agent/bot/status',timeout=8)
                except Exception:pass # Main result submission remains authoritative.
        self.thread=threading.Thread(target=run,daemon=True);self.thread.start();return self
    def __exit__(self,*args):self.done.set();self.thread.join(timeout=1)


class Runner:
    def __init__(self,state,executable='codex',direct=False,ca_file=None,backend_factory=None):
        self.state=rsa_auth.state_path(state)
        self.runtime=self.state/'bot-runtime';self.runtime.mkdir(parents=True,exist_ok=True);rsa_auth.protect(self.runtime,True)
        self.pending=self.runtime/'pending.json'
        self.executable=shutil.which(executable) or executable
        def factory():
            try:return Client.from_state(self.state,ca_file=ca_file,direct=direct)
            except rsa_auth.AuthError:
                # Keep the existing identity, ACL and pin checks authoritative.
                # Bootstrap is a read; no initialization or pin replacement is
                # attempted, and private exception details never reach logs.
                raise RelayError('Bot bootstrap unavailable; existing identity retained','bot_bootstrap_unavailable') from None
        self.factory=factory
        self.backend_factory=backend_factory or (lambda model,timeout:BotBackend(self.executable,timeout,model))

    def authenticated(self):
        flags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0
        try:r=subprocess.run([self.executable,'login','status'],capture_output=True,timeout=10,creationflags=flags)
        except (OSError,subprocess.TimeoutExpired):return False
        return r.returncode==0

    def save(self,value):rsa_auth.private_write(self.pending,rsa_auth.json_bytes(value))

    def submit_pending(self,client):
        if not self.pending.exists():return False
        value=rsa_auth.parse(self.pending.read_bytes());job=value['job_id']
        if not isinstance(job,str) or not re.fullmatch(r'[a-f0-9-]{36}',job):raise ValueError('Invalid private pending job')
        if 'result' not in value:
            # A crashed model turn may have completed, but it never performed
            # phone actions. Do not recompute it or fabricate a model result.
            value['result']={'claim_token':value['claim_token'],'action':{},'usage':{},'error_code':'bot_interrupted_no_replay'}
            self.save(value)
        try:
            response=client.request('POST','/v2/agent/bot/jobs/'+job+'/result',value['result'])
            if response.get('accepted') is not True:raise ValueError('Result was not acknowledged')
            emit('result_acknowledged',job_id=job,model_ok=value['result']['error_code'] is None)
        except RelayError as error:
            if error.status in {403,404,409,410,422} and not getattr(error,'uncertain',False):
                # Expired/revoked jobs cannot be turned into a new task.
                emit('result_rejected',job_id=job,code=safe_code(error))
            else:raise
        self.pending.unlink();return True

    def process(self,client,job,server_time_ms):
        required={'job_id','messages','model','expires_at_ms','claim_token'}
        if not isinstance(job,dict) or not required<=set(job):raise ValueError('Invalid Bot job')
        if not isinstance(job['job_id'],str) or not re.fullmatch(r'[a-f0-9-]{36}',job['job_id']):raise ValueError('Invalid job ID')
        if not isinstance(job['claim_token'],str) or not 16<=len(job['claim_token'])<=256:raise ValueError('Invalid claim token')
        model=job['model']
        if not isinstance(model,str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,199}',model):raise ValueError('Invalid model ID')
        if type(job['expires_at_ms']) is not int or type(server_time_ms) is not int:raise ValueError('Invalid job expiry')
        ttl=(job['expires_at_ms']-server_time_ms)/1000
        pending={key:job[key] for key in ['job_id','claim_token','expires_at_ms']};self.save(pending)
        payload={'claim_token':job['claim_token'],'action':{},'usage':{},'error_code':None}
        started=time.monotonic();emit('model_started',job_id=job['job_id'])
        try:
            if ttl<10:raise TimeoutError('Job already expired')
            with tempfile.TemporaryDirectory(prefix='model-',dir=self.runtime) as path, Heartbeat(self.factory):
                work=Path(path);messages,images=normalized_messages({'model':model,'messages':job['messages']},work)
                backend=self.backend_factory(model,min(105,ttl-8))
                reply=backend.reply(thread_id=None,instructions=INSTRUCTIONS,text=json.dumps({'messages':messages},ensure_ascii=False),images=images,work=work,logs=work/'private-logs')
                action=rsa_auth.parse(reply.text.encode('utf8'))
                if not isinstance(action,dict) or len(rsa_auth.json_bytes(action))>32768:raise ValueError('Invalid model output')
                payload['action']=action
                usage=reply.usage
                payload['usage']={'prompt_tokens':usage.get('prompt_tokens',usage.get('input_tokens',0)),'completion_tokens':usage.get('completion_tokens',usage.get('output_tokens',0))}
                payload['usage']={key:value for key,value in payload['usage'].items() if type(value) is int and 0<=value<=1000000000}
                payload['usage']['total_tokens']=sum(payload['usage'].values())
        except BackendError:payload['error_code']='codex_unavailable'
        except TimeoutError:payload['error_code']='bot_job_expired'
        except (ValueError,TypeError):payload['error_code']='bot_invalid_model_output'
        pending['result']=payload;self.save(pending)
        emit('model_completed',job_id=job['job_id'],ok=payload['error_code'] is None,elapsed_ms=round((time.monotonic()-started)*1000))
        self.submit_pending(client)

    def once(self):
        client=self.factory()
        if self.submit_pending(client):return 'recovered'
        value=client.request('POST','/v2/agent/bot/next',{})
        if not isinstance(value,dict) or 'job' not in value:raise ValueError('Invalid Bot queue response')
        if value['job'] is None:return 'idle'
        self.process(client,value['job'],value['server_time_ms']);return 'processed'


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--state-dir',type=Path,required=True);p.add_argument('--codex',default='codex');p.add_argument('--direct',action='store_true');p.add_argument('--ca-file',type=Path);p.add_argument('--once',action='store_true')
    args=p.parse_args();runner=Runner(args.state_dir,args.codex,args.direct,args.ca_file)
    if not runner.authenticated():emit('not_ready',code='codex_login_required');return 1
    with rsa_auth.state_lock(runner.runtime):
        ready=False;last_check=time.monotonic()
        while True:
            try:
                if time.monotonic()-last_check>30:
                    if not runner.authenticated():emit('not_ready',code='codex_login_required');return 1
                    last_check=time.monotonic()
                if not ready:
                    profile=runner.factory().profile();emit('ready',identity_id=profile['identity_id'],cli_logged_in=True);ready=True
                outcome=runner.once()
                if args.once:emit(outcome);return 0
                if outcome=='idle':time.sleep(1)
            except RelayError as error:
                emit('connection_error',code=safe_code(error))
                if error.status in {401,403}:return 1
                if args.once:return 1
                time.sleep(3)

if __name__=='__main__':
    try:raise SystemExit(main())
    except KeyboardInterrupt:emit('stopped');raise SystemExit(130)
    except Exception:emit('stopped',code='bot_runtime_failed');raise SystemExit(1)
