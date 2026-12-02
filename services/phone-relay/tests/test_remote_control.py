"""Real PostgreSQL checks for console control ownership and role changes."""
import asyncio
import base64
import json
from unittest import mock
import unittest
import uuid
from psycopg.types.json import Jsonb

from test_product_v2 import ProductTests as Fixture
from monica_relay.auth_v2 import TrustedCredential,OwnerCredential
from monica_relay.core import RelayError,now_ms
from monica_relay.remote import Screen


class RemoteTests(unittest.TestCase):
    setUpClass=classmethod(Fixture.setUpClass.__func__)
    tearDownClass=classmethod(Fixture.tearDownClass.__func__)
    setUp=Fixture.setUp
    tearDown=Fixture.tearDown
    context=Fixture.context
    invite=Fixture.invite
    registration=Fixture.registration
    console_headers=Fixture.console_headers

    def phone(self):
        identity=self.store.register(self.registration(self.invite())[0]);actor=TrustedCredential(identity['identity_id'])
        _,hello=self.db.connect_device(actor)
        self.db.set_capabilities(actor,hello['connection_generation'],{'type':'capabilities','protocol':'monica.executor.v1','commands':['capture','tap','swipe','back','input_text','app.open'],'permissions':{'accessibility':True,'foreground_package':'com.tencent.mm','screen_stream':True},'install_id':self.store.identity(identity['identity_id'])['install_id'],'execution_epoch':1})
        return identity['device_id'],hello['connection_generation']

    def screen(self):
        device,generation=self.phone();hub=self.app.state.relay.remote
        hub.owner_grant(self.user,device,'com.tencent.mm')
        actor=OwnerCredential(self.user['principal_id'])
        lease=self.db.acquire(actor,device,{'job_id':'remote-test','target_package':'com.tencent.mm','ttl_ms':60000})
        screen=Screen(str(uuid.uuid4()),self.user['user_id'],self.user['account_id'],device,actor,lease,generation)
        hub.sessions[screen.identity]=screen
        return hub,screen

    def test_external_role_fine_grants_and_reduction_close_lease(self):
        device,_=self.phone()
        body={'name':'Role Agent','role_prompt':'Only summarize messages','grants':[{'device_id':device,'packages':['com.tencent.mm'],'capabilities':['device.read','events.read','screen.read','ui.control']}]}
        invitation=self.store.invite(self.user,'agent',body)
        identity=self.store.register(self.registration(invitation,'agent')[0]);actor=TrustedCredential(identity['identity_id'])
        profile=self.store.profile(actor);self.assertEqual(profile['role_prompt'],body['role_prompt'])
        lease=self.db.acquire(actor,device,{'job_id':'role-test','target_package':'com.tencent.mm','ttl_ms':60000})
        body['role_prompt']='Read notifications only';body['grants'][0]['capabilities']=['device.read','events.read']
        saved=self.store.agent_policy(self.user,identity['identity_id'],body)
        self.assertEqual(saved['role_prompt'],'Read notifications only')
        self.assertNotIn('ui.control',saved['grants'][0]['capabilities'])
        with self.assertRaises(RelayError):self.db.renew(actor,device,lease['lease_id'],{'ttl_ms':30000})
        with self.assertRaises(RelayError):self.db.acquire(actor,device,{'job_id':'denied','target_package':'com.tencent.mm','ttl_ms':30000})
        body['grants'][0]['packages']=['com.monica.agent']
        with self.assertRaises(RelayError):self.store.agent_policy(self.user,identity['identity_id'],body)
        self.assertEqual(self.store.profile(actor)['role_prompt'],'Read notifications only')

    def test_remote_routes_require_session_and_csrf_and_hide_other_owner(self):
        hub,s=self.screen()
        with self.assertRaises(RelayError) as other:asyncio.run(hub.get({**self.user,'user_id':'other'},s.identity))
        self.assertEqual(other.exception.code,'not_found')
        with self.context() as client:
            path='/api/console/remote-sessions/'+s.identity
            response=client.get(path);self.assertEqual(response.status_code,200)
            self.assertEqual(client.get(path+'/frame').status_code,204)
            self.assertEqual(client.post(path+'/input',json={}).status_code,403)
            self.assertEqual(client.delete(path,headers=self.console_headers()).status_code,200)
            self.assertEqual(client.get(path).status_code,404)

    def test_stream_frame_source_order_expiry_and_pause(self):
        hub,s=self.screen()
        peer=mock.Mock(device=s.device,generation=s.generation)
        def frame(seq=1,**extra):return {'type':'screen_frame','stream_id':s.stream_id,'seq':seq,'captured_at_ms':now_ms(),'width':360,'height':800,'source_width':1080,'source_height':2400,'package':'com.tencent.mm','format':'jpeg','data_b64':base64.b64encode(b'\xff\xd8synthetic\xff\xd9').decode(),**extra}
        asyncio.run(hub.receive(peer,frame()));self.assertEqual(s.frame['seq'],1)
        asyncio.run(hub.receive(peer,frame(2,package='unallowed.app')));self.assertEqual(s.frame['seq'],1)
        asyncio.run(hub.receive(peer,frame(1)));self.assertEqual(s.frame['seq'],1)
        asyncio.run(hub.receive(peer,frame(2,captured_at_ms=now_ms()-10000)));self.assertEqual(s.frame['seq'],1)
        self.store.pause(self.user,s.device,True)
        asyncio.run(hub.receive(peer,frame(3)));self.assertNotIn(s.identity,hub.sessions);self.assertEqual(s.jpeg,b'')

    def test_remote_input_durable_duplicate_and_payload_conflict(self):
        hub,s=self.screen()
        body={'input_id':str(uuid.uuid4()),'name':'tap','parameters':{'x':.5,'y':.6},'frame_seq':1}
        self.assertIsNone(hub.reserve_input(s,body))
        with self.assertRaises(RelayError) as pending:hub.reserve_input(s,body)
        self.assertEqual(pending.exception.code,'effect_unknown')
        with self.assertRaises(RelayError) as conflict:hub.reserve_input(s,{**body,'parameters':{'x':.2,'y':.2}})
        self.assertEqual(conflict.exception.code,'command_conflict')
        self.assertEqual(len(hub.sessions),1)

    def test_console_capture_does_not_downgrade_active_remote(self):
        hub,s=self.screen()
        with self.assertRaises(RelayError) as conflict:self.store.capture(self.user,s.device)
        self.assertEqual(conflict.exception.code,'lease_conflict')
        self.assertIn('ui.control',self.db.capabilities(s.actor,s.device)['capabilities'])

    def test_invalid_remote_parameters_rejected_before_phone_work(self):
        hub,s=self.screen()
        with mock.patch.object(hub,'command',new_callable=mock.AsyncMock) as phone:
            with self.assertRaises(RelayError):asyncio.run(hub.input(s,{'input_id':str(uuid.uuid4()),'name':'tap','parameters':{'x':2,'y':.5},'frame_seq':1}))
            phone.assert_not_awaited()

    def test_pending_capture_is_not_returned_as_a_successful_input(self):
        hub,s=self.screen()
        s.status='ready';s.frame={'seq':1,'source_width':1080,'source_height':2400};s.frame_received_ms=now_ms()
        pending={'command_id':str(uuid.uuid4()),'execution_status':'accepted','result':{}}
        with mock.patch.object(hub,'command',new_callable=mock.AsyncMock,return_value=pending) as phone:
            with self.assertRaises(RelayError) as error:asyncio.run(hub.input(s,{'input_id':str(uuid.uuid4()),'name':'tap','parameters':{'x':.5,'y':.5},'frame_seq':1}))
            self.assertEqual(error.exception.code,'frame_unverified')
            self.assertEqual(phone.await_count,1)
            self.assertEqual(phone.await_args.args[1],'capture')

    def test_waiting_for_consent_does_not_restart_stream_on_settings_page(self):
        hub,s=self.screen();s.status='permission_required'
        peer=mock.Mock(generation=s.generation,send=mock.AsyncMock());self.app.state.relay.peers[s.device]=peer
        with self.db.connect() as c:c.execute('UPDATE devices SET permissions=%s WHERE device_id=%s',(Jsonb({'accessibility':True,'foreground_package':'com.monica.agent','screen_stream':False}),s.device))
        with mock.patch.object(hub,'send_start',new_callable=mock.AsyncMock) as start, mock.patch.object(hub,'command',new_callable=mock.AsyncMock) as command:
            value=asyncio.run(hub.renew(s));self.assertEqual(value['stream_status'],'permission_required')
            start.assert_not_awaited();command.assert_not_awaited()
        self.assertEqual(peer.send.await_args.args[0]['type'],'lease_updated')


del Fixture
