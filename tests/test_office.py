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

    def test_calendar_path_accepts_only_the_imported_real_call_after_approval(self):
        engine=self.app.engines[self.order]
        date=dt.date.fromisoformat(engine.state()['project']['release_after'])+dt.timedelta(days=8)
        utterance=f'{date} 14:30 KST'
        self.app.phone_calendar=Mock()
        self.app.phone_calendar.status.return_value={'ready':True,'status':'ready'}
        self.app.phone_calendar.apply.return_value={'status':'awaiting_connector'}
        self.app.phone=Mock()
        self.app.phone.result.return_value=None
        typed=self.app.action('say',{'text':utterance,'request_id':'typed'})
        review={'command_id':typed['result']['command_id'],'request_id':'approve-real','verdict':'approve','phone_calendar':True}
        with self.assertRaises(ValueError):
            self.app.action('decide',review)
        self.app.phone_calendar.apply.assert_not_called()
        self.app.phone.result.return_value={'call_sid':'CA'+'3'*32,'proposed_at':date.isoformat()+'T14:30:00+09:00',
                                           'confirmed_text':utterance,'transcript':'상대방이 통화로 확인했습니다.'}
        real=self.app.action('call-result',{})
        self.assertEqual(real['phone_calendar']['command_id'],real['result']['command_id'])
        self.app.phone_calendar.apply.assert_not_called()
        review['command_id']=real['result']['command_id']
        result=self.app.action('decide',review)
        self.assertEqual(result['result']['status'],'approved')
        self.assertEqual(self.app.phone_calendar.apply.call_args.args[0]['status'],'approved')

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

    def test_voice_audio_is_local_and_requires_console_token(self):
        audio=b'RIFF'+bytes(64)
        with patch('local_tts.synthesize',return_value=audio) as synth:
            for callbacks,want in [(False,200),(True,404)]:
                host=server(0,self.app,callbacks)
                threading.Thread(target=host.serve_forever,daemon=True).start()
                try:
                    conn=http.client.HTTPConnection('127.0.0.1',host.server_port,timeout=5)
                    body=json.dumps({'text':'한국어 일정 안내'})
                    headers={'Content-Type':'application/json','X-AX-Token':TOKEN}
                    conn.request('POST','/api/voice-preview',body,headers)
                    r=conn.getresponse();data=r.read()
                    self.assertEqual(r.status,want)
                    if not callbacks:
                        self.assertEqual(data,audio)
                        self.assertEqual(r.headers['Content-Type'],'audio/wav')
                        conn.request('POST','/api/voice-preview',body,{'Content-Type':'application/json'})
                        r=conn.getresponse();r.read();self.assertEqual(r.status,403)
                    else:
                        conn.request('GET','/phone/readiness')
                        r=conn.getresponse();self.assertTrue(json.loads(r.read())['callback_only'])
                    conn.close()
                finally:
                    host.shutdown();host.server_close()
            synth.assert_called_once_with('한국어 일정 안내')


