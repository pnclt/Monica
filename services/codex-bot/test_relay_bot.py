import json
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
import uuid

from relay_bot import Runner,RelayError


class Backend:
    def __init__(self):self.calls=[]
    def reply(self,**kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(text='{"action":"feedback","text":"Synthetic feedback"}',usage={'input_tokens':10,'output_tokens':3})


class ClientFixture:
    def __init__(self):self.calls=[];self.fail=False
    def request(self,method,path,payload=None,**kwargs):
        self.calls.append((method,path,payload))
        if self.fail:raise RelayError('Synthetic uncertain transport','http_error',503,True)
        if path.endswith('/result'):return {'accepted':True}
        return {'job':None,'server_time_ms':int(time.time()*1000)}


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.folder=tempfile.TemporaryDirectory();self.backend=Backend();self.client=ClientFixture()
        self.runner=Runner(Path(self.folder.name)/'state',backend_factory=lambda model,timeout:self.backend)
        self.runner.factory=lambda:self.client

    def tearDown(self):self.folder.cleanup()

    def job(self):
        return {'job_id':str(uuid.uuid4()),'claim_token':'synthetic-claim-token-only','model':'codex','expires_at_ms':int(time.time()*1000)+90000,'messages':[{'role':'system','content':'Synthetic role'},{'role':'user','content':'Synthetic notification'}]}

    def test_model_has_full_context_but_no_phone_command_path(self):
        job=self.job();self.runner.process(self.client,job,int(time.time()*1000))
        self.assertEqual(len(self.backend.calls),1)
        self.assertEqual(json.loads(self.backend.calls[0]['text'])['messages'],job['messages'])
        self.assertIsNone(self.backend.calls[0]['thread_id'])
        self.assertEqual(len(self.client.calls),1);self.assertTrue(self.client.calls[0][1].endswith('/result'))
        self.assertEqual(self.client.calls[0][2]['usage'],{'prompt_tokens':10,'completion_tokens':3,'total_tokens':13})
        self.assertFalse(self.runner.pending.exists())

    def test_interrupted_turn_is_not_recomputed(self):
        job=self.job();self.runner.save({key:job[key] for key in ['job_id','claim_token','expires_at_ms']})
        self.assertEqual(self.runner.once(),'recovered');self.assertEqual(self.backend.calls,[])
        self.assertEqual(self.client.calls[0][2]['error_code'],'bot_interrupted_no_replay')
        self.assertEqual(self.client.calls[0][2]['action'],{})

    def test_lost_ack_reuses_exact_result_without_rerunning_model(self):
        job=self.job();self.client.fail=True
        with self.assertRaises(RelayError):self.runner.process(self.client,job,int(time.time()*1000))
        self.assertTrue(self.runner.pending.exists());original=self.client.calls[0][2]
        self.client.fail=False;self.assertEqual(self.runner.once(),'recovered')
        self.assertEqual(len(self.backend.calls),1);self.assertEqual(self.client.calls[1][2],original)

    def test_expired_job_never_invokes_model(self):
        job=self.job();self.runner.process(self.client,job,job['expires_at_ms'])
        self.assertEqual(self.backend.calls,[])
        self.assertEqual(self.client.calls[0][2]['error_code'],'bot_job_expired')


if __name__=='__main__':unittest.main()
