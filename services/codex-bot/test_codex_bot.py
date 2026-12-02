import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from starlette.testclient import TestClient
from monica_codex_bot import create_app, normalized_messages, BotBackend


class FakeBackend:
    def __init__(self):self.calls=[]
    def reply(self,**kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(text='{"action":"finish","reason":"synthetic"}',usage={'input_tokens':10,'output_tokens':5})


class BotTests(unittest.TestCase):
    def setUp(self):
        self.directory=tempfile.TemporaryDirectory();self.backend=FakeBackend()
        self.client=TestClient(create_app({'api_key':'synthetic-test-key-not-a-real-credential','private_dir':self.directory.name},self.backend))
        self.headers={'Authorization':'Bearer synthetic-test-key-not-a-real-credential'}

    def tearDown(self):self.directory.cleanup()

    def test_auth_and_actual_messages_forwarded_without_shared_thread(self):
        body={'model':'codex','messages':[{'role':'system','content':'Only summarize'},{'role':'user','content':'Synthetic notification'}],'response_format':{'type':'json_object'}}
        self.assertEqual(self.client.post('/v1/chat/completions',json=body).status_code,401)
        result=self.client.post('/v1/chat/completions',json=body,headers=self.headers)
        self.assertEqual(result.status_code,200)
        self.assertEqual(json.loads(result.json()['choices'][0]['message']['content'])['action'],'finish')
        call=self.backend.calls[0];self.assertIsNone(call['thread_id'])
        self.assertEqual(json.loads(call['text'])['messages'],body['messages'])
        self.assertFalse(list(Path(self.directory.name).iterdir()))

    def test_remote_images_streaming_and_extra_execution_fields_rejected(self):
        common={'model':'codex','messages':[{'role':'user','content':'hello'}]}
        for body in [{**common,'stream':True},{**common,'tools':[{'shell':'rm'}]},{**common,'messages':[{'role':'user','content':[{'type':'image_url','image_url':{'url':'http://127.0.0.1/private'}}]}]}]:
            self.assertEqual(self.client.post('/v1/chat/completions',json=body,headers=self.headers).status_code,422)
        self.assertEqual(self.backend.calls,[])

    def test_login_unavailable_is_not_ready(self):
        with patch('monica_codex_bot.subprocess.run',return_value=SimpleNamespace(returncode=1)):
            r=self.client.get('/health',headers=self.headers)
        self.assertEqual(r.status_code,503);self.assertFalse(r.json()['ready'])
        self.assertEqual(self.client.get('/health').status_code,401)

    def test_non_json_output_is_not_success(self):
        with patch.object(self.backend,'reply',return_value=SimpleNamespace(text='I clicked the phone',usage={})):
            r=self.client.post('/v1/chat/completions',json={'model':'codex','messages':[{'role':'user','content':'hello'}]},headers=self.headers)
        self.assertEqual(r.status_code,422)

    def test_configured_model_is_an_argument_and_shell_stays_disabled(self):
        command=BotBackend('codex',120,'a-model-id').command(None,[])
        self.assertEqual(command[command.index('--model')+1],'a-model-id')
        self.assertLess(command.index('--model'),command.index('--'))
        self.assertIn('features.shell_tool=false',command)
        self.assertNotIn('--dangerously-bypass-approvals-and-sandbox',command)


if __name__=='__main__':unittest.main()
