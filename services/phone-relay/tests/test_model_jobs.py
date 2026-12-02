"""Disposable PostgreSQL model-queue authorization and worker integration tests."""
import asyncio
import concurrent.futures
import copy
import json
import os
import time
import unittest
import uuid

from monica_relay.auth_v2 import TrustedCredential,OwnerCredential
from monica_relay.core import RelayError,canonical,now_ms
from monica_relay.db import one
from monica_relay.agent_worker import AgentWorker,validate_model,model_configured
from monica_relay.model_jobs import ModelJobs
from monica_relay.app import create_app
from starlette.testclient import TestClient
import test_managed_agents as fixtures


@unittest.skipUnless(fixtures.CONFIG.is_file() or os.environ.get('MONICA_RELAY_DATABASE_URL'),'Real PostgreSQL required')
class BrokerTests(unittest.TestCase):
    setUpClass=classmethod(fixtures.ManagedTests.setUpClass.__func__)
    tearDownClass=classmethod(fixtures.ManagedTests.tearDownClass.__func__)
    registration=fixtures.ManagedTests.registration
    request_proof=fixtures.ManagedTests.request_proof
    invite=fixtures.ManagedTests.invite
    body=fixtures.ManagedTests.body
    event=fixtures.ManagedTests.event
    tearDown=fixtures.ManagedTests.tearDown

    def setUp(self):
        fixtures.ManagedTests.setUp(self)
        self.broker=ModelJobs(self.manager.relay,self.config);self.broker.migrate();self.manager.relay.model_jobs=self.broker
        self.bot=self.store.register(self.registration(self.invite('agent',[self.device['device_id']],'read'),'agent')[0])
        self.bot_actor=TrustedCredential(self.bot['identity_id'])
        body=self.body({'provider':'codex_bot','transport':'relay','bot_identity_id':self.bot['identity_id'],'model':'codex'})
        self.agent=self.manager.save(self.user,body)
        self.manager.set_enabled(self.user,self.agent['agent_id'],True);self.event()
        self.row,self.message,self.run_id=self.manager.claim(self.agent['agent_id'])
        self.messages=[{'role':'system','content':'Only synthetic JSON planning'},{'role':'user','content':'Synthetic private task'}]

    def enqueue(self):return self.broker.enqueue(self.row,self.run_id,self.messages)[0]

    def result_body(self,job):return {'claim_token':job['claim_token'],'action':{'action':'feedback','text':'Synthetic Bot feedback'},'usage':{'prompt_tokens':3,'completion_tokens':2,'total_tokens':5},'error_code':None}

    def test_relay_profile_no_key_draft_and_current_bot_authority(self):
        self.assertTrue(self.agent['model_configured']);self.assertFalse(self.agent['model']['api_key_configured'])
        draft=validate_model({'provider':'codex_bot','transport':'relay','bot_identity_id':''});self.assertFalse(model_configured(draft,False))
        self.broker.status(self.bot_actor)
        listed=self.manager.list(self.user);self.assertTrue(listed['agents'][0]['bot_status']['online']);self.assertEqual(len(listed['bots']),1)
        self.store.revoke(self.user,self.bot['identity_id'])
        with self.assertRaises(RelayError):self.manager.live(self.agent['agent_id'])

    def test_atomic_claim_wrong_identity_idempotent_result_conflict_and_scrub(self):
        identity=self.enqueue()
        with concurrent.futures.ThreadPoolExecutor(2) as executor:values=list(executor.map(lambda _:self.broker.next(self.bot_actor),range(2)))
        jobs=[value['job'] for value in values if value['job']];self.assertEqual(len(jobs),1);job=jobs[0]
        self.assertEqual(job['job_id'],identity);self.assertEqual(job['messages'],self.messages)
        other=self.store.register(self.registration(self.invite('agent',[self.device['device_id']],'read'),'agent')[0])
        self.assertIsNone(self.broker.next(TrustedCredential(other['identity_id']))['job'])
        with self.assertRaises(RelayError) as error:self.broker.result(TrustedCredential(other['identity_id']),identity,self.result_body(job))
        self.assertEqual(error.exception.status,404)
        body=self.result_body(job);self.assertEqual(self.broker.result(self.bot_actor,identity,body),{'accepted':True});self.assertEqual(self.broker.result(self.bot_actor,identity,body),{'accepted':True})
        changed=copy.deepcopy(body);changed['action']['text']='Changed result'
        with self.assertRaises(RelayError) as error:self.broker.result(self.bot_actor,identity,changed)
        self.assertEqual(error.exception.code,'model_result_conflict')
        with self.db.connect() as c:self.assertIsNone(one(c,'SELECT messages FROM relay_model_jobs WHERE job_id=%s',(identity,))['messages'])
        self.assertIsNone(self.broker.next(self.bot_actor)['job'])

    def test_expiry_config_change_and_grant_revocation_fail_closed(self):
        identity=self.enqueue();job=self.broker.next(self.bot_actor)['job']
        with self.db.connect() as c:c.execute('UPDATE relay_model_jobs SET expires_at_ms=%s WHERE job_id=%s',(now_ms()-1,identity))
        with self.assertRaises(RelayError) as error:self.broker.result(self.bot_actor,identity,self.result_body(job))
        self.assertEqual(error.exception.code,'model_job_expired')
        self.broker.next(self.bot_actor)
        with self.db.connect() as c:self.assertIsNone(one(c,'SELECT messages FROM relay_model_jobs WHERE job_id=%s',(identity,))['messages'])
        identity=self.enqueue();job=self.broker.next(self.bot_actor)['job']
        self.manager.set_enabled(self.user,self.agent['agent_id'],False)
        with self.assertRaises(RelayError):self.broker.result(self.bot_actor,identity,self.result_body(job))
        with self.db.connect() as c:self.assertIsNone(one(c,'SELECT messages FROM relay_model_jobs WHERE job_id=%s',(identity,))['messages'])
        self.manager.set_enabled(self.user,self.agent['agent_id'],True)
        self.row=self.manager.live(self.agent['agent_id']);identity=self.enqueue();job=self.broker.next(self.bot_actor)['job']
        with self.db.connect() as c:c.execute('UPDATE grants SET revoked=true WHERE principal_id=(SELECT principal_id FROM product_identities WHERE identity_id=%s)',(self.bot['identity_id'],))
        with self.assertRaises(RelayError):self.broker.result(self.bot_actor,identity,self.result_body(job))

    def test_screen_scope_required_and_legacy_owner_rejected(self):
        with self.db.connect() as c:
            c.execute("UPDATE grants SET capabilities=ARRAY['device.read','events.read'] WHERE principal_id=(SELECT principal_id FROM product_identities WHERE identity_id=%s)",(self.bot['identity_id'],))
            with self.assertRaises(RelayError):self.broker.validate_bot(c,self.bot['identity_id'],self.user['account_id'],self.device['device_id'],['com.tencent.mm'],True)
        with self.assertRaises(RelayError):self.broker.next(TrustedCredential(self.row['identity_id']))
        with self.assertRaises(RelayError):self.broker.next(OwnerCredential(self.user['principal_id']))

    def test_worker_waits_real_queue_result_without_http_key_or_phone(self):
        # A new fresh notification is processed by the real worker. The earlier
        # claimed run deliberately remains untouched and has no model job.
        self.event('Synthetic second task')
        async def bot():
            deadline=time.monotonic()+8
            while time.monotonic()<deadline:
                value=await asyncio.to_thread(self.broker.next,self.bot_actor)
                if value['job']:
                    await asyncio.to_thread(self.broker.result,self.bot_actor,value['job']['job_id'],self.result_body(value['job']));return
                await asyncio.sleep(.05)
            raise AssertionError('No queued model job')
        async def run():await asyncio.gather(AgentWorker(self.manager).once(self.agent['agent_id']),bot())
        asyncio.run(run());run=self.manager.runs(self.user,{})['items'][0]
        self.assertEqual(run['state'],'completed');self.assertEqual(run['reason_code'],'feedback_only');self.assertEqual(run['usage']['total_tokens'],5)
        self.assertIn('waiting_bot',[value['stage'] for value in run['stages']])
        self.assertNotIn('messages',run);self.assertNotIn('claim_token',canonical(run))
        with self.db.connect() as c:
            self.assertEqual(one(c,'SELECT count(*) AS n FROM commands')['n'],0)
            self.assertEqual(one(c,'SELECT count(*) AS n FROM relay_model_jobs WHERE messages IS NOT NULL')['n'],0)

    def test_stop_waiting_clears_context_without_reissuing(self):
        async def run():
            task=asyncio.create_task(self.broker.request(self.manager,self.row,self.run_id,self.messages))
            for _ in range(100):
                status=await asyncio.to_thread(self.broker.status,self.bot_actor)
                if status['queued']:break
                await asyncio.sleep(.02)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):await task
        asyncio.run(run());self.assertIsNone(self.broker.next(self.bot_actor)['job'])
        with self.db.connect() as c:self.assertEqual(one(c,'SELECT count(*) AS n FROM relay_model_jobs WHERE messages IS NOT NULL')['n'],0)

    def test_offline_bot_is_real_wait_then_timeout_not_fake_completion(self):
        self.manager.config['managed_model_timeout_seconds']=1
        self.event('Synthetic offline Bot task');asyncio.run(AgentWorker(self.manager).once(self.agent['agent_id']))
        run=self.manager.runs(self.user,{})['items'][0]
        self.assertEqual(run['state'],'failed');self.assertEqual(run['reason_code'],'bot_model_timeout');self.assertIsNone(run['feedback'])
        self.assertIn('waiting_bot',[stage['stage'] for stage in run['stages']])
        with self.db.connect() as c:self.assertEqual(one(c,'SELECT count(*) AS n FROM relay_model_jobs WHERE messages IS NOT NULL')['n'],0)

    def test_signed_http_next_empty_status_and_nonce_replay(self):
        app=create_app(self.url,self.artifacts,product_config=self.config)
        with TestClient(app,base_url='https://testserver') as client:
            path='/v2/agent/bot/next';raw=b'{}';proof,jti=self.request_proof(self.bot['identity_id'],'POST',path,raw)
            response=client.post(path,content=raw,headers={'Authorization':'MonicaRSA '+proof,'Content-Type':'application/json'})
            self.assertEqual(response.status_code,200);self.assertIsNone(response.json()['job'])
            fixtures.fixtures.ProductTests.response_proof(self,response,self.bot['identity_id'],jti)
            replay=client.post(path,content=raw,headers={'Authorization':'MonicaRSA '+proof,'Content-Type':'application/json'})
            self.assertEqual(replay.status_code,401);self.assertEqual(replay.json()['error']['code'],'replay')
            path='/v2/agent/bot/status';proof,jti=self.request_proof(self.bot['identity_id'],'GET',path)
            response=client.get(path,headers={'Authorization':'MonicaRSA '+proof})
            self.assertEqual(response.status_code,200);self.assertTrue(response.json()['online'])
            fixtures.fixtures.ProductTests.response_proof(self,response,self.bot['identity_id'],jti)


if __name__=='__main__':unittest.main()
