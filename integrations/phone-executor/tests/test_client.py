"""Client contract tests against an in-memory fake HTTP relay, not a phone or deployed service."""
import copy
import base64
import importlib.util
import io
import sys
import json
from pathlib import Path
import ssl
import socket
import tempfile
import threading
import time
import unittest
import urllib.parse
import uuid
from unittest.mock import patch
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PACKAGE = Path(__file__).resolve().parents[1]
ROOT = PACKAGE.parents[1]
sys.path.insert(0,str(PACKAGE/'scripts'))
spec = importlib.util.spec_from_file_location('phone_executor_client', PACKAGE/'scripts/phone.py')
phone = importlib.util.module_from_spec(spec)
spec.loader.exec_module(phone)


AUTH=phone.rsa_auth
from cryptography.hazmat.primitives import serialization
VECTORS=PACKAGE/'tests/vectors'
TEST_KEYS=json.loads((VECTORS/'test-only-keys.json').read_text())['pkcs8_der_b64']
CLIENT_KEY=serialization.load_der_private_key(AUTH.unb64(TEST_KEYS['client']),password=None)
SERVER_KEY=serialization.load_der_private_key(AUTH.unb64(TEST_KEYS['server-signing']),password=None)
PIN=AUTH.fingerprint(SERVER_KEY)
IDENTITY_ID='11111111-1111-4111-8111-111111111111'


def identity():return AUTH.Identity(CLIENT_KEY,IDENTITY_ID,PIN,SERVER_KEY.public_key())


def signed_header(handler,status,raw):
    auth=handler.headers.get('Authorization','')
    if not auth.startswith('MonicaRSA '):raise AssertionError('Missing RSA request')
    claims=AUTH.verify(auth[10:],CLIENT_KEY.public_key(),'monica-request+jwt',IDENTITY_ID,IDENTITY_ID,PIN)
    path=handler.path.removeprefix('/monica')
    assert claims['htm']==handler.command and claims['htu']==path
    assert claims['body_sha256']==AUTH.sha(getattr(handler,'raw_body',b''))
    now=int(time.time())
    token=AUTH.sign(SERVER_KEY,'monica-response+jwt',PIN,{'iss':PIN,'aud':IDENTITY_ID,'iat':now,'exp':now+45,'jti':str(uuid.uuid4()),'request_jti':claims['jti'],'status':status,'body_sha256':AUTH.sha(raw)})
    handler.send_header('X-Monica-Response',token)


def lease():
    identity = str(uuid.uuid4())
    return {'lease_id':identity,'session_id':identity,'fence':3,
            'expires_at_ms':int(time.time()*1000)+90000,'policy_version':1,
            'target_package':'com.monica.agent','allowed_packages':['com.monica.agent'],
            'capabilities':['device.read','screen.read','ui.control']}


def observation(device='pixel6'):
    return {'command_id':str(uuid.uuid4()),'device_id':device,'execution_status':'executed',
            'result':{'frame':{'frame_id':str(uuid.uuid4()),'sha256':'a'*64,'width':1080,'height':2400,
                               'package':'com.monica.agent','captured_at_ms':int(time.time()*1000),
                               'artifact_id':str(uuid.uuid4())},'execution_epoch':7,
                      'perception':{'page':'unknown','trustworthy':False}}}


class PureContractTests(unittest.TestCase):
    def test_insecure_http_requires_explicit_opt_in_and_rejects_ca(self):
        for base in ('http://relay.example/monica','http://127.0.0.1:8780/monica'):
            with self.subTest(base=base):
                with self.assertRaises(ValueError):phone.Client(base,identity())
                self.assertEqual(phone.Client(base,identity(),allow_insecure_http=True).base,base)
                with self.assertRaisesRegex(ValueError,'CA'):
                    phone.Client(base,identity(),ca_file='unused-ca.pem',allow_insecure_http=True)
        with self.assertRaises(ValueError):
            phone.Client('http://relay.example/monica',identity(),allow_insecure_http='false')
        for base in ('ftp://relay.example','http://user:secret@relay.example','http://relay.example?token=x'):
            with self.subTest(base=base),self.assertRaises(ValueError):
                phone.Client(base,identity(),allow_insecure_http=True)

    def test_legacy_bearer_credentials_are_rejected(self):
        with self.assertRaisesRegex(ValueError,'RSA v2'):
            phone.Client('https://relay.example','old-bearer-token')

    def test_packaged_schema_matches_frozen_contract(self):
        for name in ('command.schema.json','protocol.json'):
            self.assertEqual((PACKAGE/'references'/name).read_bytes(),
                             (ROOT/'contracts/phone-executor/v1'/name).read_bytes())

    def test_build_tap_uses_original_frame_and_no_agent_fence(self):
        grant,source=lease(),observation()
        value=phone.build_command('pixel6',grant,'tap',{'x':.4,'y':.5},source)
        self.assertEqual(value['session_id'],grant['lease_id'])
        self.assertNotIn('fence',value)
        self.assertEqual(value['preconditions'],{'frame_id':source['result']['frame']['frame_id'],
            'frame_sha256':'a'*64,'foreground_package':'com.monica.agent','execution_epoch':7})

    def test_nonexecuted_wrong_device_wrong_package_and_bad_frame_rejected(self):
        for change in ('not_executed','device','package','sha','epoch'):
            source=observation()
            if change=='not_executed':source['execution_status']='accepted'
            elif change=='device':source['device_id']='other'
            elif change=='package':source['result']['frame']['package']='com.tencent.mm'
            elif change=='sha':source['result']['frame']['sha256']='invalid'
            else:source['result']['execution_epoch']=0
            with self.subTest(change=change),self.assertRaises(ValueError):
                phone.build_command('pixel6',lease(),'tap',{'x':.4,'y':.5},source)

    def test_expired_lease_and_nonmatching_session_do_not_build(self):
        for change in ('expired','session'):
            grant=lease()
            if change=='expired':grant['expires_at_ms']=1
            else:grant['session_id']=str(uuid.uuid4())
            with self.subTest(change=change),self.assertRaises(ValueError):
                phone.build_command('pixel6',grant,'capture')

    def test_frozen_parameter_rules_reject_bad_or_extra_fields(self):
        cases=[('tap',{'x':1,'y':.5}),('tap',{'x':.5,'y':float('nan')}),
               ('swipe',{'x':.5,'y':.5,'end_x':.1,'end_y':.1,'duration_ms':1}),
               ('input_text',{'text':'test'}),('capture',{'code':'shell'}),
               ('arbitrary_shell',{}),('observe',{'include_content':'yes'})]
        for name,params in cases:
            with self.subTest(name=name,params=str(params)),self.assertRaises(ValueError):
                phone.build_command('pixel6',lease(),name,params,observation())

    def test_app_open_is_lease_scoped_and_command_expiry_capped(self):
        grant=lease();now=int(time.time()*1000);grant['expires_at_ms']=now+1000
        command=phone.build_command('pixel6',grant,'app.open',ttl_ms=30000,now_ms=now)
        self.assertEqual(command['parameters'],{'package':'com.monica.agent'})
        self.assertEqual(command['expires_at_ms'],grant['expires_at_ms'])
        with self.assertRaises(ValueError):phone.build_command('pixel6',grant,'app.open',{'package':'com.tencent.mm'})

    def test_background_requires_verified_target_frame_and_no_arbitrary_destination(self):
        grant,source=lease(),observation()
        command=phone.build_command('pixel6',grant,'app.background',{},source)
        self.assertEqual(command['preconditions']['frame_id'],source['result']['frame']['frame_id'])
        with self.assertRaises(ValueError):phone.build_command('pixel6',grant,'app.background',{})
        with self.assertRaises(ValueError):phone.build_command('pixel6',grant,'app.background',{'package':'other.app'},source)
        del command['preconditions']['frame_id']
        with self.assertRaises(ValueError):phone.validate_command(command,'pixel6')

    def test_payload_idempotency_identity_and_finite_json_checks(self):
        value=phone.build_command('pixel6',lease(),'capture')
        for mutate in (lambda v:v.update(device_id='other'), lambda v:v.update(fence=999),
                       lambda v:v.update(session_id=None), lambda v:v.update(issued_at_ms=True),
                       lambda v:v.update(command_id='')):
            bad=copy.deepcopy(value);mutate(bad)
            with self.assertRaises(ValueError):phone.validate_command(bad,'pixel6')
        for raw in ('{"a":1,"a":2}','{"a":NaN}','{"a":1e9999}'):
            with self.assertRaises(ValueError):phone.parse_json(raw)



class HttpContractTests(unittest.TestCase):
    def setUp(self):
        self.calls=[];self.fail_post=False;self.redirect=False;self.bad_device=False
        self.grant=lease();self.polls=0;self.pending_forever=False;self.blocked=False
        self.post_error=None
        owner=self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def reply(self,code,value):
                raw=json.dumps(value).encode();self.send_response(code)
                signed_header(self,code,raw)
                self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(raw)))
                self.end_headers();self.wfile.write(raw)
            def do_GET(self):
                owner.calls.append(('GET',self.path,self.headers.get('Authorization')))
                if owner.redirect:
                    self.send_response(302);self.send_header('Location','/credential-leak');self.end_headers();return
                if owner.blocked:
                    self.reply(403,{'error':{'code':'forbidden','message':'sensitive server internals'}});return
                if self.path.endswith('/capabilities'):
                    self.reply(200,{'protocol':phone.PROTOCOL,'commands':['capture','tap']});return
                if '/events?' in self.path:
                    self.reply(200,{'events':[],'next_cursor':'next opaque','gap':False});return
                command_id=self.path.rsplit('/',1)[-1];owner.polls+=1
                self.reply(200,{'command_id':command_id,'device_id':'other' if owner.bad_device else 'pixel6',
                    'delivery_status':'acknowledged','execution_status':'accepted' if owner.pending_forever or owner.polls==1 else 'executed','result':{},'error':None})
            def do_POST(self):
                self.raw_body=self.rfile.read(int(self.headers['Content-Length']));body=json.loads(self.raw_body)
                owner.calls.append(('POST',self.path,body))
                if owner.post_error:
                    status,code=owner.post_error
                    self.reply(status,{'error':{'code':code,'message':'sensitive fake-test-token response details','retryable':False},
                                       'debug':'private internal response'});return
                if owner.fail_post:
                    self.reply(500,{'error':{'code':'effect_unknown','message':'hidden'}});return
                if '/leases' in self.path:
                    self.reply(200,owner.grant);return
                self.reply(202,{'command_id':body.get('command_id'),'device_id':'pixel6','execution_status':'accepted'})
            def do_DELETE(self):
                owner.calls.append(('DELETE',self.path,None));self.reply(200,{'closed':True})
        self.server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
        self.client=phone.Client('http://127.0.0.1:%d'%self.server.server_port,identity(),'pixel6',direct=True,allow_insecure_http=True)
    def tearDown(self):
        self.server.shutdown();self.server.server_close();self.thread.join(timeout=2)

    def test_capability_check_then_one_submission_then_get_only_wait(self):
        command=phone.build_command('pixel6',self.grant,'capture')
        self.client.submit(command);result=self.client.wait(command['command_id'],2,.05)
        self.assertEqual(result['execution_status'],'executed')
        self.assertEqual([c[0] for c in self.calls],['GET','POST','GET','GET'])
        self.assertTrue(self.calls[0][2].startswith('MonicaRSA '))

    def test_timeout_preserves_original_id_and_does_not_resubmit(self):
        self.pending_forever=True;identity=str(uuid.uuid4())
        with self.assertRaises(phone.ReceiptWaitTimeout) as context:self.client.wait(identity,.1,.05)
        self.assertEqual(context.exception.command_id,identity);self.assertTrue(context.exception.uncertain)
        self.assertTrue(all(row[0]=='GET' for row in self.calls))

    def test_wrong_device_receipt_is_rejected(self):
        self.bad_device=True
        with self.assertRaises(phone.RelayError):self.client.result(str(uuid.uuid4()))

    def test_mutation_http_failure_is_uncertain_and_never_retried(self):
        self.client=phone.Client(self.client.base,identity(),'pixel6',direct=True,allow_insecure_http=True)
        self.fail_post=True;command=phone.build_command('pixel6',self.grant,'capture')
        with self.assertRaises(phone.RelayError) as context:self.client.submit(command)
        error=context.exception
        self.assertEqual(error.code,'effect_unknown');self.assertTrue(error.uncertain)
        self.assertEqual(error.command_id,command['command_id'])
        self.assertEqual([c[0] for c in self.calls],['GET','POST'])

    def test_signed_http_errors_preserve_paused_and_v2_codes_but_unknown_stays_generic(self):
        cases=[(409,'command_conflict','command_conflict'),(409,'control_paused','control_paused'),
               (401,'replay','replay'),(401,'signature_expired','signature_expired'),
               (401,'invalid_signature','invalid_signature'),(403,'legacy_disabled','legacy_disabled'),
               (409,'unrecognized_private_detail','http_error')]
        for status,server_code,expected in cases:
            with self.subTest(server_code=server_code):
                self.calls[:]=[];self.post_error=(status,server_code)
                command=phone.build_command('pixel6',self.grant,'capture')
                with self.assertRaises(phone.RelayError) as context:self.client.submit(command)
                error=context.exception;serialized=json.dumps(error.as_dict())
                self.assertEqual(error.code,expected);self.assertEqual(error.status,status)
                self.assertFalse(error.uncertain);self.assertEqual(error.command_id,command['command_id'])
                self.assertEqual([c[0] for c in self.calls],['GET','POST'])
                for private in ('sensitive','fake-test-token','private internal response','unrecognized_private_detail'):
                    self.assertNotIn(private,serialized)

    def test_redirect_does_not_forward_authorization(self):
        self.redirect=True
        with self.assertRaises(phone.RelayError):self.client.capabilities()
        self.assertEqual(len(self.calls),1)

    def test_prefixed_mount_redirect_is_not_followed(self):
        self.redirect=True
        self.client=phone.Client(self.client.base+'/monica',identity(),'pixel6',direct=True,allow_insecure_http=True)
        with self.assertRaises(phone.RelayError):self.client.capabilities()
        self.assertEqual(len(self.calls),1)
        self.assertEqual(self.calls[0][1],'/monica/v1/devices/pixel6/capabilities')

    def test_explicit_insecure_http_still_rejects_redirect(self):
        self.redirect=True
        client=phone.Client(self.client.base+'/monica',identity(),'pixel6',direct=True,allow_insecure_http=True)
        with self.assertRaises(phone.RelayError):client.capabilities()
        self.assertEqual(len(self.calls),1)
        self.assertEqual(self.calls[0][1],'/monica/v1/devices/pixel6/capabilities')

    def test_error_is_structured_without_server_body_or_secrets(self):
        self.blocked=True
        with self.assertRaises(phone.RelayError) as context:self.client.capabilities()
        value=context.exception.as_dict()
        self.assertEqual(value['error']['http_status'],403);self.assertEqual(value['error']['code'],'forbidden')
        self.assertNotIn('fake-test-token',json.dumps(value));self.assertNotIn('sensitive',json.dumps(value))

    def test_lease_routes_and_event_cursor_encoding(self):
        result=self.client.acquire_lease('job-1','com.monica.agent')
        self.client.renew_lease(result['lease_id']);self.client.release_lease(result['lease_id'])
        self.client.events('opaque/? a&b')
        self.assertEqual([c[0] for c in self.calls],['POST','POST','DELETE','GET'])
        self.assertEqual(self.calls[0][2],{'job_id':'job-1','target_package':'com.monica.agent','ttl_ms':90000})
        self.assertEqual(urllib.parse.parse_qs(urllib.parse.urlsplit(self.calls[-1][1]).query)['after'],['opaque/? a&b'])

    def test_transport_default_rejects_unprotected_hosts_and_url_secrets(self):
        for url in ('http://192.168.3.18:8780','http://remote.example','https://user:password@example.com','https://example.com?token=x'):
            with self.assertRaises(ValueError):phone.Client(url,identity(),'pixel6')


class DevelopmentTlsTests(unittest.TestCase):
    def test_owner_ca_is_required_and_validated_for_real_tls_handshake(self):
        tls=ROOT/'artifacts/phone-relay/dev/tls'
        if not all((tls/name).is_file() for name in ('ca.pem','server.pem','server-key.pem')):
            self.skipTest('Owner development CA not available; HTTP mocks are not TLS evidence')
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_GET(self):
                raw=json.dumps({'protocol':phone.PROTOCOL,'commands':['capture']}).encode()
                self.send_response(200);signed_header(self,200,raw);self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);context.load_cert_chain(str(tls/'server.pem'),str(tls/'server-key.pem'))
        server.socket=context.wrap_socket(server.socket,server_side=True)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            base='https://127.0.0.1:%d'%server.server_port
            with self.assertRaises(phone.RelayError):phone.Client(base,identity(),'pixel6',direct=True).capabilities()
            client=phone.Client(base,identity(),'pixel6',ca_file=tls/'ca.pem',direct=True)
            self.assertEqual(client.capabilities()['protocol'],phone.PROTOCOL)
            resolver=socket.getaddrinfo
            def resolve_wrong_hostname(host,*args,**kwargs):
                return resolver('127.0.0.1' if host=='wrong-host.invalid' else host,*args,**kwargs)
            with patch('socket.getaddrinfo',side_effect=resolve_wrong_hostname):
                wrong='https://wrong-host.invalid:%d'%server.server_port
                with self.assertRaises(phone.RelayError):
                    phone.Client(wrong,identity(),'pixel6',ca_file=tls/'ca.pem',direct=True).capabilities()
        finally:
            server.shutdown();server.server_close();thread.join(timeout=2)


class PrefixMountTests(unittest.TestCase):
    """Local prefix-stripping HTTP harness; not Nginx/ECS or physical-phone evidence."""
    def test_prefix_mount_preserves_all_rest_routes_and_binary_download(self):
        calls=[];grant=lease();prefix='/monica'
        png=base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Wl6G1EAAAAASUVORK5CYII=')
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def route(self):
                parsed=urllib.parse.urlsplit(self.path)
                raw=self.rfile.read(int(self.headers.get('Content-Length','0')));self.raw_body=raw
                calls.append((self.command,self.path,raw,self.headers.get('Authorization')))
                if not parsed.path.startswith(prefix+'/v1/'):
                    self.reply(404,{'error':{'code':'not_found'}});return
                # Model the Nginx location/proxy_pass path rewrite only.
                backend=parsed.path[len(prefix):]
                if backend=='/v1/devices':
                    result={'protocol':phone.PROTOCOL,'devices':[{'device_id':'pixel6'}]}
                elif backend.endswith('/capabilities'):
                    result={'protocol':phone.PROTOCOL,'commands':['capture']}
                elif '/leases' in backend:
                    result={'closed':True} if self.command=='DELETE' else grant
                elif backend.endswith('/commands'):
                    result={'command_id':json.loads(raw)['command_id'],'device_id':'pixel6','execution_status':'accepted'}
                elif '/commands/' in backend:
                    command_id=backend.split('/commands/',1)[1].split('/')[0]
                    result={'command_id':command_id,'device_id':'pixel6','delivery_status':'acknowledged',
                            'execution_status':'cancelled' if backend.endswith('/cancel') else 'executed','result':{},'error':None}
                elif backend.endswith('/events'):
                    result={'events':[],'next_cursor':'opaque next','gap':False}
                elif '/artifacts/' in backend:
                    self.reply(200,png,'image/png');return
                else:
                    self.reply(404,{'error':{'code':'not_found'}});return
                self.reply(200,result)
            def reply(self,status,result,content_type='application/json'):
                raw=result if isinstance(result,bytes) else json.dumps(result).encode()
                self.send_response(status);signed_header(self,status,raw);self.send_header('Content-Type',content_type)
                self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
            do_GET=do_POST=do_DELETE=route
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            for trailing_slash in ('','/'):
                with self.subTest(trailing_slash=trailing_slash):
                    client=phone.Client('http://127.0.0.1:%d%s%s'%(server.server_port,prefix,trailing_slash),
                                        identity(),'pixel6',direct=True,allow_insecure_http=True)
                    self.assertEqual(client.devices()['devices'][0]['device_id'],'pixel6')
                    self.assertEqual(client.capabilities()['commands'],['capture'])
                    current=client.acquire_lease('job-1','com.monica.agent')
                    client.renew_lease(current['lease_id'])
                    command=phone.build_command('pixel6',current,'capture')
                    self.assertEqual(client.submit(command)['command_id'],command['command_id'])
                    self.assertEqual(client.result(command['command_id'])['execution_status'],'executed')
                    self.assertEqual(client.cancel(command['command_id'])['execution_status'],'cancelled')
                    client.events('opaque/? a&b')
                    self.assertEqual(client.artifact('fixture-artifact'),png)
                    client.release_lease(current['lease_id'])
            self.assertEqual(len(calls),22)
            self.assertTrue(all(path.startswith(prefix+'/v1/') and '/monica/monica/' not in path for _,path,_,_ in calls))
            self.assertTrue(all(auth.startswith('MonicaRSA ') for _,_,_,auth in calls))
            event_paths=[path for _,path,_,_ in calls if '/events?' in path]
            self.assertEqual(len(event_paths),2)
            for path in event_paths:self.assertEqual(urllib.parse.parse_qs(urllib.parse.urlsplit(path).query)['after'],['opaque/? a&b'])
            posted=[json.loads(raw) for method,path,raw,_ in calls if method=='POST' and path.endswith('/commands')]
            self.assertEqual(len(posted),2)
            for command in posted:
                phone.validate_command(command,'pixel6')
                self.assertNotIn('fence',command)
        finally:
            server.shutdown();server.server_close();thread.join(timeout=2)


if __name__=='__main__':unittest.main()
