"""Real local RSA/HTTP harness with PUBLIC TEST-ONLY keys; no phone or live identities."""
import base64
import copy
import json
from pathlib import Path
import shutil
import tempfile
import threading
import time
import unittest
import uuid
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from unittest.mock import patch

from test_client import AUTH,CLIENT_KEY,SERVER_KEY,PIN,IDENTITY_ID,VECTORS,phone,identity,lease,observation
from cryptography.hazmat.primitives import hashes,serialization
from cryptography.hazmat.primitives.asymmetric import padding

ENC=serialization.load_der_private_key(AUTH.unb64(json.loads((VECTORS/'test-only-keys.json').read_text())['pkcs8_der_b64']['server-encryption']),password=None)


class FakeProduct:
    def __init__(self):
        self.bad=None;self.registered=None;self.register_posts=0;self.requests=[];self.drop_registration=False
        owner=self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def reply(self,status,raw,aud=None,jti=None):
                self.send_response(status)
                if aud:
                    now=int(time.time());claims={'iss':PIN,'aud':aud,'iat':now,'exp':now+45,'jti':str(uuid.uuid4()),'request_jti':jti,'status':status,'body_sha256':AUTH.sha(raw)}
                    if owner.bad=='aud':claims['aud']='someone-else'
                    if owner.bad=='status':claims['status']=201
                    if owner.bad=='request':claims['request_jti']=str(uuid.uuid4())
                    if owner.bad=='expired':claims['iat']=now-100;claims['exp']=now-55
                    if owner.bad=='body':claims['body_sha256']='0'*64
                    if owner.bad!='unsigned':self.send_header('X-Monica-Response',AUTH.sign(SERVER_KEY,'monica-response+jwt',PIN,claims))
                self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
            def do_GET(self):
                if self.path=='/monica/v2/identity':
                    now=int(time.time());profile={'server_key_id':PIN,'signing_public_key':AUTH.public_pem(SERVER_KEY),'encryption_public_key':AUTH.public_pem(ENC),'server_time_ms':now*1000}
                    raw=AUTH.json_bytes(profile)
                    proof=AUTH.sign(SERVER_KEY,'monica-bootstrap+jwt',PIN,{'iss':PIN,'aud':'monica-bootstrap','iat':now,'exp':now+45,'jti':str(uuid.uuid4()),'body_sha256':AUTH.sha(raw)})
                    if owner.bad=='profile':profile['server_time_ms']+=1000;raw=AUTH.json_bytes(profile)
                    self.reply(200,AUTH.json_bytes({'protocol':AUTH.AUTH_PROTOCOL,'profile_b64':AUTH.b64(raw),'proof':proof}));return
                self.business()
            def do_POST(self):
                if self.path!='/monica/v2/register':self.business();return
                value=AUTH.parse(self.rfile.read(int(self.headers['Content-Length'])));regraw=AUTH.unb64(value['registration_b64']);reg=AUTH.parse(regraw);pub=AUTH.public_key(reg['public_key']);fp=AUTH.fingerprint(pub)
                claims=AUTH.verify(value['proof'],pub,'monica-register+jwt',fp,fp,PIN)
                ciphertext=AUTH.unb64(value['invitation_ciphertext']);plain=AUTH.parse(ENC.decrypt(ciphertext,padding.OAEP(mgf=padding.MGF1(hashes.SHA256()),algorithm=hashes.SHA256(),label=None)))
                assert plain=={'token':'TEST-INVITATION','registration_sha256':AUTH.sha(regraw)}
                assert claims['body_sha256']==AUTH.sha(regraw) and claims['invitation_sha256']==AUTH.sha(ciphertext)
                owner.register_posts+=1
                digest=(fp,AUTH.sha(regraw))
                if owner.registered and owner.registered!=digest:
                    self.reply(409,AUTH.json_bytes({'error':{'code':'invitation_used'}}),fp,claims['jti']);return
                owner.registered=digest
                if owner.drop_registration:
                    owner.drop_registration=False;self.close_connection=True;return
                result={'protocol':AUTH.AUTH_PROTOCOL,'identity_id':IDENTITY_ID,'role':'agent','account_id':'test-owner','device_id':None,'allowed_packages':['com.monica.agent'],'capabilities':['device.read','screen.read'],'server_key_id':PIN,'server_time_ms':int(time.time()*1000)}
                self.reply(201,AUTH.json_bytes(result),fp,claims['jti'])
            def business(self):
                raw=self.rfile.read(int(self.headers.get('Content-Length','0')));header=self.headers.get('Authorization','')
                assert header.startswith('MonicaRSA ') and 'Bearer' not in header
                claims=AUTH.verify(header[10:],CLIENT_KEY.public_key(),'monica-request+jwt',IDENTITY_ID,IDENTITY_ID,PIN)
                assert claims['htu']==self.path.removeprefix('/monica') and claims['htm']==self.command and claims['body_sha256']==AUTH.sha(raw)
                owner.requests.append((self.command,self.path,raw,claims))
                if owner.bad=='signed-error':status=409;reply=AUTH.json_bytes({'error':{'code':'command_conflict','message':'PRIVATE RESPONSE BODY','retryable':False}})
                elif self.path.endswith('/artifacts/test-png'):status=200;reply=b'\x89PNG\r\n\x1a\nTEST'
                else:status=200;reply=AUTH.json_bytes({'protocol':phone.PROTOCOL,'devices':[]})
                self.reply(status,reply,IDENTITY_ID,claims['jti'])
        self.server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
        self.base='http://127.0.0.1:%d/monica'%self.server.server_port
    def close(self):self.server.shutdown();self.server.server_close();self.thread.join(2)
    def invite(self):return {'version':2,'server_url':self.base,'server_key_id':PIN,'invitation_token':'TEST-INVITATION','role':'agent','allow_insecure_http':True}


class CryptoTests(unittest.TestCase):
    def test_frozen_interop_vectors_verify(self):
        v=json.loads((VECTORS/'vectors.json').read_text())
        self.assertEqual(AUTH.fingerprint(CLIENT_KEY),v['client_key_id']);self.assertEqual(PIN,v['server_key_id'])
        for field,key,typ,kid,issuer,aud in [('registration_proof',CLIENT_KEY.public_key(),'monica-register+jwt',v['client_key_id'],v['client_key_id'],PIN),('request_proof',CLIENT_KEY.public_key(),'monica-request+jwt',IDENTITY_ID,IDENTITY_ID,PIN),('response_proof',SERVER_KEY.public_key(),'monica-response+jwt',PIN,PIN,IDENTITY_ID),('ws_proof',SERVER_KEY.public_key(),'monica-ws+jwt',PIN,PIN,IDENTITY_ID)]:
            self.assertTrue(AUTH.verify(v[field],key,typ,kid,issuer,aud,v['now']))
        plain=ENC.decrypt(AUTH.unb64(v['invitation_ciphertext']),padding.OAEP(mgf=padding.MGF1(hashes.SHA256()),algorithm=hashes.SHA256(),label=None))
        self.assertEqual(plain,AUTH.unb64(v['invitation_plaintext_b64']))
    def test_invitation_forms_and_explicit_transport(self):
        server=FakeProduct()
        try:
            data=server.invite();code='MONICA2.'+AUTH.b64(AUTH.json_bytes(data))
            for raw in [code,AUTH.json_bytes(data),AUTH.json_bytes({'connection_code':code})]:
                with self.assertRaises(AUTH.AuthError):AUTH.invitation(raw)
                self.assertEqual(AUTH.invitation(raw,True),data)
            data['role']='device'
            with self.assertRaises(AUTH.AuthError):AUTH.invitation(data,True)
            data['role']='agent';data['allow_insecure_http']=False
            with self.assertRaises(AUTH.AuthError):AUTH.invitation(data,True)
        finally:server.close()
    def test_signature_tampering_algorithm_and_times_rejected(self):
        v=json.loads((VECTORS/'vectors.json').read_text());token=v['response_proof'];parts=token.split('.')
        for mutate in ['signature','algorithm','boolean-time','lifetime']:
            h=AUTH.parse(AUTH.unb64(parts[0]));c=AUTH.parse(AUTH.unb64(parts[1]))
            if mutate=='algorithm':h['alg']='HS256'
            if mutate=='boolean-time':c['iat']=True
            if mutate=='lifetime':c['exp']=c['iat']+61
            text=AUTH.b64(AUTH.json_bytes(h))+'.'+AUTH.b64(AUTH.json_bytes(c))
            signature=SERVER_KEY.sign(text.encode(),padding.PKCS1v15(),hashes.SHA256())
            if mutate=='signature':signature=b'X'+signature[1:]
            with self.subTest(mutate=mutate),self.assertRaises(AUTH.AuthError):AUTH.verify(text+'.'+AUTH.b64(signature),SERVER_KEY.public_key(),'monica-response+jwt',PIN,PIN,IDENTITY_ID,v['now'])
    def test_response_replay_rejected(self):
        who=identity();raw=b'png';jti=str(uuid.uuid4());now=int(time.time())
        proof=AUTH.sign(SERVER_KEY,'monica-response+jwt',PIN,{'iss':PIN,'aud':IDENTITY_ID,'iat':now,'exp':now+45,'jti':str(uuid.uuid4()),'request_jti':jti,'status':200,'body_sha256':AUTH.sha(raw)})
        who.response(proof,jti,200,raw)
        with self.assertRaises(AUTH.AuthError):who.response(proof,jti,200,raw)


class ProductHttpTests(unittest.TestCase):
    def setUp(self):self.server=FakeProduct();self.client=phone.Client(self.server.base,identity(),'pixel6',direct=True,allow_insecure_http=True)
    def tearDown(self):self.server.close()
    def test_raw_query_utf8_body_and_response_are_bound(self):
        self.client.request('POST','/v1/devices/pixel6/test?after=a%2Fb%20c',{'text':'浣犲ソ馃檪'})
        _,path,raw,claims=self.server.requests[0]
        self.assertEqual(path,'/monica/v1/devices/pixel6/test?after=a%2Fb%20c');self.assertIn('浣犲ソ馃檪'.encode(),raw)
        self.assertEqual(claims['htu'],'/v1/devices/pixel6/test?after=a%2Fb%20c')
    def test_unsigned_tampered_or_misbound_response_never_consumed_or_retried(self):
        for bad in ['unsigned','aud','status','request','expired','body']:
            self.server.bad=bad;before=len(self.server.requests)
            with self.subTest(bad=bad),self.assertRaises(phone.RelayError) as error:self.client.request('POST','/v1/devices/pixel6/commands',{})
            self.assertEqual(error.exception.code,'authentication_error');self.assertTrue(error.exception.uncertain)
            self.assertEqual(len(self.server.requests),before+1)
    def test_signed_errors_preserve_code_without_private_body(self):
        self.server.bad='signed-error'
        with self.assertRaises(phone.RelayError) as error:self.client.request('POST','/v1/devices/pixel6/commands',{})
        self.assertEqual(error.exception.code,'command_conflict');self.assertNotIn('PRIVATE RESPONSE',str(error.exception))
    def test_png_also_requires_exact_response_signature(self):
        self.assertTrue(self.client.artifact('test-png').startswith(b'\x89PNG'))
        self.server.bad='body'
        with self.assertRaises(phone.RelayError):self.client.artifact('test-png')
    def test_bootstrap_pin_and_profile_hash_must_match(self):
        transport=AUTH.Transport(self.server.base,True,direct=True)
        with self.assertRaises(AUTH.AuthError):AUTH.bootstrap(transport,'0'*64)
        self.server.bad='profile'
        with self.assertRaises(AUTH.AuthError):AUTH.bootstrap(transport,PIN)


class PrivateStateTests(unittest.TestCase):
    def test_capture_short_lease_hash_verification_and_release(self):
        png=b'\x89PNG\r\n\x1a\nTEST'
        class Device:
            device='pixel6'
            def __init__(self,bad):self.bad=bad;self.posts=0;self.releases=0
            def capabilities(self):return {'commands':['capture'],'allowed_packages':['com.monica.agent']}
            def acquire_lease(self,*args):return lease()
            def submit(self,command):self.posts+=1;self.command=command
            def wait(self,command_id,timeout,poll,on_receipt):
                receipt=observation();receipt['command_id']=command_id
                receipt['result']['frame']['sha256']='0'*64 if self.bad else AUTH.sha(png)
                on_receipt(receipt);return receipt
            def artifact(self,*args):return png
            def release_lease(self,*args):self.releases+=1
        for bad in [False,True]:
            path=Path('artifacts/phone-executor-auth-tests')/str(uuid.uuid4());path.mkdir(parents=True)
            device=Device(bad)
            try:
                with patch.object(AUTH,'protect'):
                    if bad:
                        with self.assertRaises(phone.RelayError):phone.capture_once(device,path,None,path/'screen.png')
                        self.assertFalse((path/'screen.png').exists())
                    else:
                        self.assertEqual(phone.capture_once(device,path,None,path/'screen.png')['execution_status'],'executed')
                        self.assertEqual((path/'screen.png').read_bytes(),png)
                self.assertEqual(device.posts,1);self.assertEqual(device.releases,1)
                self.assertTrue(list((path/'receipts').glob('*-command.json')))
            finally:shutil.rmtree(path)

    def test_registration_lost_reply_recovers_same_key_and_registration(self):
        # Uses a workspace test directory and PUBLIC TEST-ONLY key; no live identity.
        path=Path('artifacts/phone-executor-auth-tests')/str(uuid.uuid4());path.mkdir(parents=True)
        (path/'agent-key.pem').write_bytes(CLIENT_KEY.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
        server=FakeProduct();server.drop_registration=True
        try:
            # Real OS ACL handling is verified separately; avoid sandbox token/ACL mutation in this harness.
            with patch.object(AUTH,'protect'):
                with self.assertRaises(AUTH.AuthError):AUTH.initialize(server.invite(),path,allow_http=True,direct=True)
                pending=(path/'pending.json').read_bytes()
                result=AUTH.initialize(server.invite(),path,name='ignored-recovery-name',allow_http=True,direct=True)
                self.assertTrue(result['registered']);self.assertEqual(server.register_posts,2)
                self.assertNotIn('TEST-INVITATION',(path/'agent.json').read_text())
                config,who,transport=AUTH.load_state(path,direct=True)
                self.assertEqual(who.identity_id,IDENTITY_ID)
                with self.assertRaises(AUTH.AuthError):AUTH.initialize(server.invite(),path,allow_http=True,direct=True)
        finally:
            server.close();shutil.rmtree(path)
