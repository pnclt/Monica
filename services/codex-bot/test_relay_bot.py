import contextlib
import io
import json
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest import mock
import uuid

import relay_bot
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


class ReconnectionLoopTests(unittest.TestCase):
    def setUp(self):
        self.folder=tempfile.TemporaryDirectory();self.addCleanup(self.folder.cleanup)
        self.backend=Backend();self.client=ClientFixture()
        self.client.profile=mock.Mock(return_value={'identity_id':'synthetic-bot'})
        self.runner=Runner(Path(self.folder.name)/'state',direct=True,ca_file=Path('synthetic-ca.pem'),
                           backend_factory=lambda model,timeout:self.backend)
        self.clock=0;self.sleeps=[];self.output=io.StringIO()
        self.private_error='SYNTHETIC_PRIVATE_BOOTSTRAP_URL_KEY_AND_EXCEPTION'

    def events(self):return [json.loads(line) for line in self.output.getvalue().splitlines() if line]

    def sleep(self,seconds):
        self.sleeps.append(seconds);self.clock+=seconds
        if len(self.sleeps)>6:raise AssertionError('Loop failed to stop within the synthetic bounded schedule')

    def main(self,from_state,authenticated,once=False):
        args=['relay_bot.py','--state-dir',str(self.runner.state)]+(['--once'] if once else [])
        with mock.patch.object(relay_bot.sys,'argv',args),mock.patch.object(relay_bot,'Runner',return_value=self.runner), \
             mock.patch.object(relay_bot.Client,'from_state',side_effect=from_state) as factory, \
             mock.patch.object(self.runner,'authenticated',side_effect=authenticated), \
             mock.patch.object(relay_bot.time,'monotonic',side_effect=lambda:self.clock), \
             mock.patch.object(relay_bot.time,'sleep',side_effect=self.sleep), \
             mock.patch.object(relay_bot.rsa_auth,'state_lock',side_effect=lambda path:contextlib.nullcontext()), \
             mock.patch.object(relay_bot.rsa_auth,'initialize') as initialize,contextlib.redirect_stdout(self.output):
            result=relay_bot.main()
        initialize.assert_not_called()
        self.assertNotIn(self.private_error,self.output.getvalue())
        self.assertTrue(all(type(event.get('at_ms')) is int and event['at_ms']>0 for event in self.events()))
        return result,factory

    def idle_then_lose_login(self,method,path,payload=None,**kwargs):
        self.client.calls.append((method,path,payload));self.clock=31
        return {'job':None,'server_time_ms':int(time.time()*1000)}

    def test_startup_bootstrap_failure_reconnects_then_reports_login_loss(self):
        self.client.request=self.idle_then_lose_login
        result,factory=self.main([relay_bot.rsa_auth.AuthError(self.private_error),self.client,self.client],[True,False])
        self.assertEqual(result,1);self.assertEqual(factory.call_count,3)
        self.assertEqual(self.sleeps,[3,1]);self.client.profile.assert_called_once()
        self.assertEqual([event['event'] for event in self.events()],['connection_error','ready','not_ready'])
        self.assertEqual(self.events()[0]['code'],'bot_bootstrap_unavailable')
        self.assertEqual(self.events()[-1]['code'],'codex_login_required')
        for call in factory.call_args_list:
            self.assertEqual(call.args,(self.runner.state,))
            self.assertEqual(call.kwargs,{'ca_file':Path('synthetic-ca.pem'),'direct':True})

    def test_bootstrap_failure_between_polls_recovers_without_model_work(self):
        def poll(method,path,payload=None,**kwargs):
            self.client.calls.append((method,path,payload))
            if len(self.client.calls)==2:self.clock=31
            return {'job':None,'server_time_ms':int(time.time()*1000)}
        self.client.request=poll
        result,factory=self.main([self.client,self.client,relay_bot.rsa_auth.AuthError(self.private_error),self.client],[True,False])
        self.assertEqual(result,1);self.assertEqual(factory.call_count,4)
        self.assertEqual(len(self.client.calls),2);self.assertEqual(self.backend.calls,[])
        self.assertEqual(self.sleeps,[1,3,1])
        self.assertEqual(sum(event['event']=='connection_error' for event in self.events()),1)

    def test_startup_profile_connection_failure_uses_the_same_retry_interval(self):
        self.client.profile.side_effect=[RelayError(self.private_error,'http_error',503),{'identity_id':'synthetic-bot'}]
        self.client.request=self.idle_then_lose_login
        result,factory=self.main([self.client,self.client,self.client],[True,False])
        self.assertEqual(result,1);self.assertEqual(self.sleeps,[3,1])
        self.assertEqual(self.client.profile.call_count,2)
        self.assertEqual(sum(event['event']=='ready' for event in self.events()),1)

    def test_once_bootstrap_failure_is_nonzero_without_retry(self):
        result,factory=self.main([relay_bot.rsa_auth.AuthError(self.private_error)],[True],once=True)
        self.assertEqual(result,1);self.assertEqual(factory.call_count,1);self.assertEqual(self.sleeps,[])
        self.client.profile.assert_not_called();self.assertEqual(self.client.calls,[])

    def test_once_profile_failure_is_nonzero_without_retry(self):
        self.client.profile.side_effect=RelayError(self.private_error,'http_error',503)
        result,_=self.main([self.client],[True],once=True)
        self.assertEqual(result,1);self.assertEqual(self.sleeps,[]);self.assertEqual(self.client.calls,[])

    def test_pin_acl_and_signature_failures_remain_closed_without_reinitialization(self):
        for detail in ('Pinned server key mismatch','Cannot restrict private-state permissions','Invalid bootstrap signature'):
            with self.subTest(detail=detail):
                self.output=io.StringIO()
                result,factory=self.main([relay_bot.rsa_auth.AuthError(detail+' '+self.private_error)],[True],once=True)
                self.assertEqual(result,1);self.assertEqual(factory.call_count,1)
                self.assertEqual(self.client.calls,[])
                self.assertEqual(self.events()[0]['code'],'bot_bootstrap_unavailable')
                self.assertNotIn(detail,self.output.getvalue())

    def test_missing_cli_login_stops_before_bootstrap(self):
        result,factory=self.main([], [False])
        self.assertEqual(result,1);factory.assert_not_called();self.assertEqual(self.sleeps,[])
        self.assertEqual(self.events()[0]['event'],'not_ready')

    def test_pending_result_survives_bootstrap_failure_without_recomputation(self):
        job={'job_id':str(uuid.uuid4()),'claim_token':'synthetic-claim-token-only','expires_at_ms':int(time.time()*1000)+90000}
        self.runner.save(job)
        def request(method,path,payload=None,**kwargs):
            self.client.calls.append((method,path,payload));self.clock=31
            self.assertTrue(path.endswith('/result'))
            return {'accepted':True}
        self.client.request=request
        result,_=self.main([self.client,relay_bot.rsa_auth.AuthError(self.private_error),self.client],[True,False])
        self.assertEqual(result,1);self.assertEqual(self.sleeps,[3]);self.assertEqual(self.backend.calls,[])
        self.assertFalse(self.runner.pending.exists());self.assertEqual(len(self.client.calls),1)
        self.assertEqual(self.client.calls[0][2]['error_code'],'bot_interrupted_no_replay')
        self.assertEqual(self.client.calls[0][2]['action'],{})

    def test_saved_pending_result_retries_exact_payload_after_bootstrap_recovers(self):
        payload={'claim_token':'synthetic-claim-token-only','action':{'action':'feedback','text':'Synthetic saved response'},
                 'usage':{'total_tokens':13},'error_code':None}
        self.runner.save({'job_id':str(uuid.uuid4()),'claim_token':payload['claim_token'],
                          'expires_at_ms':int(time.time()*1000)+90000,'result':payload})
        def request(method,path,value=None,**kwargs):
            self.client.calls.append((method,path,value));self.clock=31
            self.assertTrue(path.endswith('/result'));return {'accepted':True}
        self.client.request=request
        result,_=self.main([self.client,relay_bot.rsa_auth.AuthError(self.private_error),self.client],[True,False])
        self.assertEqual(result,1);self.assertEqual(self.backend.calls,[])
        self.assertEqual(self.client.calls[0][2],payload);self.assertFalse(self.runner.pending.exists())
        self.assertNotIn(payload['claim_token'],self.output.getvalue())
        self.assertNotIn(payload['action']['text'],self.output.getvalue())


if __name__=='__main__':unittest.main()
