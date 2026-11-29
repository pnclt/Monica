"""Shared wire-contract examples. These are not evidence of a real relay/device connection."""
import copy
import json
from pathlib import Path
import unittest
import uuid

from jsonschema import Draft202012Validator

ROOT=Path(__file__).resolve().parents[2]
BASE=ROOT/'contracts/phone-executor/v1'


class ContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.command=Draft202012Validator(json.loads((BASE/'command.schema.json').read_text(encoding='utf8')))
        cls.receipt=Draft202012Validator(json.loads((BASE/'receipt.schema.json').read_text(encoding='utf8')))
        Draft202012Validator.check_schema(cls.command.schema)
        Draft202012Validator.check_schema(cls.receipt.schema)

    def value(self,name='tap'):
        return {'protocol':'monica.executor.v1','command_id':str(uuid.uuid4()),'device_id':'pixel6','session_id':str(uuid.uuid4()),'issued_at_ms':1,'expires_at_ms':1000,'name':name,'parameters':{'x':.4,'y':.5},'preconditions':{'frame_id':str(uuid.uuid4()),'frame_sha256':'a'*64,'foreground_package':'com.tencent.mm','execution_epoch':1}}

    def test_frame_binding_and_no_client_fence(self):
        value=self.value();self.command.validate(value)
        for field in ['frame_id','frame_sha256','foreground_package','execution_epoch']:
            bad=copy.deepcopy(value);del bad['preconditions'][field]
            self.assertFalse(self.command.is_valid(bad),field)
        bad=copy.deepcopy(value);bad['fence']=999
        self.assertFalse(self.command.is_valid(bad))

    def test_coordinates_and_operation_specific_parameters(self):
        for field,wrong in [('x',1),('x',-.01),('y','0.5')]:
            value=self.value();value['parameters'][field]=wrong
            self.assertFalse(self.command.is_valid(value))
        value=self.value('capture');value['parameters']={};value['preconditions']={};self.command.validate(value)
        value['parameters']['shell']='ignored'
        self.assertFalse(self.command.is_valid(value))

    def test_native_chinese_input_and_draft_precondition(self):
        value=self.value('input_text');value['parameters']={'text':'中文🙂','expected_previous_text':None};self.command.validate(value)
        del value['parameters']['expected_previous_text']
        self.assertFalse(self.command.is_valid(value))

    def test_transport_status_is_not_execution_status(self):
        result={'command_id':str(uuid.uuid4()),'device_id':'pixel6','delivery_status':'sent','execution_status':'accepted','result':{},'error':None}
        self.receipt.validate(result)
        result['execution_status']='sent'
        self.assertFalse(self.receipt.is_valid(result))


if __name__=='__main__':unittest.main()
