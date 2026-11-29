"""Real PostgreSQL tests in a generated schema; no phone, public schema or real credentials changed."""
import concurrent.futures
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
import uuid

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
from starlette.testclient import TestClient

from monica_relay import PROTOCOL
from monica_relay.app import create_app
from monica_relay.core import RelayError, now_ms, sha
from monica_relay.db import Database, one


CONFIG = Path(os.environ.get("MONICA_RELAY_TEST_CONFIG", "artifacts/phone-relay/dev/infra.json"))


@unittest.skipUnless(CONFIG.is_file() or os.environ.get("MONICA_RELAY_DATABASE_URL"), "Real PostgreSQL configuration required")
class PostgreSQLRelayTests(unittest.TestCase):
    def setUp(self):
        config = json.loads(CONFIG.read_text()) if CONFIG.is_file() else {}
        self.base = os.environ.get("MONICA_RELAY_DATABASE_URL", config.get("database_url"))
        self.schema = "relay_test_" + uuid.uuid4().hex
        with psycopg.connect(self.base) as c:
            c.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(self.schema)))
        self.url = make_conninfo(self.base, options="-c search_path="+self.schema)
        self.artifacts = Path("services/phone-relay/build/tests") / self.schema
        self.db = Database(self.url, self.artifacts)
        self.db.migrate()
        self.packages = ["com.tencent.mm", "com.monica.agent"]
        self.caps = ["device.read", "screen.read", "events.read", "ui.control", "rules.manage"]
        self.owner = self.db.bootstrap("owner", "pixel6", self.packages, self.caps)
        self.install = str(uuid.uuid4())
        self.device = self.db.claim({"protocol": PROTOCOL, "pairing_code": self.owner["pairing_code"], "install_id": self.install, "device_name": "Test Pixel"})
        self.access = self.db.exchange({"protocol": PROTOCOL, "device_id": "pixel6", "device_credential": self.device["device_credential"]})["access_token"]
        self.actor, self.hello = self.db.connect_device(self.access)
        self.generation = self.hello["connection_generation"]
        self.db.set_capabilities(self.access, self.generation, {"type":"capabilities","protocol":PROTOCOL,"commands":["capture","observe","app.open","tap","input_text","back","swipe"],"permissions":{"accessibility":True},"install_id":self.install,"execution_epoch":1})
        self.agent = self.owner["agent_key"]

    def tearDown(self):
        assert self.schema.startswith("relay_test_") and len(self.schema) == 43
        with psycopg.connect(self.base) as c:
            c.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(self.schema)))

    def lease(self, token=None):
        return self.db.acquire(token or self.agent, "pixel6", {"job_id":"test-job","target_package":"com.tencent.mm","ttl_ms":90000})

    def command(self, lease, name="capture"):
        params = {"capture":{}, "observe":{"include_content":True}, "tap":{"x":.5,"y":.5}, "input_text":{"text":"中文🙂","expected_previous_text":None}, "app.open":{"package":"com.tencent.mm"}}[name]
        pre = {"frame_id":str(uuid.uuid4()),"frame_sha256":"0"*64,"foreground_package":"com.tencent.mm","execution_epoch":1} if name in {"tap","input_text"} else {}
        return {"protocol":PROTOCOL,"command_id":str(uuid.uuid4()),"device_id":"pixel6","session_id":lease["session_id"],"issued_at_ms":now_ms(),"expires_at_ms":now_ms()+30000,"name":name,"parameters":params,"preconditions":pre}

    def assert_error(self, code, fn, *args):
        with self.assertRaises(RelayError) as caught:fn(*args)
        self.assertEqual(caught.exception.code, code)

    def test_role_separation_and_account_ownership(self):
        self.assert_error("unauthenticated", self.db.devices, self.access)
        self.assert_error("unauthenticated", self.db.authenticate, self.agent, "device_access")
        other=self.db.bootstrap("other-account","other-phone",self.packages,self.caps)
        self.assert_error("not_found",self.db.capabilities,other["agent_key"],"pixel6")

    def test_enrollment_consumed_exactly_once_under_concurrency(self):
        other=self.db.bootstrap("owner","second-phone",self.packages,self.caps)
        body={"protocol":PROTOCOL,"pairing_code":other["pairing_code"],"install_id":str(uuid.uuid4()),"device_name":"Concurrent"}
        def claim():
            try:self.db.claim(body);return "success"
            except RelayError as e:return e.code
        with concurrent.futures.ThreadPoolExecutor(2) as pool:values=list(pool.map(lambda _:claim(),range(2)))
        self.assertEqual(sorted(values),["success","unauthenticated"])

    def test_exclusive_lease_under_concurrency(self):
        def acquire():
            try:return self.lease()["fence"]
            except RelayError as e:return e.code
        with concurrent.futures.ThreadPoolExecutor(2) as pool:values=list(pool.map(lambda _:acquire(),range(2)))
        self.assertEqual(sum(isinstance(v,int) for v in values),1)
        self.assertIn("lease_conflict",values)

    def test_reader_cannot_submit_tap_input_or_app_open(self):
        reader=self.db.bootstrap("owner","pixel6",self.packages,self.caps,agent_capabilities=["device.read","screen.read","events.read"])
        lease=self.lease(reader["agent_key"])
        for name in ["tap","input_text","app.open"]:
            self.assert_error("forbidden",self.db.submit,reader["agent_key"],"pixel6",self.command(lease,name))
        self.assertEqual(self.db.capabilities(reader["agent_key"],"pixel6")["commands"],["capture","observe"])
        self.assertEqual(self.db.submit(reader["agent_key"],"pixel6",self.command(lease))["execution_status"],"accepted")

    def test_duplicate_conflict_expiry_and_immutable_receipt(self):
        lease=self.lease();cmd=self.command(lease)
        accepted=self.db.submit(self.agent,"pixel6",cmd)
        self.assertEqual(self.db.submit(self.agent,"pixel6",cmd),accepted)
        changed=json.loads(json.dumps(cmd));changed["parameters"]={"include_content":True};changed["name"]="observe"
        self.assert_error("command_conflict",self.db.submit,self.agent,"pixel6",changed)
        old=self.command(lease);old["issued_at_ms"]-=60000;old["expires_at_ms"]-=60000
        self.assert_error("expired",self.db.submit,self.agent,"pixel6",old)
        messages=self.db.next_commands(self.access,self.generation);self.assertEqual(len(messages),1)
        reply={"type":"receipt","protocol":PROTOCOL,"connection_generation":self.generation,"command_id":cmd["command_id"],"session_id":lease["session_id"],"fence":lease["fence"],"receipt_seq":1,"execution_status":"executed","result":{"native_completed":True},"error":None,"device_time_ms":now_ms()}
        self.db.put_receipt(self.access,self.generation,reply)
        reply["receipt_seq"]=2;reply["execution_status"]="accepted"
        self.db.put_receipt(self.access,self.generation,reply)
        result=self.db.get_command(self.agent,"pixel6",cmd["command_id"])
        self.assertEqual(result["execution_status"],"executed")
        self.assertEqual(set(result),{"command_id","device_id","delivery_status","execution_status","result","error"})
        self.assertEqual(self.db.next_commands(self.access,self.generation),[])

    def test_connection_generation_and_lease_fence_invalidation(self):
        lease=self.lease();cmd=self.command(lease);self.db.submit(self.agent,"pixel6",cmd);self.db.next_commands(self.access,self.generation)
        _,hello=self.db.connect_device(self.access)
        self.assertGreater(hello["connection_generation"],self.generation)
        self.assert_error("stale_connection",self.db.connection_live,self.access,self.generation)
        self.assert_error("stale_fence",self.db.renew,self.agent,"pixel6",lease["lease_id"],{"ttl_ms":90000})
        self.assertEqual(self.db.get_command(self.agent,"pixel6",cmd["command_id"])["execution_status"],"unknown")

    def test_event_contiguous_ack_dedup_and_scoped_cursor(self):
        def event(seq):return {"event_id":str(uuid.uuid4()),"local_seq":seq,"raw":{"event":"notification_posted","package":"com.tencent.mm","text":"synthetic test"}}
        first,second=event(1),event(2)
        def put(events):return self.db.put_events(self.access,self.generation,{"type":"events","protocol":PROTOCOL,"install_id":self.install,"events":events})
        self.assertEqual(put([second])["acked_seq"],0)
        self.assertEqual(put([first])["acked_seq"],2)
        self.assertEqual(put([first,second])["acked_seq"],2)
        values=self.db.events(self.agent,"pixel6","");self.assertEqual(len(values["events"]),2)
        self.assertEqual(self.db.events(self.agent,"pixel6",values["next_cursor"])["events"],[])
        reader=self.db.bootstrap("owner","pixel6",self.packages,self.caps)
        self.assert_error("invalid_cursor",self.db.events,reader["agent_key"],"pixel6",values["next_cursor"])
        second["raw"]["text"]="different"
        self.assert_error("event_conflict",put,[second])

    def test_revoke_closes_queued_commands_and_device_auth(self):
        lease=self.lease();cmd=self.command(lease);self.db.submit(self.agent,"pixel6",cmd)
        self.db.revoke(principal=self.owner["principal_id"])
        self.assert_error("unauthenticated",self.db.devices,self.agent)
        with self.db.connect() as c:status=one(c,"SELECT execution_status FROM commands WHERE command_id=%s",(cmd["command_id"],))["execution_status"]
        self.assertEqual(status,"cancelled")
        self.db.revoke(device="pixel6")
        self.assert_error("unauthenticated",self.db.connection_live,self.access,self.generation)

    def test_http_auth_strict_json_and_tls(self):
        app=create_app(self.url,self.artifacts)
        with TestClient(app,base_url="https://testserver") as client:
            self.assertEqual(client.get("/v1/devices").status_code,401)
            self.assertEqual(client.get("/v1/devices",headers={"Authorization":"Bearer "+self.access}).status_code,401)
            response=client.post("/v1/enrollment/claim",content=b'{"protocol":1,"protocol":2}',headers={"Content-Type":"application/json"})
            self.assertEqual(response.status_code,422)
            self.assertEqual(client.get("/v1/devices",headers={"Authorization":"Bearer "+self.agent}).status_code,200)
        with TestClient(app,base_url="http://testserver") as client:self.assertEqual(client.get("/v1/devices").status_code,403)

    def test_artifacts_respect_device_role_package_and_reader_grant(self):
        import struct,zlib
        def chunk(kind,value):return struct.pack('>I',len(value))+kind+value+struct.pack('>I',zlib.crc32(kind+value)&0xffffffff)
        image=b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',1,1,8,6,0,0,0))+chunk(b'IDAT',zlib.compress(b'\0\0\0\0\xff'))+chunk(b'IEND',b'')
        identity=str(uuid.uuid4())
        artifact=self.db.put_artifact(self.access,identity,sha(image),"com.monica.agent",image)
        self.assertEqual(self.db.get_artifact(self.agent,"pixel6",artifact["artifact_id"]).read_bytes(),image)
        reader=self.db.bootstrap("owner","pixel6",self.packages,self.caps,agent_packages=["com.tencent.mm"],agent_capabilities=["device.read","screen.read"])
        self.assert_error("forbidden",self.db.get_artifact,reader["agent_key"],"pixel6",artifact["artifact_id"])
        self.assert_error("unauthenticated",self.db.put_artifact,self.agent,str(uuid.uuid4()),sha(image),"com.tencent.mm",image)
        broken=image[:-1]+bytes([image[-1]^1])
        self.assert_error("invalid_artifact",self.db.put_artifact,self.access,str(uuid.uuid4()),sha(broken),"com.tencent.mm",broken)
        self.assert_error("invalid_artifact",self.db.put_artifact,self.access,str(uuid.uuid4()),sha(image[:-12]),"com.tencent.mm",image[:-12])

    def test_grant_reduction_invalidates_existing_lease_and_pending_command(self):
        lease=self.lease();cmd=self.command(lease,"tap");self.db.submit(self.agent,"pixel6",cmd)
        self.db.update_grant(self.owner["principal_id"],"pixel6",["com.tencent.mm"],["device.read","screen.read"])
        self.assert_error("forbidden",self.db.submit,self.agent,"pixel6",self.command(lease,"tap"))
        self.assertEqual(self.db.next_commands(self.access,self.generation),[])
        with self.db.connect() as c:row=one(c,"SELECT execution_status FROM commands WHERE command_id=%s",(cmd["command_id"],))
        self.assertEqual(row["execution_status"],"cancelled")

    def test_app_grant_reduction_protects_historical_observation_receipts(self):
        lease=self.lease();cmd=self.command(lease,"observe")
        self.db.submit(self.agent,"pixel6",cmd);self.db.next_commands(self.access,self.generation)
        self.db.put_receipt(self.access,self.generation,{"type":"receipt","protocol":PROTOCOL,"connection_generation":self.generation,"command_id":cmd["command_id"],"session_id":lease["session_id"],"fence":lease["fence"],"receipt_seq":1,"execution_status":"executed","result":{"perception":{"visible_text_lines":[{"text":"synthetic private OCR"}]}},"error":None,"device_time_ms":now_ms()})
        self.db.update_grant(self.owner["principal_id"],"pixel6",["com.monica.agent"],self.caps)
        self.assert_error("forbidden",self.db.get_command,self.agent,"pixel6",cmd["command_id"])
        self.assert_error("forbidden",self.db.submit,self.agent,"pixel6",cmd)
        self.assert_error("forbidden",self.db.cancel,self.agent,"pixel6",cmd["command_id"])

    def test_concurrent_admin_revoke_and_grant_change_do_not_deadlock_or_restore_access(self):
        lease=self.lease();self.db.submit(self.agent,"pixel6",self.command(lease))
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            first=pool.submit(self.db.revoke,principal=self.owner["principal_id"])
            second=pool.submit(self.db.update_grant,self.owner["principal_id"],"pixel6",["com.tencent.mm"],["device.read","screen.read"])
            first.result(timeout=8);second.result(timeout=8)
        self.assert_error("unauthenticated",self.db.devices,self.agent)

    def test_websocket_wire_command_receipt_and_renewal(self):
        app=create_app(self.url,self.artifacts)
        headers={"Authorization":"Bearer "+self.agent}
        with TestClient(app,base_url="https://testserver") as client:
            with client.websocket_connect("wss://testserver/v1/device/connect",headers={"Authorization":"Bearer "+self.access}) as ws:
                hello=ws.receive_json();generation=hello["connection_generation"]
                ws.send_json({"type":"capabilities","protocol":PROTOCOL,"commands":["capture"],"permissions":{"accessibility":True},"install_id":self.install,"execution_epoch":2})
                ws.send_json({"type":"ping","nonce":"ready"})
                while ws.receive_json().get("type")!="pong":pass
                result=client.post("/v1/devices/pixel6/leases",headers=headers,json={"job_id":"wire-test","target_package":"com.tencent.mm","ttl_ms":90000})
                self.assertEqual(result.status_code,201);lease=result.json()
                renewed=client.post("/v1/devices/pixel6/leases/"+lease['lease_id']+"/renew",headers=headers,json={"ttl_ms":90000});self.assertEqual(renewed.status_code,200)
                while ws.receive_json().get("type")!="lease_updated":pass
                cmd=self.command(lease);submitted=client.post("/v1/devices/pixel6/commands",headers=headers,json=cmd);self.assertEqual(submitted.status_code,202)
                while True:
                    message=ws.receive_json()
                    if message.get("type")=="command":break
                self.assertEqual(message["command"],cmd);self.assertEqual(message["lease"]["fence"],lease["fence"])
                ws.send_json({"type":"receipt","protocol":PROTOCOL,"connection_generation":generation,"command_id":cmd["command_id"],"session_id":lease["session_id"],"fence":lease["fence"],"receipt_seq":1,"execution_status":"executed","result":{"source":"simulated_device_not_phone"},"error":None,"device_time_ms":now_ms()})
                ws.send_json({"type":"ping","nonce":"done"})
                while ws.receive_json().get("type")!="pong":pass
                result=client.get('/v1/devices/pixel6/commands/'+cmd['command_id'],headers=headers)
                self.assertEqual(result.json()['execution_status'],'executed')


if __name__=="__main__":unittest.main()
