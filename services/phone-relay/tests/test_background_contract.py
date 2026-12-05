"""The background command keeps the existing phone/app authorization boundary."""
import copy
import os
import unittest
import uuid

import test_product_v2 as fixtures
from monica_relay.auth_v2 import TrustedCredential
from monica_relay.core import RelayError,now_ms


@unittest.skipUnless(fixtures.CONFIG.is_file() or os.environ.get('MONICA_RELAY_DATABASE_URL'),'Real PostgreSQL required')
class BackgroundContractTests(unittest.TestCase):
    setUpClass=classmethod(fixtures.ProductTests.setUpClass.__func__)
    tearDownClass=classmethod(fixtures.ProductTests.tearDownClass.__func__)
    setUp=fixtures.ProductTests.setUp
    tearDown=fixtures.ProductTests.tearDown
    invite=fixtures.ProductTests.invite
    registration=fixtures.ProductTests.registration

    def phone(self,commands):
        identity=self.store.register(self.registration(self.invite())[0])
        actor=TrustedCredential(identity['identity_id'])
        self.connect(actor,commands)
        return identity,actor

    def connect(self,actor,commands):
        _,hello=self.db.connect_device(actor)
        self.db.set_capabilities(actor,hello['connection_generation'],{'type':'capabilities','protocol':'monica.executor.v1','commands':commands,'permissions':{'accessibility':True},'install_id':self.store.identity(actor.identity_id)['install_id'],'execution_epoch':1})

    def agent(self,device,mode):
        identity=self.store.register(self.registration(self.invite('agent',[device],mode),'agent')[0])
        return TrustedCredential(identity['identity_id'])

    def command(self,device,actor):
        lease=self.db.acquire(actor,device,{'job_id':'background-contract','target_package':'com.tencent.mm','ttl_ms':60000})
        return {'protocol':'monica.executor.v1','command_id':str(uuid.uuid4()),'device_id':device,'session_id':lease['session_id'],'issued_at_ms':now_ms(),'expires_at_ms':now_ms()+15000,'name':'app.background','parameters':{},'preconditions':{'frame_id':str(uuid.uuid4()),'frame_sha256':'a'*64,'foreground_package':'com.tencent.mm','execution_epoch':1}}

    def denied(self,code,actor,device,command):
        with self.assertRaises(RelayError) as error:self.db.submit(actor,device,command)
        self.assertEqual(error.exception.code,code)

    def test_frame_scope_idempotence_and_saved_grant_survive_reconnection(self):
        identity,phone=self.phone(['capture','app.background']);device=identity['device_id']
        actor=self.agent(device,'control');command=self.command(device,actor)
        missing=copy.deepcopy(command);missing['preconditions'].pop('frame_id')
        self.denied('invalid_command',actor,device,missing)
        extra=copy.deepcopy(command);extra['parameters']={'package':'other.app'}
        self.denied('invalid_command',actor,device,extra)
        wrong=copy.deepcopy(command);wrong['preconditions']['foreground_package']='other.app'
        self.denied('forbidden',actor,device,wrong)
        receipt=self.db.submit(actor,device,command)
        self.assertEqual(receipt['execution_status'],'accepted')
        self.assertEqual(self.db.submit(actor,device,command),receipt)
        profile=self.store.profile(actor)
        # The transport gets a new generation/lease; the user's saved grant stays.
        self.connect(phone,['capture','app.background'])
        fresh=self.command(device,actor)
        self.assertEqual(self.store.profile(actor)['grants'],profile['grants'])
        self.assertEqual(self.db.submit(actor,device,fresh)['execution_status'],'accepted')

    def test_reader_and_old_phone_cannot_use_background(self):
        identity,phone=self.phone(['capture','app.background']);device=identity['device_id']
        reader=self.agent(device,'read');command=self.command(device,reader)
        self.denied('forbidden',reader,device,command)
        self.db.release(reader,device,command['session_id'])
        controller=self.agent(device,'control')
        self.connect(phone,['capture'])
        command=self.command(device,controller)
        self.denied('unsupported',controller,device,command)


if __name__=='__main__':unittest.main()
