"""One-shot, RSA-identity-bound model work. No CLI credentials or phone tools."""
from __future__ import annotations
import asyncio
import contextlib
from pathlib import Path
import re
import secrets
import time
import uuid

from psycopg.types.json import Jsonb

from .auth_v2 import TrustedCredential
from .core import canonical,exact,fail,now_ms,sha,uuid_text
from .db import one,many


class ModelJobs:
    def __init__(self,relay,config):self.relay,self.db,self.config=relay,relay.db,config

    def migrate(self):
        with self.db.connect() as c:c.execute(Path(__file__).with_name('model_jobs.sql').read_text())

    def _actor(self,c,credential):
        if not isinstance(credential,TrustedCredential):fail(401,'unauthenticated','An external RSA Bot identity is required')
        actor=self.db._auth(c,credential,'agent')
        if one(c,'SELECT 1 FROM managed_agents WHERE identity_id=%s',(actor['identity_id'],)):fail(403,'forbidden','Managed phone principals cannot act as external Bots')
        return actor

    def validate_bot(self,c,identity,account,device,packages,requires_screen=False):
        actor=self._actor(c,TrustedCredential(identity))
        if actor['account_id']!=account:fail(403,'forbidden','Bot identity belongs to another owner')
        phone,grant=self.db._grant(c,actor,device,'events.read')
        if not set(packages)<=set(phone['allowed_packages'])&set(grant['packages']):fail(403,'forbidden','Bot application permissions do not cover this task')
        if requires_screen and ('screen.read' not in phone['capabilities'] or 'screen.read' not in grant['capabilities']):fail(403,'forbidden','Bot requires permission to read this phone screen')
        return actor

    def _valid(self,c,job):
        agent=one(c,'SELECT * FROM managed_agents WHERE agent_id=%s',(job['agent_id'],))
        run=one(c,'SELECT state FROM managed_agent_runs WHERE run_id=%s',(job['run_id'],))
        if not agent or not agent['enabled'] or agent['updated_at_ms']!=job['config_version'] or not run or run['state']!='running':fail(409,'model_job_cancelled','The managed task is no longer active')
        if agent['model'].get('transport','http')!='relay' or agent['model'].get('bot_identity_id')!=job['bot_identity_id']:fail(409,'model_job_cancelled','Bot binding changed')
        self.db._auth(c,TrustedCredential(agent['identity_id']),'agent')
        phone,grant=self.db._grant(c,self.db._auth(c,TrustedCredential(agent['identity_id']),'agent'),job['device_id'],'events.read')
        if not set(job['packages'])<=set(phone['allowed_packages'])&set(grant['packages']):fail(403,'forbidden','Managed application permissions changed')
        if job['requires_screen'] and ('screen.read' not in phone['capabilities'] or 'screen.read' not in grant['capabilities']):fail(403,'forbidden','Managed screen permission changed')
        return self.validate_bot(c,job['bot_identity_id'],job['account_id'],job['device_id'],job['packages'],job['requires_screen'])

    def _reap(self,c):
        c.execute("UPDATE relay_model_jobs j SET status=CASE WHEN j.expires_at_ms<=%s THEN 'expired' ELSE 'cancelled' END,messages=NULL,action=NULL WHERE j.status IN ('queued','claimed') AND (j.expires_at_ms<=%s OR NOT EXISTS(SELECT 1 FROM managed_agents a JOIN managed_agent_runs r ON r.run_id=j.run_id WHERE a.agent_id=j.agent_id AND a.enabled=true AND a.updated_at_ms=j.config_version AND r.state='running'))",(now_ms(),now_ms()))

    def next(self,credential,body=None):
        exact({} if body is None else body,set())
        with self.db.connect() as c:
            actor=self._actor(c,credential);self._reap(c)
            c.execute('INSERT INTO relay_bot_heartbeats(identity_id,last_seen_at_ms) VALUES(%s,%s) ON CONFLICT(identity_id) DO UPDATE SET last_seen_at_ms=excluded.last_seen_at_ms',(actor['identity_id'],now_ms()))
            rows=many(c,"SELECT * FROM relay_model_jobs WHERE bot_identity_id=%s AND status='queued' AND expires_at_ms>%s ORDER BY created_at_ms,job_id LIMIT 8 FOR UPDATE SKIP LOCKED",(actor['identity_id'],now_ms()))
            for job in rows:
                try:self._valid(c,job)
                except Exception as error:
                    from .core import RelayError
                    if not isinstance(error,RelayError):raise
                    c.execute("UPDATE relay_model_jobs SET status='cancelled',messages=NULL,action=NULL WHERE job_id=%s",(job['job_id'],));continue
                token=secrets.token_urlsafe(32)
                c.execute("UPDATE relay_model_jobs SET status='claimed',claimed_at_ms=%s,claim_hash=%s WHERE job_id=%s",(now_ms(),sha(token),job['job_id']))
                return {'job':{'job_id':job['job_id'],'messages':job['messages'],'model':job['model'],'expires_at_ms':job['expires_at_ms'],'claim_token':token},'server_time_ms':now_ms()}
            return {'job':None,'server_time_ms':now_ms()}

    def result(self,credential,job_id,body):
        uuid_text(job_id);exact(body,{'claim_token','action','usage','error_code'})
        if not isinstance(body['claim_token'],str) or len(body['claim_token'])>200 or not isinstance(body['action'],dict) or not isinstance(body['usage'],dict):fail(422,'invalid_request','Invalid model result')
        error=body['error_code']
        if error is not None and (not isinstance(error,str) or not re.fullmatch('[a-z0-9_]{1,64}',error)):fail(422,'invalid_request','Invalid model failure code')
        if len(canonical(body).encode())>65536:fail(422,'invalid_request','Model result exceeds size limit')
        usage={key:value for key,value in body['usage'].items() if key in {'prompt_tokens','completion_tokens','total_tokens'} and type(value) is int and 0<=value<=1000000000}
        digest=sha(canonical(body))
        with self.db.connect() as c:
            actor=self._actor(c,credential)
            job=one(c,'SELECT * FROM relay_model_jobs WHERE job_id=%s FOR UPDATE',(job_id,))
            if not job or job['bot_identity_id']!=actor['identity_id']:fail(404,'not_found','Model job not found')
            if not job['claim_hash'] or not secrets.compare_digest(job['claim_hash'],sha(body['claim_token'])):fail(403,'forbidden','Model claim does not match')
            if job['expires_at_ms']<=now_ms():fail(409,'model_job_expired','Model result arrived too late')
            # An already accepted exact retry never runs a phone primitive again.
            if job['result_hash']:
                if job['result_hash']!=digest:fail(409,'model_result_conflict','Model result changed on retry')
                agent=one(c,'SELECT * FROM managed_agents WHERE agent_id=%s',(job['agent_id'],))
                if not agent or not agent['enabled'] or agent['updated_at_ms']!=job['config_version']:fail(409,'model_job_cancelled','Managed configuration changed')
                self.validate_bot(c,job['bot_identity_id'],job['account_id'],job['device_id'],job['packages'],job['requires_screen'])
                return {'accepted':True}
            if job['status']!='claimed':fail(409,'model_job_cancelled','Model job is not claimed')
            self._valid(c,job)
            c.execute("UPDATE relay_model_jobs SET status=%s,result_hash=%s,action=%s,usage=%s,error_code=%s,messages=NULL WHERE job_id=%s",('failed' if error else 'completed',digest,Jsonb(body['action']),Jsonb(usage),error,job_id))
            return {'accepted':True}

    def status(self,credential):
        with self.db.connect() as c:
            actor=self._actor(c,credential);self._reap(c)
            c.execute('INSERT INTO relay_bot_heartbeats(identity_id,last_seen_at_ms) VALUES(%s,%s) ON CONFLICT(identity_id) DO UPDATE SET last_seen_at_ms=excluded.last_seen_at_ms',(actor['identity_id'],now_ms()))
            heartbeat=one(c,'SELECT last_seen_at_ms FROM relay_bot_heartbeats WHERE identity_id=%s',(actor['identity_id'],))
            counts=one(c,"SELECT count(*) FILTER(WHERE status='queued') AS queued,count(*) FILTER(WHERE status='claimed') AS claimed FROM relay_model_jobs WHERE bot_identity_id=%s",(actor['identity_id'],))
            at=heartbeat['last_seen_at_ms'] if heartbeat else None
            return {'identity_id':actor['identity_id'],'online':bool(at and at>now_ms()-15000),'last_seen_at_ms':at,**counts}

    def profiles(self,c,account):
        identities=many(c,"SELECT i.identity_id,i.name,i.principal_id,h.last_seen_at_ms FROM product_identities i JOIN principals p USING(principal_id) LEFT JOIN relay_bot_heartbeats h USING(identity_id) WHERE i.account_id=%s AND i.role='agent' AND i.revoked=false AND p.disabled=false AND NOT EXISTS(SELECT 1 FROM managed_agents a WHERE a.identity_id=i.identity_id)",(account,))
        return [{'identity_id':row['identity_id'],'name':row['name'],'online':bool(row['last_seen_at_ms'] and row['last_seen_at_ms']>now_ms()-15000),'last_seen_at_ms':row['last_seen_at_ms'],'grants':many(c,'SELECT g.device_id,g.packages,g.capabilities FROM grants g JOIN devices d USING(device_id) WHERE g.principal_id=%s AND g.revoked=false AND g.expires_at_ms>%s',(row['principal_id'],now_ms()))} for row in identities]

    def enqueue(self,row,run_id,messages):
        raw=canonical(messages)
        if len(raw.encode())>6000000:fail(422,'model_context_too_large','Bot model context exceeds its bound')
        # observations and image payloads both require screen.read, even if a
        # subsequent round omitted the original screenshot bytes.
        requires_screen='screen.read' in row['capabilities']
        identity=str(uuid.uuid4());now=now_ms();timeout=min(120000,max(1000,int(self.config.get('managed_model_timeout_seconds',120)*1000)))
        job={'agent_id':row['agent_id'],'run_id':run_id,'config_version':row['updated_at_ms'],'bot_identity_id':row['model']['bot_identity_id'],'device_id':row['device_id'],'account_id':row['account_id'],'packages':row['packages'],'requires_screen':requires_screen}
        with self.db.connect() as c:
            self._reap(c);self._valid(c,job)
            c.execute('INSERT INTO relay_model_jobs(job_id,account_id,agent_id,run_id,config_version,bot_identity_id,device_id,packages,requires_screen,model,messages,created_at_ms,expires_at_ms) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)',(identity,row['account_id'],row['agent_id'],run_id,row['updated_at_ms'],job['bot_identity_id'],row['device_id'],row['packages'],requires_screen,row['model']['model'],Jsonb(messages),now,now+timeout))
        return identity,timeout

    def poll(self,identity):
        with self.db.connect() as c:
            self._reap(c)
            return one(c,'SELECT status,action,usage,error_code FROM relay_model_jobs WHERE job_id=%s',(identity,))

    def cancel(self,identity):
        with self.db.connect() as c:c.execute("UPDATE relay_model_jobs SET status=CASE WHEN status IN ('queued','claimed') THEN 'cancelled' ELSE status END,messages=NULL,action=NULL WHERE job_id=%s",(identity,))

    async def request(self,manager,row,run_id,messages):
        from .agent_worker import WorkerError
        identity,timeout=await asyncio.to_thread(self.enqueue,row,run_id,messages)
        try:
            await asyncio.to_thread(manager.stage,run_id,'waiting_bot')
            deadline=time.monotonic()+timeout/1000+1
            while time.monotonic()<deadline:
                await asyncio.to_thread(manager.live,row['agent_id'])
                result=await asyncio.to_thread(self.poll,identity)
                if result['status']=='completed':return result['action'],result['usage'] or {}
                if result['status']=='failed':raise WorkerError(result['error_code'] or 'bot_model_failed')
                if result['status']=='expired':raise WorkerError('bot_model_timeout')
                if result['status']=='cancelled':raise WorkerError('bot_model_cancelled')
                await asyncio.sleep(.25)
            raise WorkerError('bot_model_timeout')
        finally:
            with contextlib.suppress(Exception):await asyncio.to_thread(self.cancel,identity)
