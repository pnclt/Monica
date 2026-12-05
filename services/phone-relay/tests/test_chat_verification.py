"""Synthetic regressions based on WeChat's unread notification envelope."""
import asyncio
import unittest
from unittest.mock import AsyncMock

from monica_relay.agent_worker import AgentWorker, WorkerError, notification_message, chat_verification_error

TRIGGER={'private_messages':True,'group_mentions':True,'assistant_name':'Monica'}


class ChatVerificationTests(unittest.TestCase):
    def raw(self,**fields):
        return {'package':'com.tencent.mm','event':'notification_posted','content_included':True,
            'received_at_ms':200,'posted_at_ms':200,'title':'Synthetic contact',
            'notification_key':'synthetic-slot','text':'[4条]Synthetic contact: 你好到'}|fields

    def parse(self,**fields):
        return notification_message(self.raw(**fields),TRIGGER,100,['com.tencent.mm'])

    def observation(self):
        return {'frame':{'package':'com.tencent.mm'},'perception':{'page':'wechat.chat',
            'trustworthy':True,'chat_title':'Synthetic contact','visible_text_lines':[{'text':'你好到'}]}}

    def test_legacy_aggregate_private_envelope_matches_actual_visible_body(self):
        for text in ['[4条]Synthetic contact: 你好到','[2条]Synthetic contact：你好到']:
            message=self.parse(text=text)
            self.assertFalse(message['is_group']);self.assertEqual(message['text'],'你好到')
            self.assertIsNone(chat_verification_error(self.observation(),message))
        self.assertEqual(self.parse(title='Contact: A',text='[2条]Contact: A: 你好到')['text'],'你好到')

    def test_plain_colons_foreign_names_and_structured_content_stay_literal(self):
        for text in ['提醒：下午3点','Synthetic contact: literal','[2条]Different person: hello','[2条]https://example.invalid/a']:
            expected=text.removeprefix('[2条]')
            self.assertEqual(self.parse(text=text)['text'],expected)
        structured='[2条]Synthetic contact: literal'
        self.assertEqual(self.parse(messages=[{'text':structured,'sender':'Synthetic contact','timestamp_ms':200}])['text'],structured)
        # Prefix removal cannot authorize another recipient or skip OCR.
        obs=self.observation();obs['perception']['chat_title']='Other contact'
        self.assertEqual(chat_verification_error(obs,self.parse()),'chat_title_mismatch')
        obs=self.observation();obs['perception']['visible_text_lines']=[]
        self.assertEqual(chat_verification_error(obs,self.parse()),'notification_message_not_visible')

    def test_group_mentions_retain_sender_and_do_not_trigger_unmentioned_groups(self):
        message=self.parse(title='Synthetic group',is_group_conversation=True,text='[3条]Member: @Monica 你好到')
        self.assertTrue(message['is_group']);self.assertEqual(message['sender'],'Member')
        self.assertEqual(message['text'],'@Monica 你好到')
        self.assertIsNone(self.parse(title='Synthetic group',is_group_conversation=True,text='[3条]Member: plain hello'))

    def test_guard_reports_specific_failure_without_disabling_any_check(self):
        message=self.parse()
        for field,value,expected in [
            ('page','unknown','chat_page_unrecognized'),('trustworthy',False,'chat_page_untrusted'),
            ('chat_title',None,'chat_title_missing'),('chat_title','Other','chat_title_mismatch'),
            ('visible_text_lines',[],'notification_message_not_visible')]:
            obs=self.observation();obs['perception'][field]=value
            self.assertEqual(chat_verification_error(obs,message),expected)
        obs=self.observation();obs['frame']['package']='com.other.app'
        self.assertEqual(chat_verification_error(obs,message),'chat_wrong_app')
        worker=AgentWorker.__new__(AgentWorker);worker.message=message;worker.stage=AsyncMock()
        with self.assertRaises(WorkerError) as error:asyncio.run(worker.verify_notification_chat(obs))
        self.assertEqual(error.exception.code,'chat_wrong_app')
        metadata=worker.stage.call_args.kwargs
        self.assertEqual(metadata['reason_code'],'chat_wrong_app');self.assertFalse(metadata['chat_verified'])
        self.assertNotIn('text',metadata);self.assertNotIn('chat_title',metadata)


if __name__=='__main__':unittest.main()
