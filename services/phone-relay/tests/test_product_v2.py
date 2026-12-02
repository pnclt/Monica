"""Real PostgreSQL product auth/session tests in isolated disposable schemas."""
import concurrent.futures
import io
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
import uuid
import struct
import zlib
import zipfile
import subprocess
import sys
from unittest import mock

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
from starlette.testclient import TestClient
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding,rsa

from monica_relay.auth_v2 import (ProductKeys,TrustedCredential,BASE,REQUEST,REGISTER,WS,ChannelReplay,b64,unb64,digest,pem,fingerprint,sign,verify)
from monica_relay.app import create_app
from monica_relay.core import canonical,RelayError,now_ms
from monica_relay.db import Database,one
from monica_relay.product_db import ProductStore

CONFIG=Path(os.environ.get("MONICA_RELAY_TEST_CONFIG","artifacts/phone-relay/dev/infra.json"))


@unittest.skipUnless(CONFIG.is_file() or os.environ.get("MONICA_RELAY_DATABASE_URL"),"Real PostgreSQL required")
class ProductTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory=Path("services/phone-relay/build/tests");directory.mkdir(parents=True,exist_ok=True)
        cls.private=tempfile.TemporaryDirectory(prefix="monica-product-test-",dir=directory)
        cls.keys=ProductKeys(Path(cls.private.name)/"keys",initialize=True)
        cls.client_key=rsa.generate_private_key(public_exponent=65537,key_size=2048)

    @classmethod
    def tearDownClass(cls):cls.private.cleanup()

    def setUp(self):
        config=json.loads(CONFIG.read_text()) if CONFIG.is_file() else {}
        self.base=os.environ.get("MONICA_RELAY_DATABASE_URL",config.get("database_url"))
        self.schema="product_test_"+uuid.uuid4().hex
        with psycopg.connect(self.base,connect_timeout=3) as c:c.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(self.schema)))
        self.url=make_conninfo(self.base,options="-c search_path="+self.schema)
        self.artifacts=Path("services/phone-relay/build/tests")/self.schema
        self.db=Database(self.url,self.artifacts);self.db.migrate()
        self.legacy=self.db.bootstrap("owner","legacy-phone",["com.tencent.mm","com.monica.agent"],["device.read","screen.read","events.read","ui.control"])
        self.store=ProductStore(self.db,self.keys,"http://testserver")
        self.setup=self.store.initialize()
        self.session,self.shape=self.store.setup({"setup_token":self.setup["setup_token"],"username":"test-owner","password":"SyntheticPassphrase123"})
        self.user=self.store.session(self.session)
        self.config={"product_mode":True,"public_base_url":"http://testserver","product_private_dir":str(Path(self.private.name)/"keys"),"console_cookie_secure":False,"skill_package_dir":"integrations/phone-executor"}
        self.app=create_app(self.url,self.artifacts,product_config=self.config)

    def tearDown(self):
        assert self.schema.startswith("product_test_") and len(self.schema)==45
        with psycopg.connect(self.base,connect_timeout=3) as c:c.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(self.schema)))

    def context(self):
        client=TestClient(self.app,base_url="https://testserver")
        client.cookies.set("monica_session",self.session)
        return client

    def console_headers(self):return {"Origin":"http://testserver","X-Monica-CSRF":self.shape["csrf_token"]}

    def invite(self,role="device",devices=None,mode="control"):
        return self.store.invite(self.user,role,{"name":"Synthetic phone","allowed_packages":["com.tencent.mm","com.monica.agent"]} if role=="device" else {"name":"Synthetic Agent","device_ids":devices,"mode":mode})

    def registration(self,invite,role="device",key=None,raw=None):
        key=key or self.client_key
        connection=json.loads(unb64(invite["connection_code"].split(".",1)[1]))
        raw=raw or canonical({"role":role,"name":"Synthetic client","public_key":pem(key.public_key()),"install_id":str(uuid.uuid4())}).encode()
        ciphertext=self.keys.encryption.public_key().encrypt(canonical({"token":connection["invitation_token"],"registration_sha256":digest(raw)}).encode(),padding.OAEP(mgf=padding.MGF1(hashes.SHA256()),algorithm=hashes.SHA256(),label=None))
        now=int(time.time());fp=fingerprint(key.public_key());jti=str(uuid.uuid4())
        proof=sign(key,"monica-register+jwt",fp,{"iss":fp,"sub":fp,"aud":self.keys.key_id,"iat":now,"exp":now+60,"jti":jti,"body_sha256":digest(raw),"invitation_sha256":digest(ciphertext)})
        return {"protocol":"monica.auth.v2","registration_b64":b64(raw),"invitation_ciphertext":b64(ciphertext),"proof":proof},raw,jti

    def request_proof(self,identity,method,path,raw=b"",key=None):
        now=int(time.time());jti=str(uuid.uuid4())
        return sign(key or self.client_key,"monica-request+jwt",identity,{"iss":identity,"sub":identity,"aud":self.keys.key_id,"iat":now,"exp":now+60,"jti":jti,"htm":method,"htu":path,"body_sha256":digest(raw)}),jti

    def response_proof(self,response,audience,jti):
        claims=verify(response.headers["X-Monica-Response"],self.keys.signing.public_key(),"monica-response+jwt",self.keys.key_id,BASE|{"request_jti","status","body_sha256"},issuer=self.keys.key_id,audience=audience)
        self.assertEqual(claims["request_jti"],jti);self.assertEqual(claims["status"],response.status_code);self.assertEqual(claims["body_sha256"],digest(response.content))

    def test_codex_bot_zip_requires_owner_and_is_exact_portable_source(self):
        expected={
            'services/codex-bot/relay_bot.py','services/codex-bot/monica_codex_bot.py','services/codex-bot/README.md',
            'services/visual-agent/monica_visual/__init__.py','services/visual-agent/monica_visual/codex_backend.py',
            'integrations/phone-executor/scripts/phone.py','integrations/phone-executor/scripts/rsa_auth.py',
            'services/phone-relay/requirements.lock',
        }
        path='/api/console/codex-bot.zip'
        with TestClient(self.app,base_url='https://testserver') as client:self.assertEqual(client.get(path).status_code,401)
        with self.context() as client:
            response=client.get(path);self.assertEqual(response.status_code,200)
            self.assertEqual(response.headers['content-type'],'application/zip');self.assertIn('no-store',response.headers['cache-control'])
            self.assertIn('monica-codex-bot.zip',response.headers['content-disposition'])
            with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
                self.assertEqual(set(archive.namelist()),{'monica-codex-bot/'+name for name in expected})
                for name in expected:self.assertEqual(archive.read('monica-codex-bot/'+name),Path(name).read_bytes())
                with tempfile.TemporaryDirectory(dir='services/phone-relay/build/tests') as folder:
                    archive.extractall(folder)
                    package=Path(folder).resolve()/'monica-codex-bot'
                    process=subprocess.run([sys.executable,str(package/'services/codex-bot/relay_bot.py'),'--help'],cwd=package,capture_output=True,timeout=15)
                    self.assertEqual(process.returncode,0);self.assertIn(b'--state-dir',process.stdout)
            with self.db.connect() as c:c.execute('UPDATE console_sessions SET revoked=true WHERE user_id=%s',(self.user['user_id'],))
            self.assertEqual(client.get(path).status_code,401)

    def test_codex_bot_zip_unavailable_for_missing_or_symlinked_file(self):
        from monica_relay.console import Console
        console=Console(self.app.state.relay,self.config|{'codex_bot_source_root':self.private.name})
        with self.assertRaises(RelayError) as error:console.codex_bot_zip()
        self.assertEqual(error.exception.status,404)
        console=Console(self.app.state.relay,self.config)
        original=Path.is_symlink
        def symlink(path):return path.name=='codex-bot' or original(path)
        with mock.patch.object(Path,'is_symlink',symlink),self.assertRaises(RelayError) as error:console.codex_bot_zip()
        self.assertEqual(error.exception.status,404)

    def test_registration_recovery_atomic_nonce_binding_and_signed_response(self):
        invitation=self.invite();body,raw,jti=self.registration(invitation)
        with self.context() as client:
            response=client.post("/v2/register",json=body);self.assertEqual(response.status_code,200,response.text)
            value=response.json();self.response_proof(response,fingerprint(self.client_key.public_key()),jti)
            retry,_,fresh=self.registration(invitation,raw=raw)
            recovered=client.post("/v2/register",json=retry);self.assertEqual(recovered.status_code,200)
            self.assertEqual(value["identity_id"],recovered.json()["identity_id"])
            self.response_proof(recovered,fingerprint(self.client_key.public_key()),fresh)
            replay=client.post("/v2/register",json=retry);self.assertEqual(replay.status_code,401);self.assertEqual(replay.json()["error"]["code"],"replay")
            other,_,_=self.registration(invitation,raw=canonical({"role":"device","name":"changed","public_key":pem(self.client_key.public_key()),"install_id":str(uuid.uuid4())}).encode())
            self.assertEqual(client.post("/v2/register",json=other).status_code,401)
        self.store.revoke(self.user,value["identity_id"])
        again,_,_=self.registration(invitation,raw=raw)
        with self.assertRaises(RelayError):self.store.register(again)

    def test_signed_rest_replay_errors_role_and_agent_self_exclusion(self):
        device=self.store.register(self.registration(self.invite())[0])
        invitation=self.invite("agent",[device["device_id"]],"read")
        agent=self.store.register(self.registration(invitation,"agent")[0])
        self.assertNotIn("com.monica.agent",agent["allowed_packages"])
        path="/v1/devices";proof,jti=self.request_proof(agent["identity_id"],"GET",path)
        with self.context() as client:
            response=client.get(path,headers={"Authorization":"MonicaRSA "+proof});self.assertEqual(response.status_code,200,response.text);self.response_proof(response,agent["identity_id"],jti)
            replay=client.get(path,headers={"Authorization":"MonicaRSA "+proof});self.assertEqual(replay.status_code,401);self.response_proof(replay,agent["identity_id"],jti)
            wrong,_=self.request_proof(device["identity_id"],"GET",path)
            self.assertEqual(client.get(path,headers={"Authorization":"MonicaRSA "+wrong}).status_code,401)
            self.assertEqual(client.get(path,headers={"Authorization":"Bearer "+self.legacy["agent_key"]}).status_code,401)
            self.assertEqual(client.post("/v1/device/token",json={}).status_code,403)
            tampered,_=self.request_proof(agent["identity_id"],"POST",path,b'{}')
            self.assertEqual(client.get(path,headers={"Authorization":"MonicaRSA "+tampered}).status_code,401)

    def test_websocket_signed_hello_capabilities_ping_replay(self):
        body,raw,_=self.registration(self.invite());device=self.store.register(body)
        proof,channel=self.request_proof(device["identity_id"],"GET","/v1/device/connect")
        with self.context() as client:
            with client.websocket_connect("wss://testserver/v1/device/connect",headers={"Authorization":"MonicaRSA "+proof}) as ws:
                hello=verify(ws.receive_text(),self.keys.signing.public_key(),"monica-ws+jwt",self.keys.key_id,WS,issuer=self.keys.key_id,audience=device["identity_id"])
                self.assertEqual(hello["channel_id"],channel);self.assertEqual(hello["data"]["type"],"hello")
                self.assertIs(hello["data"]["control_paused"],False)
                headers={key.decode().lower():value.decode() for key,value in ws.extra_headers}
                self.assertIn("x-monica-response",headers)
                now=int(time.time());message={"iss":device["identity_id"],"aud":self.keys.key_id,"iat":now,"exp":now+60,"jti":str(uuid.uuid4()),"channel_id":channel,"data":{"type":"ping","nonce":"synthetic"}}
                packet=sign(self.client_key,"monica-ws+jwt",device["identity_id"],message);ws.send_text(packet)
                pong=verify(ws.receive_text(),self.keys.signing.public_key(),"monica-ws+jwt",self.keys.key_id,WS,issuer=self.keys.key_id,audience=device["identity_id"])
                self.assertEqual(pong["data"]["type"],"pong")
                self.store.pause(self.user,device["device_id"],True)
                policy=verify(ws.receive_text(),self.keys.signing.public_key(),"monica-ws+jwt",self.keys.key_id,WS,issuer=self.keys.key_id,audience=device["identity_id"])
                self.assertEqual(policy["data"],{"type":"control_policy","protocol":"monica.executor.v1","control_paused":True})
                self.store.pause(self.user,device["device_id"],False)
                policy=verify(ws.receive_text(),self.keys.signing.public_key(),"monica-ws+jwt",self.keys.key_id,WS,issuer=self.keys.key_id,audience=device["identity_id"])
                self.assertIs(policy["data"]["control_paused"],False)
                fresh=dict(message,jti=str(uuid.uuid4()))
                ws.send_text(sign(self.client_key,"monica-ws+jwt",device["identity_id"],fresh))
                no_repeat=verify(ws.receive_text(),self.keys.signing.public_key(),"monica-ws+jwt",self.keys.key_id,WS,issuer=self.keys.key_id,audience=device["identity_id"])
                self.assertEqual(no_repeat["data"]["type"],"pong")
                ws.send_text(packet)
                from starlette.websockets import WebSocketDisconnect
                with self.assertRaises(WebSocketDisconnect):ws.receive_text()

    def test_console_origin_csrf_session_headers_and_recovery_preserve_data(self):
        with self.context() as client:
            response=client.get("/api/console/session");self.assertEqual(response.status_code,200)
            self.assertEqual(response.headers["cache-control"],"no-store");self.assertIn("frame-ancestors 'none'",response.headers["content-security-policy"])
            self.assertEqual(client.post("/api/console/device-invitations",json={"name":"test","allowed_packages":["com.tencent.mm"]}).status_code,403)
            self.assertEqual(client.post("/api/console/device-invitations",json={"name":"test","allowed_packages":["com.tencent.mm"]},headers=self.console_headers()).status_code,200)
            self.assertEqual(client.get("/api/console/devices").json()["devices"][0]["device_id"],"legacy-phone")
            self.assertEqual(client.get("/api/console/devices").json()["devices"][0]["connection_type"],"legacy")
            install=str(uuid.uuid4())
            enrolled=self.db.claim({"protocol":"monica.executor.v1","pairing_code":self.legacy["pairing_code"],"install_id":install,"device_name":"Synthetic legacy"})
            token=self.db.exchange({"protocol":"monica.executor.v1","device_id":"legacy-phone","device_credential":enrolled["device_credential"]})["access_token"]
            _,hello=self.db.connect_device(token)
            self.db.set_capabilities(token,hello["connection_generation"],{"type":"capabilities","protocol":"monica.executor.v1","commands":["capture"],"permissions":{},"install_id":install,"execution_epoch":1})
            lease=self.db.acquire(self.legacy["agent_key"],"legacy-phone",{"job_id":"legacy-log","target_package":"com.tencent.mm","ttl_ms":30000})
            now=now_ms()
            self.db.submit(self.legacy["agent_key"],"legacy-phone",{"protocol":"monica.executor.v1","command_id":str(uuid.uuid4()),"device_id":"legacy-phone","session_id":lease["session_id"],"issued_at_ms":now,"expires_at_ms":now+30000,"name":"capture","parameters":{},"preconditions":{}})
            self.assertEqual(client.get("/api/console/logs").json()["items"][0]["agent_name"],"历史 Agent")
            setup=self.store.initialize(reissue=True);self.assertTrue(self.store.setup_required())
            self.assertEqual(client.get("/api/console/session").status_code,401)
            blocked=client.post("/api/console/login",json={"username":"test-owner","password":"SyntheticPassphrase123"},headers={"Origin":"http://testserver"})
            self.assertEqual(blocked.status_code,401);self.assertEqual(blocked.json()["error"]["code"],"invalid_login")
            with self.db.connect() as c:c.execute("UPDATE console_setup SET expires_at_ms=%s WHERE consumed=false",(now_ms()-1000,))
            self.assertTrue(self.store.setup_required())
            self.assertEqual(client.post("/api/console/login",json={"username":"test-owner","password":"SyntheticPassphrase123"},headers={"Origin":"http://testserver"}).status_code,401)
            setup=self.store.initialize(reissue=True)
            response=client.post("/api/console/setup",json={"setup_token":setup["setup_token"],"username":"new-owner","password":"NewSyntheticPassphrase123"},headers={"Origin":"http://testserver"})
            self.assertEqual(response.status_code,200,response.text)
            self.assertFalse(self.store.setup_required())
            self.assertEqual(len(client.get("/api/console/devices").json()["devices"]),1)
            self.assertTrue(self.store.initialize().get("no_op"))
            self.assertEqual(ProductKeys(Path(self.private.name)/"keys").key_id,self.keys.key_id)

    def test_pause_and_console_capture_respect_lease_and_permissions(self):
        device=self.store.register(self.registration(self.invite())[0]);actor=TrustedCredential(device["identity_id"])
        _,hello=self.db.connect_device(actor)
        self.db.set_capabilities(actor,hello["connection_generation"],{"type":"capabilities","protocol":"monica.executor.v1","commands":["capture"],"permissions":{"accessibility":True,"foreground_package":"com.monica.agent"},"install_id":self.store.identity(device["identity_id"])["install_id"],"execution_epoch":1})
        result=self.store.capture(self.user,device["device_id"]);self.assertEqual(result["execution_status"],"accepted")
        kinds={row["device_id"]:row["connection_type"] for row in self.store.devices(self.user)["devices"]}
        self.assertEqual(kinds["legacy-phone"],"legacy");self.assertEqual(kinds[device["device_id"]],"rsa")
        self.assertEqual(self.store.logs(self.user,{})["items"][0]["agent_name"],"工作台")
        with self.assertRaises(RelayError) as conflict:self.store.capture(self.user,device["device_id"])
        self.assertEqual(conflict.exception.code,"lease_conflict")
        self.store.pause(self.user,device["device_id"],True)
        with self.assertRaises(RelayError) as paused:self.store.capture(self.user,device["device_id"])
        self.assertEqual(paused.exception.code,"control_paused")
        self.store.pause(self.user,device["device_id"],False)
        self.db.set_capabilities(actor,hello["connection_generation"],{"type":"capabilities","protocol":"monica.executor.v1","commands":["capture"],"permissions":{"accessibility":True},"install_id":self.store.identity(device["identity_id"])["install_id"],"execution_epoch":1})
        with self.assertRaises(RelayError) as unknown:self.store.capture(self.user,device["device_id"])
        self.assertEqual(unknown.exception.code,"wrong_foreground")

    def test_concurrent_invitation_use_one_identity_and_no_grant_duplication(self):
        invite=self.invite();first,raw,_=self.registration(invite);second,_,_=self.registration(invite,raw=raw)
        with concurrent.futures.ThreadPoolExecutor(2) as pool:values=list(pool.map(self.store.register,[first,second]))
        self.assertEqual(values[0]["identity_id"],values[1]["identity_id"])
        with self.db.connect() as c:self.assertEqual(one(c,"SELECT count(*) AS n FROM product_identities")["n"],1)

    def test_nonce_atomic_and_signed_png_current_grant(self):
        device=self.store.register(self.registration(self.invite())[0])
        agent=self.store.register(self.registration(self.invite("agent",[device["device_id"]],"read"),"agent")[0])
        proof,_=self.request_proof(agent["identity_id"],"GET","/v1/devices")
        def attempt():
            try:self.store.authenticate(proof,"GET","/v1/devices",b"");return "accepted"
            except RelayError as error:return error.code
        with concurrent.futures.ThreadPoolExecutor(2) as pool:self.assertEqual(sorted(pool.map(lambda _:attempt(),range(2))),["accepted","replay"])
        def chunk(kind,data):return struct.pack(">I",len(data))+kind+data+struct.pack(">I",zlib.crc32(kind+data)&0xffffffff)
        png=b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR",struct.pack(">IIBBBBB",1,1,8,6,0,0,0))+chunk(b"IDAT",zlib.compress(b"\0\0\0\0\xff"))+chunk(b"IEND",b"")
        frame=str(uuid.uuid4());path="/v1/device/artifacts?frame_id="+frame+"&frame_sha256="+digest(png)+"&package=com.tencent.mm";proof,jti=self.request_proof(device["identity_id"],"POST",path,png)
        with self.context() as client:
            response=client.post(path,content=png,headers={"Authorization":"MonicaRSA "+proof,"Content-Type":"image/png"})
            self.assertEqual(response.status_code,201,response.text);self.response_proof(response,device["identity_id"],jti)
            tampered,_=self.request_proof(device["identity_id"],"POST",path,png)
            self.assertEqual(client.post(path.replace("package=com.tencent.mm","package=com.monica.agent"),content=png,headers={"Authorization":"MonicaRSA "+tampered,"Content-Type":"image/png"}).status_code,401)
            unsigned_metadata,_=self.request_proof(device["identity_id"],"POST",path,png)
            self.assertEqual(client.post(path,content=png,headers={"Authorization":"MonicaRSA "+unsigned_metadata,"Content-Type":"image/png","X-Artifact-Package":"com.monica.agent"}).status_code,422)
            artifact=response.json()["artifact_id"];path="/v1/devices/"+device["device_id"]+"/artifacts/"+artifact
            proof,jti=self.request_proof(agent["identity_id"],"GET",path)
            downloaded=client.get(path,headers={"Authorization":"MonicaRSA "+proof});self.assertEqual(downloaded.content,png);self.response_proof(downloaded,agent["identity_id"],jti)
            self.assertEqual(client.get("/api/console/artifacts/"+artifact).content,png)
        principal=self.store.identity(agent["identity_id"])["principal_id"]
        self.db.update_grant(principal,device["device_id"],[],["device.read","screen.read"])
        proof,jti=self.request_proof(agent["identity_id"],"GET",path)
        with self.context() as client:
            denied=client.get(path,headers={"Authorization":"MonicaRSA "+proof});self.assertEqual(denied.status_code,403);self.response_proof(denied,agent["identity_id"],jti)


class CryptoTests(unittest.TestCase):
    def test_official_interop_vectors_and_ws_capacity(self):
        from cryptography.hazmat.primitives import serialization
        root=Path("integrations/phone-executor/tests/vectors")
        if not (root/"vectors.json").is_file():self.skipTest("Shared vectors not available")
        vectors=json.loads((root/"vectors.json").read_text())
        # Pure primitive checks are supplied alongside semantic real-PG tests.
        keys=json.loads((root/"test-only-keys.json").read_text())
        self.assertIs(keys["TEST_ONLY"],True)
        private={name:serialization.load_der_private_key(unb64(value),password=None) for name,value in keys["pkcs8_der_b64"].items()}
        server=private["server-signing"].public_key();client=private["client"].public_key()
        self.assertEqual(fingerprint(server),vectors["server_key_id"]);self.assertEqual(fingerprint(client),vectors["client_key_id"])
        plaintext=private["server-encryption"].decrypt(unb64(vectors["invitation_ciphertext"]),padding.OAEP(mgf=padding.MGF1(hashes.SHA256()),algorithm=hashes.SHA256(),label=None))
        self.assertEqual(plaintext,unb64(vectors["invitation_plaintext_b64"]))
        with mock.patch("monica_relay.auth_v2.time.time",return_value=vectors["now"]):
            registration=verify(vectors["registration_proof"],client,"monica-register+jwt",vectors["client_key_id"],REGISTER,issuer=vectors["client_key_id"],audience=vectors["server_key_id"])
            self.assertEqual(registration["body_sha256"],digest(unb64(vectors["registration_b64"])))
            request=verify(vectors["request_proof"],client,"monica-request+jwt",vectors["identity_id"],REQUEST,issuer=vectors["identity_id"],audience=vectors["server_key_id"])
            self.assertEqual(request["htu"],vectors["request_path"]);self.assertEqual(request["body_sha256"],digest(unb64(vectors["request_body_b64"])))
            response=verify(vectors["response_proof"],server,"monica-response+jwt",vectors["server_key_id"],BASE|{"request_jti","status","body_sha256"},issuer=vectors["server_key_id"],audience=vectors["identity_id"])
            self.assertEqual(response["body_sha256"],digest(unb64(vectors["response_body_b64"])))
            verify(vectors["ws_proof"],server,"monica-ws+jwt",vectors["server_key_id"],WS,issuer=vectors["server_key_id"],audience=vectors["identity_id"])
            bootstrap=verify(vectors["bootstrap_proof"],server,"monica-bootstrap+jwt",vectors["server_key_id"],BASE|{"body_sha256"},issuer=vectors["server_key_id"],audience="monica-bootstrap")
            self.assertEqual(bootstrap["body_sha256"],digest(unb64(vectors["profile_b64"])))
        replay=ChannelReplay()
        for _ in range(4096):replay.consume({"jti":str(uuid.uuid4()),"exp":int(time.time())+60})
        with self.assertRaises(RelayError):replay.consume({"jti":str(uuid.uuid4()),"exp":int(time.time())+60})
