"""HTTP contract tests against a local fake relay, never a real phone or cloud deployment."""
import importlib.util
import json
from pathlib import Path
import threading
import time
import unittest
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

path=Path(__file__).resolve().parents[2]/'integrations/phone-executor/scripts/phone.py'
spec=importlib.util.spec_from_file_location('phone_executor_client',path)
phone=importlib.util.module_from_spec(spec);spec.loader.exec_module(phone)


class RelayClientTests(unittest.TestCase):
    def setUp(self):
        self.calls=[];self.fail_post=False;self.redirect=False
        owner=self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def reply(self,code,value):
                raw=json.dumps(value).encode();self.send_response(code);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
            def do_GET(self):
                owner.calls.append(('GET',self.path,self.headers.get('Authorization')))
                if owner.redirect:
                    self.send_response(302);self.send_header('Location','/credential-leak');self.end_headers();return
                self.reply(200,{'protocol':phone.PROTOCOL,'commands':['capture']})
            def do_POST(self):
                body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                owner.calls.append(('POST',self.path,body))
                self.reply(500 if owner.fail_post else 202,{'command_id':body.get('command_id'),'state':'accepted'})
        self.server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
        self.client=phone.Client('http://127.0.0.1:%d'%self.server.server_port,'fake-test-token','pixel6',True)
    def tearDown(self):
        self.server.shutdown();self.server.server_close();self.thread.join(timeout=2)
    def command(self):
        now=int(time.time()*1000)
        return {'protocol':phone.PROTOCOL,'command_id':str(uuid.uuid4()),'device_id':'pixel6','session_id':str(uuid.uuid4()),'issued_at_ms':now,'expires_at_ms':now+30000,'name':'capture','parameters':{},'preconditions':{}}
    def test_authenticated_capability_check_and_single_submission(self):
        request=self.command();result=self.client.submit(request)
        self.assertEqual(result['command_id'],request['command_id'])
        self.assertEqual([r[0] for r in self.calls],['GET','POST'])
        self.assertEqual(self.calls[0][2],'Bearer fake-test-token')
        self.assertEqual(self.calls[1][2],request)
    def test_device_mismatch_and_expiry_never_reach_relay(self):
        value=self.command();value['device_id']='another-phone'
        with self.assertRaises(ValueError):self.client.submit(value)
        value=self.command();value['issued_at_ms']-=60000;value['expires_at_ms']-=60000
        with self.assertRaises(ValueError):self.client.submit(value)
        self.assertEqual(self.calls,[])
    def test_unsupported_capability_cannot_submit_action(self):
        value=self.command();value['name']='arbitrary_shell'
        with self.assertRaises(ValueError):self.client.submit(value)
        # A stricter schema may reject before discovery; either way no mutation is submitted.
        self.assertFalse(any(row[0]=='POST' for row in self.calls))
    def test_http_failure_does_not_retry_mutation(self):
        self.fail_post=True
        with self.assertRaises(ValueError):self.client.submit(self.command())
        self.assertEqual([r[0] for r in self.calls],['GET','POST'])
    def test_redirect_does_not_forward_credentials(self):
        self.redirect=True
        with self.assertRaises(ValueError):self.client.capabilities()
        self.assertEqual(len(self.calls),1)
        self.assertNotEqual(self.calls[0][1],'/credential-leak')
    def test_transport_and_json_rejections(self):
        for url in ['http://remote.example','https://user:password@example.com','https://example.com?token=x']:
            with self.assertRaises(ValueError):phone.Client(url,'token','pixel6',True)
        with self.assertRaises(ValueError):phone.parse_json('{"a":1,"a":2}')
        with self.assertRaises(ValueError):phone.parse_json('{"a":NaN}')


if __name__=='__main__':unittest.main()
