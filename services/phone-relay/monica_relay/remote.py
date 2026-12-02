"""Owner initiated live JPEG viewing; input uses the normal guarded command path.

Frames are bounded, ephemeral, RSA-verified on the device channel, and never
written to the screenshot archive. A browser owns a short exclusive lease.
"""
from __future__ import annotations
import asyncio
import base64
import contextlib
import hashlib
import uuid
from dataclasses import dataclass, field

from .auth_v2 import OwnerCredential
from .core import CAPABILITIES, TERMINAL, RelayError, canonical, exact, fail, now_ms, uuid_text, validate_command
from .db import one, audit


@dataclass
class Screen:
    identity: str
    user_id: str
    account: str
    device: str
    actor: object
    lease: dict
    generation: int
    session_hash: str = ''
    stream_id: str = field(default_factory=lambda:str(uuid.uuid4()))
    status: str = "starting"
    code: str | None = None
    frame: dict | None = None
    jpeg: bytes = b""
    frame_received_ms: int = 0
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class RemoteScreens:
    def __init__(self, relay):
        self.relay,self.db=relay,relay.db
        self.sessions={}

    def owner_grant(self,user,device,target):
        with self.db.connect() as c:
            d=one(c,"SELECT * FROM devices WHERE device_id=%s AND account_id=%s FOR UPDATE",(device,user['account_id']))
            if not d:fail(404,'not_found','Phone not found')
            if type(d['permissions'].get('screen_stream')) is not bool:fail(422,'unsupported','Update the phone executor before using live screen control')
            if target not in d['allowed_packages']:fail(403,'forbidden','Application is outside phone policy')
            if one(c,"SELECT 1 FROM leases WHERE device_id=%s AND closed=false AND expires_at_ms>%s",(device,now_ms())):
                fail(409,'lease_conflict','Phone is already controlled; release its current session first')
            if not {'screen.read','ui.control'}<=set(d['capabilities']):fail(403,'forbidden','Phone does not allow remote control')
            c.execute("INSERT INTO grants(principal_id,device_id,packages,capabilities,expires_at_ms) VALUES(%s,%s,%s,%s,%s) ON CONFLICT(principal_id,device_id) DO UPDATE SET packages=excluded.packages,capabilities=excluded.capabilities,expires_at_ms=excluded.expires_at_ms,revoked=false",(user['principal_id'],device,d['allowed_packages'],sorted(CAPABILITIES & set(d['capabilities'])),253402300799000))
            audit(c,'remote_control_requested',account=user['account_id'],principal=user['principal_id'],device=device,detail={'target_package':target})
            return d

    async def start(self,user,device,body):
        exact(body,{'target_package'})
        target=body['target_package']
        if not isinstance(target,str):fail(422,'invalid_request','Choose an application')
        await self.sweep()
        if len(self.sessions)>=64 or sum(s.account==user['account_id'] for s in self.sessions.values())>=4:
            fail(429,'rate_limited','Too many live sessions')
        d=await self.relay.call(self.owner_grant,user,device,target)
        actor=OwnerCredential(user['principal_id'])
        lease=await self.relay.call(self.db.acquire,actor,device,{'job_id':'console-remote','target_package':target,'ttl_ms':60000})
        s=Screen(str(uuid.uuid4()),user['user_id'],user['account_id'],device,actor,lease,d['generation'],session_hash=user['session_hash'])
        self.sessions[s.identity]=s
        try:
            if d['permissions'].get('foreground_package')!=target:
                opened=await self.command(s,'app.open',{'package':target})
                if opened['execution_status']!='executed':fail(409,'wrong_foreground','Could not open the selected application')
            # Establish the same native Dispatcher lease used by regular controls.
            captured=await self.command(s,'capture',{})
            if captured['execution_status']!='executed':fail(409,'effect_unknown','Initial phone capture did not complete')
            await self.send_start(s)
            return self.shape(s)
        except BaseException:
            await self.close(s,'Remote initialization failed')
            raise

    async def command(self,s,name,parameters,preconditions=None,identity=None):
        now=now_ms()
        payload={'protocol':'monica.executor.v1','command_id':identity or str(uuid.uuid4()),'device_id':s.device,'session_id':s.lease['session_id'],'issued_at_ms':now,'expires_at_ms':min(now+25000,s.lease['expires_at_ms']),'name':name,'parameters':parameters,'preconditions':preconditions or {}}
        value=await self.relay.call(self.db.submit,s.actor,s.device,payload)
        until=asyncio.get_running_loop().time()+27
        while value['execution_status'] not in TERMINAL and asyncio.get_running_loop().time()<until:
            await asyncio.sleep(.15)
            value=await self.relay.call(self.db.get_command,s.actor,s.device,payload['command_id'])
        return value

    async def send_start(self,s):
        peer=self.relay.peers.get(s.device)
        if not peer or peer.generation!=s.generation:fail(503,'device_offline','Phone connection changed')
        await peer.send({'type':'screen_start','protocol':'monica.executor.v1','stream_id':s.stream_id,'session_id':s.lease['session_id'],'fence':s.lease['fence'],'expires_at_ms':s.lease['expires_at_ms'],'max_width':720,'fps':8,'quality':65,'target_package':s.lease['target_package']})

    def shape(self,s):
        return {'session_id':s.identity,'stream_id':s.stream_id,'device_id':s.device,'target_package':s.lease['target_package'],'expires_at_ms':s.lease['expires_at_ms'],'lease':s.lease,'stream_status':s.status,'code':s.code,'frame':s.frame}

    async def get(self,user,identity):
        s=self.sessions.get(identity)
        if not s or s.user_id!=user['user_id'] or s.account!=user['account_id']:fail(404,'not_found','Remote session not found')
        try:
            await self.relay.call(self.live,s)
        except RelayError:
            await self.close(s,'Remote authorization ended')
            raise
        return s

    def live(self,s):
        if now_ms()>=s.lease['expires_at_ms']:fail(409,'stale_fence','Remote session expired')
        with self.db.connect() as c:
            if s.session_hash and not one(c,'SELECT 1 FROM console_sessions WHERE session_hash=%s AND user_id=%s AND revoked=false AND expires_at_ms>%s',(s.session_hash,s.user_id,now_ms())):fail(401,'unauthenticated','Owner login ended')
            a=self.db._auth(c,s.actor,'agent');d,g=self.db._grant(c,a,s.device,'ui.control')
            lease=self.db._lease(c,a,s.device,s.lease['session_id'])
            if d['control_paused'] or d['permissions'].get('control_paused'):fail(409,'control_paused','Phone control is paused')
            if not d['online'] or d['generation']!=s.generation or d['last_seen_ms']<now_ms()-75000:fail(503,'device_offline','Phone disconnected')
            if lease['policy_version']!=d['policy_version'] or lease['target_package'] not in set(g['packages']) & set(d['allowed_packages']):fail(403,'forbidden','Phone permission changed')
        return True

    async def renew(self,s):
        async with s.lock:
            s.lease=await self.relay.call(self.db.renew,s.actor,s.device,s.lease['lease_id'],{'ttl_ms':60000})
            peer=self.relay.peers.get(s.device)
            if not peer or peer.generation!=s.generation:fail(503,'device_offline','Phone connection changed')
            await peer.send({'type':'lease_updated','protocol':'monica.executor.v1','lease':s.lease})
            if s.status=='permission_required':
                caps=await self.relay.call(self.db.capabilities,s.actor,s.device)
                if caps['permissions'].get('screen_stream') is not True:
                    # The user must visit Monica/system consent, temporarily
                    # leaving the target app. Do not restart a stream (and fail
                    # its foreground guard) until that consent actually exists.
                    return self.shape(s)
                if caps['permissions'].get('screen_stream') is True:
                    if caps['permissions'].get('foreground_package')!=s.lease['target_package']:
                        opened=await self.command(s,'app.open',{'package':s.lease['target_package']})
                        if opened['execution_status']!='executed':fail(409,'wrong_foreground','Return to the selected application')
                    captured=await self.command(s,'capture',{})
                    if captured['execution_status']!='executed':fail(409,'effect_unknown','Phone capture after consent did not complete')
                    s.status='starting';s.code=None
            await self.send_start(s)
        return self.shape(s)

    async def close(self,s,reason='Browser released control'):
        if self.sessions.pop(s.identity,None) is None:return
        peer=self.relay.peers.get(s.device)
        if peer and peer.generation==s.generation:
            with contextlib.suppress(Exception):await peer.send({'type':'screen_stop','stream_id':s.stream_id})
        with contextlib.suppress(Exception):await self.relay.call(self.db.release,s.actor,s.device,s.lease['lease_id'])
        s.jpeg=b'';s.frame=None
        def record():
            with self.db.connect() as c:audit(c,'remote_control_closed',account=s.account,principal=s.actor.principal_id,device=s.device,detail={'session_id':s.identity,'reason':reason})
        await self.relay.call(record)

    async def sweep(self):
        for s in list(self.sessions.values()):
            try:await self.relay.call(self.live,s)
            except RelayError:await self.close(s,'Lease expired or permission changed')

    async def receive(self,peer,value):
        matches=[s for s in self.sessions.values() if s.stream_id==value.get('stream_id') and s.device==peer.device and s.generation==peer.generation]
        if not matches:return # Late frames from a stopped stream are discarded.
        s=matches[0]
        # Check the live DB lease/policy even when no browser fetches frames.
        try:await self.relay.call(self.live,s)
        except RelayError:
            await self.close(s,'Stream permission ended');return
        if value['type']=='screen_status':
            if value.get('status') not in {'ready','permission_required','stopped','failed'}:fail(422,'invalid_request','Invalid stream status')
            s.status=value['status'];s.code=value.get('code') if isinstance(value.get('code'),str) and len(value['code'])<80 else None
            if s.status!='ready':s.jpeg=b'';s.frame=None
            return
        seq=value.get('seq');at=value.get('captured_at_ms')
        if type(seq) is not int or seq<0 or (s.frame and seq<=s.frame['seq']):return
        if type(at) is not int or not now_ms()-5000<=at<=now_ms()+2000:return
        if value.get('format')!='jpeg' or value.get('package')!=s.lease['target_package']:return
        dims={key:value.get(key) for key in ['width','height','source_width','source_height']}
        if any(type(v) is not int or not 1<=v<=8192 for v in dims.values()) or dims['width']*dims['height']>2073600:fail(422,'invalid_request','Invalid frame dimensions')
        if type(value.get('rotation',0)) is not int or value.get('rotation',0) not in {0,1,2,3,90,180,270}:fail(422,'invalid_request','Invalid frame rotation')
        data=value.get('data_b64')
        if not isinstance(data,str) or len(data)>900000:fail(422,'invalid_request','Frame too large')
        try:jpeg=base64.b64decode(data,validate=True)
        except ValueError:fail(422,'invalid_request','Invalid frame encoding')
        if not jpeg.startswith(b'\xff\xd8') or not jpeg.endswith(b'\xff\xd9'):fail(422,'invalid_request','Invalid JPEG')
        s.frame={'seq':seq,'captured_at_ms':at,**dims,'rotation':value.get('rotation',0)}
        s.jpeg=jpeg;s.frame_received_ms=now_ms();s.status='ready';s.code=None

    def reserve_input(self,s,body):
        digest=hashlib.sha256(canonical(body).encode()).hexdigest()
        with self.db.connect() as c:
            row=one(c,"INSERT INTO remote_inputs(input_id,account_id,user_id,session_id,device_id,body_sha256,created_at_ms) VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING *",(body['input_id'],s.account,s.user_id,s.identity,s.device,digest,now_ms()))
            if row:return None
            row=one(c,"SELECT * FROM remote_inputs WHERE input_id=%s",(body['input_id'],))
            if row['user_id']!=s.user_id or row['session_id']!=s.identity:fail(404,'not_found','Input request not found')
            if row['body_sha256']!=digest:fail(409,'command_conflict','Input ID was reused')
        # A duplicate is only a lookup. A crash between capture and submit cannot
        # accidentally replay the gesture.
        try:return self.db.get_command(s.actor,s.device,body['input_id'])
        except RelayError as error:
            if error.code!='not_found':raise
            fail(409,'effect_unknown','Input request already exists; inspect its original execution records')

    async def input(self,s,body):
        exact(body,{'input_id','name','parameters','frame_seq'});uuid_text(body['input_id'])
        if body['name'] not in {'tap','swipe','back','input_text'}:fail(422,'unsupported','Unsupported remote input')
        if type(body['frame_seq']) is not int:fail(422,'invalid_request','Displayed frame sequence required')
        # Validate all action fields before spending any phone work.
        now=now_ms();dummy={'protocol':'monica.executor.v1','command_id':body['input_id'],'device_id':s.device,'session_id':s.lease['session_id'],'issued_at_ms':now,'expires_at_ms':now+10000,'name':body['name'],'parameters':body['parameters'],'preconditions':{'frame_id':str(uuid.uuid4()),'frame_sha256':'0'*64,'foreground_package':s.lease['target_package'],'execution_epoch':1}}
        validate_command(dummy,s.device)
        async with s.lock:
            await self.relay.call(self.live,s)
            old=await self.relay.call(self.reserve_input,s,body)
            if old is not None:return old
            if not s.frame or s.status!='ready' or body['frame_seq']>s.frame['seq'] or s.frame['seq']-body['frame_seq']>16 or now_ms()-s.frame_received_ms>2000:
                fail(409,'frame_stale','Wait for a current phone frame before controlling')
            displayed_dimensions=(s.frame['source_width'],s.frame['source_height'])
            captured=await self.command(s,'capture',{})
            if captured['execution_status']!='executed':fail(409,'frame_unverified','Fresh capture was not verified; the input action was not submitted. Check the execution log before a new input.')
            frame=captured['result']['frame']
            if (frame['width'],frame['height'])!=displayed_dimensions:
                fail(409,'page_changed','Screen orientation changed; use a new displayed frame')
            pre={'frame_id':frame['frame_id'],'frame_sha256':frame['sha256'],'foreground_package':frame['package'],'execution_epoch':captured['result']['execution_epoch']}
            # Commands persist before Android dispatch. No action POST retries.
            return await self.command(s,body['name'],body['parameters'],pre,body['input_id'])
