"""Owner-managed persistent cloud workers. No owner credential is used for phone work."""
from __future__ import annotations
import asyncio
import base64
import contextlib
import json
import os
from pathlib import Path
import secrets
import uuid

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from psycopg.types.json import Jsonb

from .auth_v2 import ProductKeys,TrustedCredential,fingerprint,pem
from .core import CAPABILITIES,RelayError,canonical,exact,fail,now_ms,sha
from .db import one,many
from .product_db import FOREVER

CONTEXT_TTL_MS=24*60*60*1000
CONTEXT_TURNS=8
CONTEXT_CHARS=12000
CONTEXT_SESSIONS=128


class ManagedAgents:
    def __init__(self,relay,config):
        if not relay.product:raise ValueError("Managed Agents require product authentication")
        self.relay,self.db,self.config=relay,relay.db,config
        self.directory=Path(config.get("managed_agent_private_dir",Path(config["product_private_dir"])/"managed-agents"))
        self.directory.mkdir(parents=True,exist_ok=True);os.chmod(self.directory,0o700)
        path=self.directory/"model-secrets.key"
        if not path.exists():
            descriptor=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
            with os.fdopen(descriptor,"wb") as stream:stream.write(secrets.token_bytes(32))
        self.secret_key=path.read_bytes()
        if len(self.secret_key)!=32:raise ValueError("Invalid managed secret key")
        self.task=None;self.jobs={};self.stopping=False;self.leader=None;self.last_heartbeat=0;self.scheduled={};self.last_error=None

    def migrate(self):
        with self.db.connect() as c:c.execute(Path(__file__).with_name("managed_agents.sql").read_text())
        self.model_jobs().migrate()

    def model_jobs(self):
        from .model_jobs import ModelJobs
        return getattr(self.relay,'model_jobs',None) or ModelJobs(self.relay,self.config)

    def _bot_policy(self,c,row):
        if row['model'].get('transport')=='relay' and row['model'].get('bot_identity_id'):
            self.model_jobs().validate_bot(c,row['model']['bot_identity_id'],row['account_id'],row['device_id'],row['packages'],'screen.read' in row['capabilities'])

    def _encrypt(self,identity,value):
        nonce=secrets.token_bytes(12)
        return base64.b64encode(nonce+AESGCM(self.secret_key).encrypt(nonce,value.encode(),identity.encode())).decode()

    def _secret(self,row):
        if not row.get("model_secret"):return ""
        try:
            raw=base64.b64decode(row["model_secret"],validate=True)
            return AESGCM(self.secret_key).decrypt(raw[:12],raw[12:],row["agent_id"].encode()).decode()
        except Exception:fail(503,"model_secret_unavailable","Managed model credential is unavailable")

    def _model_ready(self,row):
        from .agent_worker import model_configured
        return model_configured(row["model"],bool(row.get("model_secret")))

    def _public(self,row):
        return {key:row[key] for key in ("agent_id","identity_id","name","role_prompt","device_id","packages","capabilities","allow_reply","trigger","enabled","enabled_at_ms","created_at_ms","updated_at_ms")} | {
            "model":{**row["model"],"api_key_configured":bool(row.get("model_secret"))},"model_configured":self._model_ready(row),
            "worker_state":"running" if self.task and not self.task.done() and self.leader else "standby" if self.task and not self.task.done() else "stopped",
            "last_run":row.get("last_run"),"last_error":(row.get("last_run") or {}).get("reason_code") if (row.get("last_run") or {}).get("state") in {"failed","unknown"} else None,'bot_status':row.get('bot_status')}

    def list(self,user):
        with self.db.connect() as c:
            rows=many(c,"SELECT * FROM managed_agents WHERE account_id=%s ORDER BY created_at_ms DESC",(user["account_id"],))
            for row in rows:
                row["last_run"]=one(c,"SELECT run_id,state,reason_code,started_at_ms,finished_at_ms,elapsed_ms,feedback FROM managed_agent_runs WHERE agent_id=%s ORDER BY started_at_ms DESC LIMIT 1",(row["agent_id"],))
                if row['model'].get('transport')=='relay':
                    heartbeat=one(c,'SELECT last_seen_at_ms FROM relay_bot_heartbeats WHERE identity_id=%s',(row['model'].get('bot_identity_id',''),))
                    at=heartbeat['last_seen_at_ms'] if heartbeat else None
                    row['bot_status']={'online':bool(at and at>now_ms()-15000),'last_seen_at_ms':at}
            activity=many(c,"SELECT e.device_id,e.raw->>'package' AS package,max(e.received_at_ms) AS last_notification_at_ms,count(*) AS count FROM device_events e JOIN devices d USING(device_id) WHERE d.account_id=%s AND e.raw->>'event'='notification_posted' AND (e.raw->>'package')=ANY(d.allowed_packages) GROUP BY e.device_id,e.raw->>'package'",(user["account_id"],))
            return {"agents":[self._public(row) for row in rows],"worker":{"running":bool(self.task and not self.task.done()),"leader":self.leader is not None,"last_heartbeat_ms":self.last_heartbeat or None,"last_error_code":self.last_error},"notification_activity":activity,'bots':self.model_jobs().profiles(c,user['account_id'])}

    def save(self,user,body,agent_id=None):
        from .agent_worker import validate_model
        exact(body,{"name","role_prompt","device_id","packages","capabilities","allow_reply","trigger","model"})
        if not isinstance(body["name"],str) or not 1<=len(body["name"].strip())<=100 or not isinstance(body["role_prompt"],str) or not 1<=len(body["role_prompt"])<=8000:
            fail(422,"invalid_request","Agent name and role instructions are required")
        from .core import PACKAGE
        if not isinstance(body["device_id"],str) or not isinstance(body["packages"],list) or not body["packages"] or any(not isinstance(package,str) or not PACKAGE.fullmatch(package) or package=="com.monica.agent" for package in body["packages"]):
            fail(422,"invalid_grant","Select allowed applications outside Monica itself")
        caps=body["capabilities"]
        if not isinstance(caps,list) or any(not isinstance(x,str) for x in caps) or not set(caps)<={"device.read","events.read","screen.read","ui.control"} or not {"device.read","events.read"}<=set(caps) or ("ui.control" in caps and "screen.read" not in caps):
            fail(422,"invalid_grant","Notification read permissions are required; UI control also requires screen read")
        if type(body["allow_reply"]) is not bool or (body["allow_reply"] and (not {"ui.control","screen.read"}<=set(caps) or "com.tencent.mm" not in body["packages"])):fail(422,"invalid_grant","Native replies require the WeChat screen/control adapter")
        trigger=body["trigger"];exact(trigger,{"private_messages","group_mentions","assistant_name"})
        if any(type(trigger[key]) is not bool for key in ("private_messages","group_mentions")) or not isinstance(trigger["assistant_name"],str) or not 1<=len(trigger["assistant_name"].strip())<=80:
            fail(422,"invalid_request","Configure explicit notification triggers")
        model=validate_model(body["model"],self.config.get("model_trusted_private_hosts",[]))
        with self.db.connect() as c:
            previous=one(c,"SELECT device_id FROM managed_agents WHERE agent_id=%s AND account_id=%s",(agent_id,user["account_id"])) if agent_id else None
            # Every policy mutation locks devices first, in stable order.
            for device in sorted({body["device_id"]}|({previous["device_id"]} if previous else set())):
                one(c,"SELECT device_id FROM devices WHERE device_id=%s AND account_id=%s FOR UPDATE",(device,user["account_id"]))
            d=one(c,"SELECT * FROM devices WHERE device_id=%s AND account_id=%s FOR UPDATE",(body["device_id"],user["account_id"]))
            if not d:fail(404,"not_found","Phone not found")
            if not set(body["packages"])<=set(d["allowed_packages"]) or not set(caps)<=set(d["capabilities"]):fail(403,"forbidden","Agent permissions exceed the phone policy")
            self._bot_policy(c,{'model':model,'account_id':user['account_id'],'device_id':d['device_id'],'packages':body['packages'],'capabilities':caps})
            if agent_id:
                row=one(c,"SELECT * FROM managed_agents WHERE agent_id=%s AND account_id=%s FOR UPDATE",(agent_id,user["account_id"]))
                if not row:fail(404,"not_found","Managed Agent not found")
                if not previous or previous["device_id"]!=row["device_id"]:fail(409,"agent_config_changed","Managed Agent configuration changed")
                self.db._auth(c,TrustedCredential(row["identity_id"]),"agent")
                # Editing stops the old turn and grants. The owner explicitly enables
                # the new configuration; no in-flight turn inherits changed authority.
                self._disable(c,row)
                identity,principal=row["identity_id"],row["principal_id"]
            else:
                agent_id=str(uuid.uuid4());identity=str(uuid.uuid4());principal=str(uuid.uuid4())
                directory=self.directory/agent_id;directory.mkdir(mode=0o700)
                key=ProductKeys._load(directory/"signing-key.pem",True)
                c.execute("INSERT INTO principals(principal_id,account_id) VALUES(%s,%s)",(principal,user["account_id"]))
                c.execute("INSERT INTO product_identities(identity_id,account_id,role,name,public_key,key_fingerprint,install_id,principal_id,created_at_ms) VALUES(%s,%s,'agent',%s,%s,%s,%s,%s,%s)",(identity,user["account_id"],body["name"].strip(),pem(key.public_key()),fingerprint(key.public_key()),str(uuid.uuid4()),principal,now_ms()))
                row={"model_secret":None}
            api_key=body["model"].get("api_key","")
            if model.get('transport')=='relay' or api_key is None:secret=None
            elif api_key=="":secret=row.get("model_secret")
            else:
                if not isinstance(api_key,str) or len(api_key)>4096 or any(char in api_key for char in "\r\n"):fail(422,"invalid_request","Invalid model credential")
                secret=self._encrypt(agent_id,api_key)
            now=max(now_ms(),row.get('updated_at_ms',0)+1);packages=sorted(set(body["packages"]));caps=sorted(set(caps))
            if agent_id and "created_at_ms" in row:
                c.execute("UPDATE managed_agents SET name=%s,role_prompt=%s,device_id=%s,packages=%s,capabilities=%s,allow_reply=%s,trigger=%s,model=%s,model_secret=%s,enabled=false,updated_at_ms=%s WHERE agent_id=%s",(body["name"].strip(),body["role_prompt"],d["device_id"],packages,caps,body["allow_reply"],Jsonb(trigger),Jsonb(model),secret,now,agent_id))
            else:
                c.execute("INSERT INTO managed_agents(agent_id,account_id,identity_id,principal_id,name,role_prompt,device_id,packages,capabilities,allow_reply,trigger,model,model_secret,created_at_ms,updated_at_ms) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",(agent_id,user["account_id"],identity,principal,body["name"].strip(),body["role_prompt"],d["device_id"],packages,caps,body["allow_reply"],Jsonb(trigger),Jsonb(model),secret,now,now))
            c.execute("UPDATE product_identities SET name=%s WHERE identity_id=%s",(body["name"].strip(),identity))
            c.execute("UPDATE grants SET revoked=true WHERE principal_id=%s",(principal,))
            c.execute("INSERT INTO grants(principal_id,device_id,packages,capabilities,expires_at_ms,revoked) VALUES(%s,%s,%s,%s,%s,true) ON CONFLICT(principal_id,device_id) DO UPDATE SET packages=excluded.packages,capabilities=excluded.capabilities,expires_at_ms=excluded.expires_at_ms,revoked=true",(principal,d["device_id"],packages,caps,FOREVER))
            return self._public(one(c,"SELECT * FROM managed_agents WHERE agent_id=%s",(agent_id,)))

    def _disable(self,c,row):
        c.execute("UPDATE managed_agents SET enabled=false,updated_at_ms=%s WHERE agent_id=%s",(max(now_ms(),row['updated_at_ms']+1),row["agent_id"]))
        c.execute("UPDATE grants SET revoked=true WHERE principal_id=%s",(row["principal_id"],))
        for lease in many(c,"SELECT * FROM leases WHERE principal_id=%s AND closed=false FOR UPDATE",(row["principal_id"],)):
            self.db._close_lease(c,lease,"Managed Agent stopped or edited")
        c.execute("UPDATE relay_model_jobs SET status='cancelled',messages=NULL,action=NULL WHERE agent_id=%s AND status IN ('queued','claimed')",(row['agent_id'],))
        c.execute('DELETE FROM managed_agent_contexts WHERE agent_id=%s',(row['agent_id'],))

    def set_enabled(self,user,agent_id,enabled):
        if type(enabled) is not bool:fail(422,"invalid_request","Enabled must be a boolean")
        with self.db.connect() as c:
            row=one(c,"SELECT * FROM managed_agents WHERE agent_id=%s AND account_id=%s",(agent_id,user["account_id"]))
            if not row:fail(404,"not_found","Managed Agent not found")
            one(c,"SELECT device_id FROM devices WHERE device_id=%s FOR UPDATE",(row["device_id"],))
            old_device=row["device_id"]
            row=one(c,"SELECT * FROM managed_agents WHERE agent_id=%s AND account_id=%s FOR UPDATE",(agent_id,user["account_id"]))
            if row["device_id"]!=old_device:fail(409,"agent_config_changed","Managed Agent configuration changed")
            self.db._auth(c,TrustedCredential(row["identity_id"]),"agent")
            if not enabled:self._disable(c,row)
            elif not row["enabled"]:
                if not self._model_ready(row):fail(422,"model_not_configured","Configure a real model endpoint/model/credential before enabling")
                if row['model'].get('transport')!='relay':self._secret(row)  # fail closed if persisted credentials cannot be decrypted
                self._bot_policy(c,row)
                d=one(c,"SELECT * FROM devices WHERE device_id=%s",(row["device_id"],))
                if not set(row["packages"])<=set(d["allowed_packages"]) or not set(row["capabilities"])<=set(d["capabilities"]):fail(403,"forbidden","Phone policy changed")
                if "ui.control" in row["capabilities"] and one(c,"SELECT 1 FROM managed_agents WHERE device_id=%s AND enabled=true AND agent_id<>%s AND 'ui.control'=ANY(capabilities)",(row["device_id"],agent_id)):fail(409,"device_agent_conflict","Only one enabled controlling Agent can own a phone; read-only roles may share it")
                cursor=one(c,"SELECT COALESCE(max(cursor_id),0) AS n FROM device_events WHERE device_id=%s",(row["device_id"],))["n"]
                c.execute("UPDATE grants SET revoked=false WHERE principal_id=%s AND device_id=%s",(row["principal_id"],row["device_id"]))
                c.execute("UPDATE managed_agents SET enabled=true,enabled_at_ms=%s,cursor_id=%s,updated_at_ms=%s WHERE agent_id=%s",(now_ms(),cursor,max(now_ms(),row['updated_at_ms']+1),agent_id))
            return {"agent":self._public(one(c,"SELECT * FROM managed_agents WHERE agent_id=%s",(agent_id,)))}

    def runs(self,user,params):
        try:
            limit=max(1,min(int(params.get("limit",50)),100));before=int(params.get("before",FOREVER))
        except Exception:fail(422,"invalid_request","Invalid Agent run cursor")
        with self.db.connect() as c:
            rows=many(c,"SELECT r.*,a.name AS agent_name FROM managed_agent_runs r JOIN managed_agents a USING(agent_id) WHERE r.account_id=%s AND r.started_at_ms<%s AND (%s='' OR r.agent_id=%s) ORDER BY r.started_at_ms DESC,r.run_id DESC LIMIT %s",(user["account_id"],before,params.get("agent_id",""),params.get("agent_id",""),limit+1))
            more=len(rows)>limit;rows=rows[:limit]
            keys=("run_id","agent_id","agent_name","device_id","event_id","state","reason_code","started_at_ms","finished_at_ms","stages","usage","elapsed_ms","feedback","config_version","config_snapshot")
            return {"items":[{key:row[key] for key in keys} for row in rows],"next_cursor":str(rows[-1]["started_at_ms"]) if more else None}

    def stage(self,run_id,stage,**fields):
        allowed={"command_id","name","status","reason_code","elapsed_ms","prompt_tokens","completion_tokens","total_tokens","input_verified","chat_verified","reply_verified","action","context_turns","context_chars","identity_source","history_source","context_stored","app_backgrounded","perception_trustworthy","chat_title_present","visible_line_count"}
        value={"stage":stage,"at_ms":now_ms(),**{key:item for key,item in fields.items() if key in allowed}}
        with self.db.connect() as c:c.execute("UPDATE managed_agent_runs SET stages=stages||%s WHERE run_id=%s",(Jsonb([value]),run_id))

    def finish(self,run_id,state,reason=None,usage=None,feedback=None):
        with self.db.connect() as c:c.execute("UPDATE managed_agent_runs SET state=%s,reason_code=%s,usage=%s,finished_at_ms=%s,elapsed_ms=%s-started_at_ms,feedback=%s WHERE run_id=%s AND state='running'",(state,reason,Jsonb(usage or {}),now_ms(),now_ms(),Jsonb(feedback) if feedback else None,run_id))

    def _context_authority(self,c,row,message):
        current=one(c,'SELECT * FROM managed_agents WHERE agent_id=%s AND account_id=%s FOR UPDATE',(row['agent_id'],row['account_id']))
        if not current or not current['enabled'] or current['updated_at_ms']!=row['updated_at_ms'] or current['device_id']!=row['device_id']:fail(409,'agent_config_changed','Context belongs to another managed configuration')
        actor=self.db._auth(c,TrustedCredential(current['identity_id']),'agent')
        device,grant=self.db._grant(c,actor,current['device_id'],'events.read')
        if message['package'] not in set(current['packages'])&set(device['allowed_packages'])&set(grant['packages']) or not set(current['capabilities'])<=set(device['capabilities'])&set(grant['capabilities']):fail(403,'forbidden','Context is outside current phone permissions')
        self._bot_policy(c,current)

    @staticmethod
    def _context_id(row,message):
        return sha(canonical([row['account_id'],row['agent_id'],row['device_id'],message['package'],message['conversation_hash'],row['updated_at_ms']]))

    @staticmethod
    def _context_messages(turns):
        messages=[]
        for turn in turns:
            messages.extend([{'role':'user','content':canonical({'historical_notification_data':turn['user']})},{'role':'assistant','content':canonical({'action':'reply','text':turn['assistant']})}])
        return messages

    @staticmethod
    def _fresh_context_turns(turns):
        return [turn for turn in turns if isinstance(turn,dict) and type(turn.get('at_ms')) is int and turn['at_ms']>now_ms()-CONTEXT_TTL_MS]

    def context_load(self,row,message):
        with self.db.connect() as c:
            self._context_authority(c,row,message)
            c.execute('DELETE FROM managed_agent_contexts WHERE agent_id=%s AND expires_at_ms<=%s',(row['agent_id'],now_ms()))
            if not message.get('history_reusable'):return []
            record=one(c,'SELECT turns FROM managed_agent_contexts WHERE context_id=%s',(self._context_id(row,message),))
            if not record:return []
            turns=self._fresh_context_turns(record['turns'])
            if turns!=record['turns']:
                if turns:c.execute('UPDATE managed_agent_contexts SET turns=%s WHERE context_id=%s',(Jsonb(turns),self._context_id(row,message)))
                else:c.execute('DELETE FROM managed_agent_contexts WHERE context_id=%s',(self._context_id(row,message),))
            return self._context_messages(turns)

    def context_store(self,row,message,run_id):
        with self.db.connect() as c:
            self._context_authority(c,row,message)
            c.execute('DELETE FROM managed_agent_contexts WHERE agent_id=%s AND expires_at_ms<=%s',(row['agent_id'],now_ms()))
            if not message.get('history_reusable'):return {'context_stored':False,'reason_code':'identity_ambiguous','context_turns':0,'context_chars':0}
            if not row['allow_reply'] or 'ui.control' not in row['capabilities']:fail(409,'reply_not_verified','Read-only feedback cannot enter sent conversation memory')
            run=one(c,'SELECT * FROM managed_agent_runs WHERE run_id=%s AND agent_id=%s AND account_id=%s AND device_id=%s',(run_id,row['agent_id'],row['account_id'],row['device_id']))
            feedback=(run or {}).get('feedback') or {}
            if not run or run['config_version']!=row['updated_at_ms'] or run['message_hash']!=message['message_hash'] or run['state']!='completed' or run['reason_code']!='reply_verified' or feedback.get('source')!='model' or feedback.get('sent') is not True or feedback.get('verified') is not True or not isinstance(feedback.get('text'),str):
                fail(409,'reply_not_verified','Only verified sent replies can enter conversation memory')
            identity=self._context_id(row,message)
            prior=one(c,'SELECT turns FROM managed_agent_contexts WHERE context_id=%s FOR UPDATE',(identity,))
            turns=self._fresh_context_turns(prior['turns']) if prior else []
            if not any(turn['run_id']==run_id for turn in turns):turns.append({'run_id':run_id,'at_ms':now_ms(),'user':{'text':message['text'],'sender':message['sender'],'is_group':message['is_group']},'assistant':feedback['text']})
            while turns and (len(turns)>CONTEXT_TURNS or sum(len(item['content']) for item in self._context_messages(turns))>CONTEXT_CHARS):turns.pop(0)
            if not turns:
                c.execute('DELETE FROM managed_agent_contexts WHERE context_id=%s',(identity,))
                return {'context_stored':False,'reason_code':'context_turn_too_large','context_turns':0,'context_chars':0}
            now=now_ms()
            c.execute('INSERT INTO managed_agent_contexts(context_id,account_id,agent_id,device_id,package,conversation_hash,config_version,turns,updated_at_ms,expires_at_ms) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(context_id) DO UPDATE SET turns=excluded.turns,updated_at_ms=excluded.updated_at_ms,expires_at_ms=excluded.expires_at_ms',(identity,row['account_id'],row['agent_id'],row['device_id'],message['package'],message['conversation_hash'],row['updated_at_ms'],Jsonb(turns),now,now+CONTEXT_TTL_MS))
            c.execute('DELETE FROM managed_agent_contexts WHERE context_id IN (SELECT context_id FROM managed_agent_contexts WHERE agent_id=%s ORDER BY updated_at_ms DESC,context_id DESC OFFSET %s)',(row['agent_id'],CONTEXT_SESSIONS))
            return {'context_stored':True,'context_turns':len(turns),'context_chars':sum(len(item['content']) for item in self._context_messages(turns))}

    def live(self,agent_id):
        with self.db.connect() as c:
            row=one(c,"SELECT * FROM managed_agents WHERE agent_id=%s AND enabled=true",(agent_id,))
            if not row:fail(409,"agent_stopped","Managed Agent is stopped")
            actor=self.db._auth(c,TrustedCredential(row["identity_id"]),"agent")
            device,grant=self.db._grant(c,actor,row["device_id"],"events.read")
            if not set(row["packages"])<=set(device["allowed_packages"])&set(grant["packages"]):fail(403,"forbidden","Managed application policy changed")
            if not set(row["capabilities"])<=set(device["capabilities"])&set(grant["capabilities"]):fail(403,"forbidden","Managed capability policy changed")
            self._bot_policy(c,row)
            return row

    def claim(self,agent_id):
        from .agent_worker import notification_message
        with self.db.connect() as c:
            row=one(c,"SELECT * FROM managed_agents WHERE agent_id=%s AND enabled=true FOR UPDATE",(agent_id,))
            if not row:return None
            actor=self.db._auth(c,TrustedCredential(row["identity_id"]),"agent")
            device,grant=self.db._grant(c,actor,row["device_id"],"events.read")
            packages=sorted(set(row["packages"])&set(device["allowed_packages"])&set(grant["packages"]))
            events=many(c,"SELECT * FROM device_events WHERE device_id=%s AND cursor_id>%s ORDER BY cursor_id LIMIT 100",(row["device_id"],row["cursor_id"]))
            for event in events:
                c.execute("UPDATE managed_agents SET cursor_id=%s WHERE agent_id=%s",(event["cursor_id"],agent_id))
                message=notification_message(event["raw"],row["trigger"],row["enabled_at_ms"],packages)
                if not message:continue
                if one(c,"SELECT 1 FROM managed_agent_sent WHERE agent_id=%s AND conversation_hash=%s AND text_hash=%s AND sent_at_ms>%s",(agent_id,sha(message['conversation']),sha(message["text"]),now_ms()-300000)):continue
                identity=str(uuid.uuid4())
                # Freeze only allowlisted public configuration while the Agent row
                # is locked. Historical runs never reconstruct it from live policy.
                snapshot={key:row[key] for key in ("name","role_prompt","device_id","packages","capabilities","allow_reply","trigger")}
                snapshot["model"]={key:row["model"][key] for key in ("provider","base_url","model","api_style","allow_insecure_http","transport","bot_identity_id") if key in row["model"]}
                snapshot["model"]["api_key_configured"]=bool(row.get("model_secret"))
                inserted=one(c,"INSERT INTO managed_agent_runs(run_id,agent_id,account_id,device_id,event_id,event_cursor,message_hash,state,started_at_ms,config_version,config_snapshot) VALUES(%s,%s,%s,%s,%s,%s,%s,'running',%s,%s,%s) ON CONFLICT(agent_id,message_hash) DO NOTHING RETURNING run_id",(identity,agent_id,row["account_id"],row["device_id"],event["event_id"],event["cursor_id"],message["message_hash"],now_ms(),row["updated_at_ms"],Jsonb(snapshot)))
                if inserted:return row,{**message,"event_id":event["event_id"]},identity
            return None

    def start(self):
        if self.task and not self.task.done():return
        self.stopping=False;self.task=asyncio.create_task(self._serve())

    async def stop(self):
        self.stopping=True
        if self.task:self.task.cancel()
        for task in list(self.jobs.values()):task.cancel()
        await asyncio.gather(*(list(self.jobs.values())+([self.task] if self.task else [])),return_exceptions=True)
        if self.leader:
            with contextlib.suppress(Exception):await asyncio.to_thread(self.leader.close)
        self.leader=None

    def _lead(self):
        c=self.db.connect();c.autocommit=True
        try:
            if not one(c,"SELECT pg_try_advisory_lock(hashtextextended('monica-managed-worker:'||current_schema(),0)) AS ok")["ok"]:
                c.close();return None
            with self.db.connect() as tx:tx.execute("UPDATE managed_agent_runs SET state='unknown',reason_code='worker_restarted_no_replay',finished_at_ms=%s,elapsed_ms=%s-started_at_ms WHERE state='running'",(now_ms(),now_ms()))
            return c
        except Exception:
            c.close();raise

    async def _elect(self):
        election=asyncio.create_task(asyncio.to_thread(self._lead))
        try:return await asyncio.shield(election)
        except asyncio.CancelledError:
            # A background connector may acquire the PG session lock after stop.
            # Retrieve and close it instead of stranding an invisible leader.
            with contextlib.suppress(Exception):
                connection=await election
                if connection:await asyncio.to_thread(connection.close)
            raise

    async def _serve(self):
        from .agent_worker import AgentWorker
        try:
            while not self.stopping:
                try:
                    if self.leader is None:
                        self.leader=await self._elect()
                        if self.leader is None:await asyncio.sleep(2);continue
                    await asyncio.to_thread(self.leader.execute,"SELECT 1")
                    self.last_heartbeat=now_ms();self.last_error=None
                    for device,task in list(self.jobs.items()):
                        if task.done():
                            with contextlib.suppress(asyncio.CancelledError,Exception):task.result()
                            del self.jobs[device]
                    def pending():
                        with self.db.connect() as c:
                            self.model_jobs()._reap(c)
                            c.execute('DELETE FROM managed_agent_contexts WHERE expires_at_ms<=%s',(now_ms(),))
                            return many(c,"SELECT a.agent_id,a.device_id FROM managed_agents a JOIN product_identities i USING(identity_id) WHERE a.enabled=true AND i.revoked=false ORDER BY a.updated_at_ms,a.agent_id")
                    rows=await asyncio.to_thread(pending);grouped={}
                    for row in rows:grouped.setdefault(row["device_id"],[]).append(row["agent_id"])
                    for device,agents in grouped.items():
                        if device not in self.jobs:
                            previous=self.scheduled.get(device)
                            index=(agents.index(previous)+1)%len(agents) if previous in agents else 0
                            self.scheduled[device]=agents[index]
                            self.jobs[device]=asyncio.create_task(AgentWorker(self).once(agents[index]))
                    await asyncio.sleep(.5)
                except asyncio.CancelledError:raise
                except Exception:
                    self.last_error="worker_storage_unavailable"
                    # Cancel and settle the old generation before reacquiring leadership.
                    for task in self.jobs.values():task.cancel()
                    await asyncio.gather(*self.jobs.values(),return_exceptions=True);self.jobs={}
                    if self.leader:
                        with contextlib.suppress(Exception):await asyncio.to_thread(self.leader.close)
                    self.leader=None
                    await asyncio.sleep(2)
        except asyncio.CancelledError:raise
        finally:
            if self.leader:
                with contextlib.suppress(Exception):await asyncio.to_thread(self.leader.close)
            self.leader=None
