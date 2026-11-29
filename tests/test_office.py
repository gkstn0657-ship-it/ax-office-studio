import datetime as dt
import http.client
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from app import Office, TOKEN, server
from conversation import KST

class TestOffice(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        with patch.dict(os.environ,{'AX_PHONE_ENABLED':'0','AX_GOOGLE_LIVE':'0','GMS_KEY':''}):
            self.app=Office(Path(self.tmp.name))
        self.order='AX-PO-1128'
        self.dialogue=self.app.dialogues[self.order]

    def test_multiturn_actual_state_and_no_external_actions(self):
        initial=self.app.packet(self.order)
        release=dt.date.fromisoformat(initial['state']['project']['release_after'])
        date=(release+dt.timedelta(days=8)).isoformat()
        first=self.dialogue.reply(date,'turn','first')
        self.assertEqual(first['status'],'clarify')
        result=self.dialogue.reply('오후 2시','turn','second')
        self.assertEqual(result['status'],'pending')
        self.assertEqual(result['proposal']['cost'],120000)
        self.assertIn(date,result['proposal']['original_text'])
        self.assertIn('오후 2시',result['proposal']['original_text'])
        self.assertEqual(self.app.engines[self.order].state()['effects'],[])

    def test_offline_queries(self):
        self.assertEqual(self.dialogue.reply('변경 수수료 얼마야','u','a')['status'],'information')
        self.assertIn('120,000',self.dialogue.reply('변경 수수료 얼마야','u','b')['speech'])
        self.assertEqual(self.dialogue.reply('오늘 일정 알려줘','u','c')['events'],[])
        self.assertEqual(len(self.dialogue.reply('업무 일정 정리해 줘','u','d')['events']),3)

    def test_phone_information_is_order_scoped_and_read_only(self):
        for order,fee in [('AX-PO-1128','120,000'),('AX-LUMENFILM01','150,000')]:
            ctx=self.app.ctx(order,'local')
            self.assertIn(fee,self.app.phone_information(ctx,'변경 수수료 얼마야'))
            self.assertIn('영업',self.app.phone_information(ctx,'업무 일정 정리해 줘'))
            self.assertIsNone(self.app.phone_information(ctx,'12월 30일 오후 2시 가능합니다'))
            self.assertFalse(self.app.engines[order].state()['commands'])
        self.assertIsNone(self.app.phone_information('other','업무 일정 정리해 줘'))

    def test_model_cannot_override_rejections_uncertainty_or_competing_times(self):
        with patch.dict(os.environ,{'GMS_KEY':'unit-test','AX_GMS_CHAT_URL':'https://test.invalid','AX_GMS_MODEL':'test'}), patch('conversation.urllib.request.build_opener') as network:
            for text in ['다음 주 화요일 오후 두 시는 불가능합니다','다음 주 화요일 오후 두 시 가능할까요?',
                         '다음 주 월요일 오전 10시 또는 다음 주 화요일 오후 2시']:
                self.assertNotEqual(self.dialogue.interpret(text)['status'],'ready')
            network.assert_not_called()

    def test_outbound_call_poll_imports_once_and_waits_for_operator(self):
        ctx=self.app.ctx(self.order,'local')
        body={'order':self.order,'mode':'local','context_id':ctx}
        self.app.phone=Mock()
        self.app.phone.result.return_value=None
        self.assertEqual(self.app.action('poll-call',body)['result']['status'],'waiting')
        with self.assertRaises(ValueError):
            self.app.action('poll-call',{**body,'context_id':'older'})
        release=dt.date.fromisoformat(self.app.engines[self.order].state()['project']['release_after'])
        date=(release+dt.timedelta(days=8)).isoformat()
        self.app.phone.result.return_value={'call_sid':'mock-call','confirmed_text':date+' 14:30 KST',
                                           'transcript':'상대가 날짜와 시간을 확인함'}
        first=self.app.action('poll-call',body)
        repeated=self.app.action('call-result',body)
        self.assertEqual(first['result']['command_id'],repeated['result']['command_id'])
        self.assertEqual(first['result']['status'],'pending')
        self.assertEqual(len(repeated['state']['commands']),1)
        self.assertFalse(repeated['state']['effects'])

    def test_http_local_controls_and_callback_isolation(self):
        for callbacks in (False,True):
            httpd=server(0,self.app,callbacks)
            threading.Thread(target=httpd.serve_forever,daemon=True).start()
            try:
                conn=http.client.HTTPConnection('127.0.0.1',httpd.server_port,timeout=5)
                conn.request('GET','/api/state');r=conn.getresponse();r.read()
                self.assertEqual(r.status,403 if callbacks else 200)
                conn.request('POST','/api/say','{}',{'Content-Type':'application/json'})
                r=conn.getresponse();r.read()
                self.assertEqual(r.status,404 if callbacks else 403)
                if not callbacks:
                    conn.request('GET','/api/state',headers={'Host':'attacker.example'})
                    r=conn.getresponse();r.read();self.assertEqual(r.status,403)
                    conn.request('POST','/api/say','{}',{'Origin':'https://other.example','X-AX-Token':TOKEN,'Content-Type':'application/json'})
                    r=conn.getresponse();r.read();self.assertEqual(r.status,403)
                conn.close()
            finally:
                httpd.shutdown();httpd.server_close()


