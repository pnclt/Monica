"""Real PostgreSQL, simulated HTTP models and RSA-signed phone transport.

All notification/chat values and model keys in this file are synthetic fixtures.
No physical phone, production account, external provider or real chat is used.
"""
import asyncio
import copy
from datetime import datetime,timedelta
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
import uuid
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from types import SimpleNamespace
from unittest import mock

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
from cryptography.hazmat.primitives.asymmetric import rsa
from starlette.testclient import TestClient

from monica_relay.app import Relay,create_app
from monica_relay.auth_v2 import ProductKeys,TrustedCredential,WS,sign,verify
from monica_relay.core import RelayError,canonical,now_ms
from monica_relay.db import Database,one
from monica_relay.product_db import ProductStore
from monica_relay.managed_agents import ManagedAgents
from monica_relay.agent_worker import AgentWorker,ModelClient,WorkerError,notification_message,validate_model,allowed_address
import test_product_v2 as fixtures

CONFIG=Path(os.environ.get("MONICA_RELAY_TEST_CONFIG","artifacts/phone-relay/dev/infra.json"))
CAPS=["device.read","events.read","screen.read","ui.control"]


class ModelFixture:
    def __init__(self,actions=None,provider="openai_compatible",redirect=False):
        self.actions=list(actions or [{"action":"feedback","text":"Synthetic owner feedback"}]);self.requests=[];self.redirect=redirect;self.provider=provider
    def __enter__(self):
        outer=self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_POST(self):
                outer.requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                if outer.redirect:self.send_response(302);self.send_header("Location","http://169.254.169.254/");self.end_headers();return
                action=outer.actions.pop(0) if len(outer.actions)>1 else outer.actions[0]
                content=canonical(action);data={"choices":[{"message":{"content":content}}]}
                if outer.provider=="qwen_native":data={"output":data}
                data["usage"]={"prompt_tokens":9,"completion_tokens":4,"total_tokens":13}
                raw=canonical(data).encode();self.send_response(200);self.send_header("Content-Type","application/json");self.send_header("Content-Length",str(len(raw)));self.end_headers();self.wfile.write(raw)
        self.server=ThreadingHTTPServer(("127.0.0.1",0),Handler);self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
        self.model={"provider":self.provider,"base_url":"http://127.0.0.1:"+str(self.server.server_port)+"/v1","model":"synthetic-model","api_key":"synthetic-key-only","api_style":"text","allow_insecure_http":True}
        return self
    def __exit__(self,*args):self.server.shutdown();self.server.server_close();self.thread.join()


class ModelTests(unittest.TestCase):
    def test_endpoint_ssrf_http_and_exact_trust(self):
        for host in ["169.254.169.254","100.100.100.200","10.0.0.1","0.0.0.0"]:
            with self.assertRaises(RelayError):validate_model({"base_url":"https://"+host,"model":"x"})
        with self.assertRaises(RelayError):validate_model({"base_url":"http://127.0.0.1/v1"})
        with self.assertRaises(RelayError):validate_model({"base_url":"https://model.example:bad"})
        self.assertTrue(allowed_address("172.18.0.2","monica-codex-bot",True,{"monica-codex-bot"}))
        self.assertFalse(allowed_address("172.18.0.2","other",True,{"monica-codex-bot"}))
        self.assertFalse(allowed_address("100.100.100.200","monica-codex-bot",True,{"monica-codex-bot"}))
        self.assertTrue(allowed_address("::1","localhost",True,set()))

    def test_real_http_adapters_and_redirect_rejected(self):
        for provider in ["openai_compatible","codex_bot","qwen_native"]:
            with ModelFixture(provider=provider) as server:
                model=validate_model(server.model);action,usage=ModelClient(2).request(model,"synthetic-key-only",[{"role":"user","content":"Synthetic task"}])
                self.assertEqual(action["action"],"feedback");self.assertEqual(usage["total_tokens"],13)
                if provider=="qwen_native":
                    self.assertIn("messages",server.requests[0]["input"])
                    self.assertIs(server.requests[0]["parameters"]["enable_thinking"],False)
                else:
                    self.assertIn("response_format",server.requests[0])
                    self.assertNotIn("enable_thinking",server.requests[0]);self.assertNotIn("parameters",server.requests[0])
        with ModelFixture(redirect=True) as server:
            with self.assertRaises(WorkerError) as error:ModelClient(2).request(validate_model(server.model),"synthetic-key-only",[])
            self.assertEqual(error.exception.code,"model_redirect_blocked");self.assertEqual(len(server.requests),1)

    def test_qwen_native_multimodal_disables_thinking_in_parameters(self):
        with ModelFixture(provider="qwen_native") as server:
            model=validate_model(server.model|{"api_style":"multimodal"})
            messages=[{"role":"system","content":"Synthetic system"},{"role":"user","content":[{"type":"text","text":"Synthetic image task"},{"type":"image_url","image_url":{"url":"data:image/png;base64,c3ludGhldGlj"}}]}]
            ModelClient(2).request(model,"synthetic-key-only",messages)
            payload=server.requests[0]
            self.assertEqual(payload["parameters"],{"result_format":"message","enable_thinking":False})
            self.assertNotIn("enable_thinking",payload)
            self.assertEqual(payload["input"]["messages"][0]["content"],[{"text":"Synthetic system"}])
            self.assertEqual(payload["input"]["messages"][1]["content"][1],{"image":"data:image/png;base64,c3ludGhldGlj"})

    def test_notification_filters_and_conversation_rules(self):
        trigger={"private_messages":True,"group_mentions":True,"assistant_name":"Monica"}
        raw={"package":"com.tencent.mm","event":"notification_posted","content_included":True,"received_at_ms":200,"posted_at_ms":200,"title":"Synthetic person","text":"Hello","notification_key":"synthetic-key"}
        self.assertIsNotNone(notification_message(raw,trigger,100,[raw["package"]]))
        for patch in [{"is_group_summary":True},{"content_included":False},{"received_at_ms":99},{"posted_at_ms":99},{"is_group_conversation":True}]:
            self.assertIsNone(notification_message(raw|patch,trigger,100,[raw["package"]]))
        self.assertIsNotNone(notification_message(raw|{"text":"Synthetic sender: @Monica hello","is_group_conversation":True},trigger,100,[raw["package"]]))


@unittest.skipUnless(CONFIG.is_file() or os.environ.get("MONICA_RELAY_DATABASE_URL"),"Real PostgreSQL required")
class ManagedTests(unittest.TestCase):
    registration=fixtures.ProductTests.registration
    request_proof=fixtures.ProductTests.request_proof
    invite=fixtures.ProductTests.invite

    @classmethod
    def setUpClass(cls):
        directory=Path("services/phone-relay/build/tests");directory.mkdir(parents=True,exist_ok=True)
        cls.private=tempfile.TemporaryDirectory(prefix="managed-test-",dir=directory)
        cls.keys=ProductKeys(Path(cls.private.name)/"keys",initialize=True)
        cls.client_key=rsa.generate_private_key(public_exponent=65537,key_size=2048)

    @classmethod
    def tearDownClass(cls):cls.private.cleanup()

    def setUp(self):
        config=json.loads(CONFIG.read_text()) if CONFIG.is_file() else {}
        self.base=os.environ.get("MONICA_RELAY_DATABASE_URL",config.get("database_url"));self.schema="managed_test_"+uuid.uuid4().hex
        with psycopg.connect(self.base,connect_timeout=3) as c:c.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(self.schema)))
        self.url=make_conninfo(self.base,options="-c search_path="+self.schema)
        self.artifacts=Path("services/phone-relay/build/tests")/self.schema
        self.db=Database(self.url,self.artifacts);self.db.migrate();self.db.bootstrap("owner","synthetic-old-phone",["com.tencent.mm","com.monica.agent"],CAPS)
        self.store=ProductStore(self.db,self.keys,"http://testserver");setup=self.store.initialize()
        session,_=self.store.setup({"setup_token":setup["setup_token"],"username":"synthetic-owner","password":"SyntheticPassphrase123"});self.user=self.store.session(session)
        self.device=self.store.register(self.registration(self.invite())[0]);self.actor=TrustedCredential(self.device["identity_id"])
        self.config={"product_mode":True,"public_base_url":"http://testserver","product_private_dir":str(Path(self.private.name)/"keys"),"managed_agent_private_dir":str(Path(self.private.name)/self.schema),"console_cookie_secure":False,"skill_package_dir":"integrations/phone-executor"}
        self.manager=ManagedAgents(Relay(self.db,product=self.store),self.config);self.manager.migrate();self.seq=0
        _,hello=self.db.connect_device(self.actor);self.generation=hello["connection_generation"]
        with self.db.connect() as c:self.install=one(c,"SELECT install_id FROM devices WHERE device_id=%s",(self.device["device_id"],))["install_id"]
        self.db.set_capabilities(self.actor,self.generation,{"type":"capabilities","protocol":"monica.executor.v1","commands":["capture","observe","notification.open","tap","input_text"],"permissions":{},"install_id":self.install,"execution_epoch":1})

    def tearDown(self):
        with psycopg.connect(self.base,connect_timeout=3) as c:c.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(self.schema)))

    def body(self,model=None,control=False):
        return {"name":"Synthetic cloud assistant","role_prompt":"Summarize the supplied notification.","device_id":self.device["device_id"],"packages":["com.tencent.mm"],"capabilities":CAPS if control else ["device.read","events.read"],"allow_reply":control,"trigger":{"private_messages":True,"group_mentions":True,"assistant_name":"Monica"},"model":model or {}}

    def event(self,text="Synthetic incoming task",**patch):
        now=now_ms();self.seq+=1
        raw={"package":"com.tencent.mm","event":"notification_posted","content_included":True,"received_at_ms":now,"posted_at_ms":now,"title":"Synthetic person","text":text,"notification_key":"synthetic-notification"}|patch
        body={"type":"events","protocol":"monica.executor.v1","install_id":self.install,"events":[{"event_id":str(uuid.uuid4()),"local_seq":self.seq,"raw":raw}]}
        self.db.put_events(self.actor,self.generation,body);return body

    def test_independent_principal_encrypted_secret_draft_and_scope(self):
        agent=self.manager.save(self.user,self.body());self.assertFalse(agent["enabled"])
        with self.assertRaises(RelayError) as error:self.manager.set_enabled(self.user,agent["agent_id"],True)
        self.assertEqual(error.exception.code,"model_not_configured")
        with ModelFixture() as server:
            agent=self.manager.save(self.user,self.body(server.model),agent["agent_id"])
            self.assertNotIn("synthetic-key-only",canonical(self.manager.list(self.user)))
            with self.db.connect() as c:
                row=one(c,"SELECT * FROM managed_agents WHERE agent_id=%s",(agent["agent_id"],));self.assertNotIn("synthetic-key-only",row["model_secret"])
                self.assertNotEqual(row["principal_id"],self.user["principal_id"])
            self.manager.set_enabled(self.user,agent["agent_id"],True)
            with self.assertRaises(RelayError):self.db.acquire(TrustedCredential(agent["identity_id"]),self.device["device_id"],{"job_id":"denied","target_package":"com.tencent.mm","ttl_ms":1000})
            self.manager.set_enabled(self.user,agent["agent_id"],False)
            with self.assertRaises(RelayError):self.db.capabilities(TrustedCredential(agent["identity_id"]),self.device["device_id"])

    def test_fresh_cursor_dedupe_feedback_no_ui_and_edit_stops(self):
        with ModelFixture() as server:
            agent=self.manager.save(self.user,self.body(server.model));self.event("Old task")
            self.manager.set_enabled(self.user,agent["agent_id"],True);self.assertIsNone(self.manager.claim(agent["agent_id"]))
            event=self.event();asyncio.run(AgentWorker(self.manager).once(agent["agent_id"]))
            runs=self.manager.runs(self.user,{})["items"];self.assertEqual(len(runs),1);self.assertEqual(runs[0]["state"],"completed");self.assertEqual(runs[0]["feedback"]["text"],"Synthetic owner feedback")
            self.assertEqual(runs[0]["usage"]["total_tokens"],13)
            self.db.put_events(self.actor,self.generation,event);self.assertIsNone(self.manager.claim(agent["agent_id"]))
            with self.db.connect() as c:self.assertEqual(one(c,"SELECT count(*) AS n FROM commands")["n"],0);self.assertEqual(one(c,"SELECT count(*) AS n FROM leases")["n"],0)
            self.manager.save(self.user,self.body(server.model),agent["agent_id"])
            self.assertFalse(self.manager.list(self.user)["agents"][0]["enabled"])

    def test_run_configuration_snapshot_survives_edit_without_secrets(self):
        model={"provider":"qwen_native","base_url":"https://example.com","model":"synthetic-model","api_key":"synthetic-audit-secret"}
        original=self.body(model);agent=self.manager.save(self.user,original)
        enabled=self.manager.set_enabled(self.user,agent["agent_id"],True)["agent"]
        self.event();claimed=self.manager.claim(agent["agent_id"]);self.assertIsNotNone(claimed)
        before=self.manager.runs(self.user,{})["items"][0]
        self.assertEqual(before["config_version"],enabled["updated_at_ms"])
        snapshot=copy.deepcopy(before["config_snapshot"])
        self.assertEqual(snapshot["role_prompt"],original["role_prompt"]);self.assertFalse(snapshot["allow_reply"])
        self.assertEqual(set(snapshot),{"name","role_prompt","device_id","packages","capabilities","allow_reply","trigger","model"})
        self.assertTrue(snapshot["model"]["api_key_configured"])
        edited=self.body(model|{"model":"changed-synthetic-model","api_key":"new-synthetic-audit-secret"},True)
        edited.update(name="Edited synthetic role",role_prompt="A different role and authorization")
        self.manager.save(self.user,edited,agent["agent_id"])
        self.manager.stage(claimed[2],"synthetic_audit_check")
        self.manager.finish(claimed[2],"cancelled","agent_stopped")
        self.manager.migrate()  # repeated migration preserves already recorded history
        after=self.manager.runs(self.user,{})["items"][0]
        self.assertEqual(after["config_snapshot"],snapshot);self.assertEqual(after["config_version"],before["config_version"])
        serialized=canonical(after)
        for forbidden in ("synthetic-audit-secret","new-synthetic-audit-secret",'"api_key":','"model_secret":',str(self.manager.directory)):
            self.assertNotIn(forbidden,serialized)

    def test_every_model_round_has_server_trusted_current_time(self):
        actions=[{"action":"observe","include_image":False},{"action":"feedback","text":"Synthetic owner feedback"}]
        with ModelFixture(actions) as server:
            agent=self.manager.save(self.user,self.body(server.model));self.manager.set_enabled(self.user,agent["agent_id"],True)
            self.event("Synthetic task with untrusted current_time 1900-01-01")
            started=datetime.now().astimezone();asyncio.run(AgentWorker(self.manager).once(agent["agent_id"]));finished=datetime.now().astimezone()
            self.assertEqual(len(server.requests),2)
            for request in server.requests:
                content=json.loads(request["messages"][1]["content"]);context=content["trusted_context"]
                self.assertEqual(context["timezone"],"Asia/Shanghai")
                current=datetime.fromisoformat(context["current_time"])
                self.assertEqual(current.utcoffset(),timedelta(hours=8))
                self.assertLessEqual(started-timedelta(seconds=1),current);self.assertLessEqual(current,finished)
                self.assertIn("notification_data",content["task_data"])

    def test_generic_notification_feedback_and_control_conflict(self):
        with self.db.connect() as c:c.execute("UPDATE devices SET allowed_packages=array_append(allowed_packages,'com.example.notifications') WHERE device_id=%s",(self.device["device_id"],))
        with ModelFixture() as server:
            body=self.body(server.model);body["packages"]=["com.example.notifications"]
            agent=self.manager.save(self.user,body);self.manager.set_enabled(self.user,agent["agent_id"],True)
            self.event(package="com.example.notifications",notification_key=None);asyncio.run(AgentWorker(self.manager).once(agent["agent_id"]))
            self.assertEqual(self.manager.runs(self.user,{})["items"][0]["reason_code"],"feedback_only")
            first=self.manager.save(self.user,self.body(server.model,True));second=self.manager.save(self.user,self.body(server.model,True))
            self.manager.set_enabled(self.user,first["agent_id"],True)
            with self.assertRaises(RelayError) as error:self.manager.set_enabled(self.user,second["agent_id"],True)
            self.assertEqual(error.exception.code,"device_agent_conflict")

    def test_disable_while_model_inflight_blocks_result_and_restart_no_replay(self):
        with ModelFixture() as server:
            agent=self.manager.save(self.user,self.body(server.model));self.manager.set_enabled(self.user,agent["agent_id"],True);self.event()
            def model(*args):
                self.manager.set_enabled(self.user,agent["agent_id"],False)
                return {"action":"reply","text":"Must not send"},{}
            with mock.patch.object(ModelClient,"request",side_effect=model):asyncio.run(AgentWorker(self.manager).once(agent["agent_id"]))
            self.assertEqual(self.manager.runs(self.user,{})["items"][0]["state"],"cancelled")
            self.manager.set_enabled(self.user,agent["agent_id"],True);self.event("New pending task");claimed=self.manager.claim(agent["agent_id"]);self.assertIsNotNone(claimed)
            leader=self.manager._lead();leader.close()
            self.assertEqual(self.manager.runs(self.user,{})["items"][0]["reason_code"],"worker_restarted_no_replay");self.assertIsNone(self.manager.claim(agent["agent_id"]))

    def test_edit_and_reenable_cannot_resume_an_old_model_turn(self):
        with ModelFixture() as server:
            agent=self.manager.save(self.user,self.body(server.model));self.manager.set_enabled(self.user,agent['agent_id'],True);self.event()
            def model(*args):
                changed=self.body(server.model);changed['role_prompt']='Changed synthetic role'
                self.manager.save(self.user,changed,agent['agent_id']);self.manager.set_enabled(self.user,agent['agent_id'],True)
                return {'action':'feedback','text':'Stale result must not be accepted'},{}
            with mock.patch.object(ModelClient,'request',side_effect=model):asyncio.run(AgentWorker(self.manager).once(agent['agent_id']))
            run=self.manager.runs(self.user,{})['items'][0]
            self.assertEqual(run['state'],'cancelled');self.assertEqual(run['reason_code'],'agent_config_changed');self.assertIsNone(run['feedback'])
            self.assertGreater(self.manager.list(self.user)['agents'][0]['updated_at_ms'],run['config_version'])

    def test_model_key_echo_blocked_and_scope_downgrade_blocks_events(self):
        with ModelFixture([{"action":"feedback","text":"synthetic-key-only"}]) as server:
            agent=self.manager.save(self.user,self.body(server.model));self.manager.set_enabled(self.user,agent["agent_id"],True);self.event();asyncio.run(AgentWorker(self.manager).once(agent["agent_id"]))
            run=self.manager.runs(self.user,{})["items"][0];self.assertEqual(run["reason_code"],"model_sensitive_output_blocked");self.assertIsNone(run["feedback"])
            with self.db.connect() as c:c.execute("UPDATE devices SET capabilities=ARRAY['device.read'] WHERE device_id=%s",(self.device["device_id"],))
            with self.assertRaises(RelayError):self.manager.live(agent["agent_id"])
            with self.db.connect() as c:c.execute("UPDATE devices SET capabilities=%s WHERE device_id=%s",(CAPS,self.device["device_id"]))
            with self.db.connect() as c:c.execute("UPDATE devices SET allowed_packages=ARRAY['com.monica.agent'] WHERE device_id=%s",(self.device["device_id"],))
            with self.assertRaises(RelayError):self.manager.live(agent["agent_id"])

    def test_native_command_loop_verifies_new_outgoing_and_never_replays(self):
        # Synthetic native executor receipts through the real PostgreSQL queue.
        # Signed WebSocket ingestion is separately exercised below.
        with ModelFixture([{"action":"reply","text":"Synthetic reply"}]) as server:
            agent=self.manager.save(self.user,self.body(server.model,True));self.manager.set_enabled(self.user,agent["agent_id"],True);self.event('[4条]Synthetic person: Synthetic incoming task')
            clicks=[];names=[];draft="";sent=False;observations=0
            def observation():
                nonlocal observations
                observations+=1
                if observations==1:
                    return {"frame":{"frame_id":str(uuid.uuid4()),"sha256":"a"*64,"package":"com.tencent.mm","width":1000,"height":2000},"execution_epoch":1,"perception":{"page":"unknown","trustworthy":False}}
                return {"frame":{"frame_id":str(uuid.uuid4()),"sha256":"a"*64,"package":"com.tencent.mm","width":1000,"height":2000},"execution_epoch":1,"perception":{"page":"wechat.chat","trustworthy":True,"chat_title":"Synthetic person","visible_text_lines":[{"text":"Synthetic incoming task","bounds":[100,200,700,300]}],"composer":{"text":draft,"input_bounds":[100,1800,700,1900],"send_button":{"text":"发送","bounds":[820,1800,980,1900],"confidence":.99}},"outgoing_messages":[{"text":"Synthetic reply","direction":"outgoing","evidence":"green_bubble"}] if sent else []}}
            async def phone():
                nonlocal draft,sent
                while True:
                    for packet in await asyncio.to_thread(self.db.next_commands,self.actor,self.generation):
                        command=packet["command"];name=command["name"];names.append(name);result={}
                        if name=="observe":result=observation()
                        elif name=="input_text":draft=command["parameters"]["text"];result={"input_verified":True,"text":draft}
                        elif name=="tap":
                            clicks.append(command["parameters"])
                            if draft:sent=True;draft=""
                        receipt={"type":"receipt","protocol":"monica.executor.v1","connection_generation":self.generation,"command_id":command["command_id"],"session_id":command["session_id"],"fence":packet["lease"]["fence"],"receipt_seq":1,"execution_status":"executed","result":result,"error":None,"device_time_ms":now_ms()}
                        await asyncio.to_thread(self.db.put_receipt,self.actor,self.generation,receipt)
                    await asyncio.sleep(.01)
            async def run():
                simulator=asyncio.create_task(phone())
                try:await AgentWorker(self.manager).once(agent["agent_id"])
                finally:
                    simulator.cancel()
                    try:await simulator
                    except asyncio.CancelledError:pass
            asyncio.run(run());run=self.manager.runs(self.user,{})["items"][0]
            self.assertEqual(run["state"],"completed",run["reason_code"]);self.assertEqual(run["reason_code"],"reply_verified");self.assertEqual(len(clicks),2)
            self.assertEqual(sum(click["x"]>.8 for click in clicks),1)
            self.assertEqual(names.count('notification.open'),1);self.assertEqual(names.count('input_text'),1)
            self.assertEqual(len(server.requests),1)
            self.assertIn('notification_chat_waiting',[s['stage'] for s in run['stages']])
            self.assertIsNone(self.manager.claim(agent["agent_id"]))

    def test_outgoing_evidence_requires_positive_new_bubble(self):
        before={"perception":{"visible_text_lines":[{"text":"Repeated"}],"outgoing_messages":[{"text":"Repeated","direction":"outgoing","evidence":"green_bubble"}]}}
        self.assertEqual(AgentWorker.outgoing_count(before,"Repeated"),1)
        self.assertEqual(AgentWorker.outgoing_count({"perception":{"visible_text_lines":[{"text":"Repeated","direction":"outgoing"}]}},"Repeated"),0)
        after=copy.deepcopy(before);after["perception"]["outgoing_messages"].append({"text":"Repeated","direction":"outgoing","evidence":"green_bubble"})
        self.assertGreater(AgentWorker.outgoing_count(after,"Repeated"),AgentWorker.outgoing_count(before,"Repeated"))

    def test_storage_recovery_and_fair_read_roles(self):
        with ModelFixture() as server:
            ids=[self.manager.save(self.user,self.body(server.model))["agent_id"] for _ in range(2)]
            for identity in ids:self.manager.set_enabled(self.user,identity,True)
            calls=[];original=self.manager._lead;attempts=[]
            def leadership():
                attempts.append(True)
                if len(attempts)==1:raise OSError("synthetic storage outage")
                return original()
            async def once(worker,identity):calls.append(identity)
            async def supervise():
                with mock.patch.object(self.manager,"_lead",side_effect=leadership),mock.patch.object(AgentWorker,"once",once):
                    self.manager.start()
                    try:
                        async with asyncio.timeout(7):
                            while len(set(calls))<2:await asyncio.sleep(.1)
                    finally:await self.manager.stop()
            asyncio.run(supervise());self.assertEqual(set(calls),set(ids));self.assertGreater(self.manager.last_heartbeat,0);self.assertGreaterEqual(len(attempts),2)

    def test_renewal_is_sent_to_native_peer_and_draft_guard_prevents_input(self):
        with ModelFixture() as server:
            agent=self.manager.save(self.user,self.body(server.model,True));self.manager.set_enabled(self.user,agent["agent_id"],True);self.event()
            worker=AgentWorker(self.manager);worker.row,worker.message,worker.run_id=self.manager.claim(agent["agent_id"])
            worker.lease=self.db.acquire(TrustedCredential(agent["identity_id"]),self.device["device_id"],{"job_id":"synthetic-renew","target_package":"com.tencent.mm","ttl_ms":90000})
            packets=[]
            class Peer:
                async def send(self,packet):packets.append(packet);raise asyncio.CancelledError()
            self.manager.relay.peers[self.device["device_id"]]=Peer()
            async def immediate(*args):pass
            async def renew():
                with mock.patch("monica_relay.agent_worker.asyncio.sleep",immediate):
                    try:await worker.renew()
                    except asyncio.CancelledError:pass
            asyncio.run(renew());self.assertEqual(packets[0]["type"],"lease_updated");self.assertEqual(packets[0]["lease"]["fence"],worker.lease["fence"])
            observed={"frame":{"package":"com.tencent.mm"},"perception":{"page":"wechat.chat","trustworthy":True,"chat_title":"Synthetic person","visible_text_lines":[{"text":"Synthetic incoming task"}],"composer":{"text":"Existing human draft"}}}
            async def observe():return observed
            worker.observe=observe
            async def draft():
                with self.assertRaises(WorkerError) as error:await worker.reply("Must not overwrite")
                self.assertEqual(error.exception.code,"existing_draft")
            asyncio.run(draft())
            with self.db.connect() as c:self.assertEqual(one(c,"SELECT count(*) AS n FROM commands")["n"],0)

    def test_signed_phone_notification_to_real_model_feedback(self):
        with ModelFixture() as server:
            app=create_app(self.url,self.artifacts,product_config=self.config)
            agent=self.manager.save(self.user,self.body(server.model));self.manager.set_enabled(self.user,agent["agent_id"],True)
            proof,channel=self.request_proof(self.device["identity_id"],"GET","/v1/device/connect")
            with TestClient(app,base_url="https://testserver") as client:
                with client.websocket_connect("wss://testserver/v1/device/connect",headers={"Authorization":"MonicaRSA "+proof}) as ws:
                    hello=verify(ws.receive_text(),self.keys.signing.public_key(),"monica-ws+jwt",self.keys.key_id,WS,issuer=self.keys.key_id,audience=self.device["identity_id"])
                    self.assertEqual(hello["channel_id"],channel)
                    now=now_ms();event={"type":"events","protocol":"monica.executor.v1","install_id":self.install,"events":[{"event_id":str(uuid.uuid4()),"local_seq":1,"raw":{"package":"com.tencent.mm","event":"notification_posted","content_included":True,"received_at_ms":now,"posted_at_ms":now,"title":"Synthetic person","text":"Signed synthetic notification","notification_key":"synthetic"}}]}
                    stamp=int(time.time());ws.send_text(sign(self.client_key,"monica-ws+jwt",self.device["identity_id"],{"iss":self.device["identity_id"],"aud":self.keys.key_id,"iat":stamp,"exp":stamp+60,"jti":str(uuid.uuid4()),"channel_id":channel,"data":event}))
                    ack=verify(ws.receive_text(),self.keys.signing.public_key(),"monica-ws+jwt",self.keys.key_id,WS,issuer=self.keys.key_id,audience=self.device["identity_id"]);self.assertEqual(ack["data"]["type"],"events_ack")
                    deadline=time.monotonic()+10
                    while time.monotonic()<deadline:
                        runs=self.manager.runs(self.user,{})["items"]
                        if runs and runs[0]["state"]!="running":break
                        time.sleep(.1)
                    self.assertTrue(runs);self.assertEqual(runs[0]["reason_code"],"feedback_only");self.assertEqual(len(server.requests),1)


if __name__=="__main__":unittest.main()
