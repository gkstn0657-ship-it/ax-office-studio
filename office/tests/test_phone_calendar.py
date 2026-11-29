"""Persisted fake phone/approval evidence, no actual phone or Google I/O."""
from contextlib import closing
from datetime import datetime, timedelta
import copy
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from phone_calendar import PhoneCalendar, PhoneCalendarError, MARKER, KST, _BoundCalendarGoogle
from google_io import GoogleConfig, GoogleIOError, HTTPFailure
from test_google_io import QueueHTTP, response


class PhoneCalendarTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data = Path(self.tmp.name)
        self.bridge = PhoneCalendar(self.data)
        self.bind = {'calendar_id': 'primary', 'marker': MARKER, 'connector_enabled': True}
        self.bridge.bind_path.write_text(json.dumps(self.bind))
        self.sid = 'CA' + 'a' * 32
        self.when = (datetime.now(KST) + timedelta(days=60)).replace(microsecond=0).isoformat()
        self.proposal = {'order_ref': 'AX-PO-1128', 'proposed_at': self.when, 'event_id': 'local-test-event'}
        self.approved = {'id': 'command1', 'status': 'approved', 'proposal': self.proposal}
        self.call = {'call_sid': self.sid, 'proposed_at': self.when, 'confirmed_text': 'confirmed fixture'}
        with closing(sqlite3.connect(self.data/'phone.sqlite3')) as db, db:
            db.executescript('CREATE TABLE phone_calls(call_sid TEXT,context_id TEXT,stage TEXT,dispatch_status TEXT,proposal TEXT,confirmed_text TEXT); CREATE TABLE phone_webhooks(context_id TEXT,event_key TEXT,response TEXT);')
            db.execute('INSERT INTO phone_calls VALUES(?,?,?,?,?,?)', (self.sid, 'order-case1', 'confirmed', 'submitted', self.when, self.call['confirmed_text']))
            db.execute('INSERT INTO phone_webhooks VALUES(?,?,?)', ('order-case1', 'b'*64, '확인한 일정 후보를 기록했습니다.'))
        with closing(sqlite3.connect(self.data/'AX-PO-1128.sqlite3')) as db, db:
            db.executescript('CREATE TABLE requests(id TEXT,action TEXT,result TEXT); CREATE TABLE commands(id TEXT,status TEXT,payload TEXT);')
            db.execute('INSERT INTO requests VALUES(?,?,?)', ('call-'+self.sid, 'propose', json.dumps({'command_id':'command1'})))
            db.execute('INSERT INTO commands VALUES(?,?,?)', ('command1', 'approved', json.dumps({'proposal':self.proposal})))

    def readback(self):
        outbox = json.loads(self.bridge.outbox_path.read_text(encoding='utf-8'))['operations'][0]
        return {'id':'syntheticevent1','etag':'"event-v2"','summary':'[AX 전화 연동 검증]', 'description':MARKER,
                'start':outbox['start'],'end':outbox['end'],'attendees':[], 'reminders':{'useDefault':False}}

    def test_ready_connector_mode_does_not_claim_external_verification(self):
        status=self.bridge.status()
        self.assertTrue(status['ready'])
        self.assertEqual(status['mode'],'codex_connector_after_approval')
        self.assertFalse(status['external_calendar_verified'])
        self.assertFalse(self.bridge.outbox_path.exists())

    def test_approved_real_record_only_creates_one_minimal_pending_outbox(self):
        first=self.bridge.apply(self.approved,self.call)
        again=self.bridge.apply(self.approved,self.call)
        self.assertEqual(first,again)
        self.assertEqual(first['status'],'awaiting_connector')
        self.assertFalse(first['external_calendar_verified'])
        contents=self.bridge.outbox_path.read_text(encoding='utf-8')
        self.assertNotIn(self.sid,contents)
        self.assertNotIn(self.call['confirmed_text'],contents)
        self.assertEqual(len(json.loads(contents)['operations']),1)

    def test_practice_or_unapproved_or_mismatched_call_cannot_make_outbox(self):
        for changed in ({**self.approved,'status':'pending'}, {**self.approved,'id':'othercommand'}):
            with self.assertRaises(PhoneCalendarError): self.bridge.apply(changed,self.call)
        with self.assertRaises(PhoneCalendarError): self.bridge.apply(self.approved,{**self.call,'proposed_at':(datetime.now(KST)+timedelta(days=61)).isoformat()})
        with closing(sqlite3.connect(self.data/'phone.sqlite3')) as db, db:
            db.execute("UPDATE phone_calls SET context_id='practice:fake'")
        with self.assertRaises(PhoneCalendarError): self.bridge.apply(self.approved,self.call)
        self.assertFalse(self.bridge.outbox_path.exists())

    def test_connector_readback_checks_identity_times_marker_and_no_notifications(self):
        self.bridge.apply(self.approved,self.call)
        event=self.readback()
        for changed in ({**event,'description':'another personal event'}, {**event,'attendees':[{'email':'any@example.test'}]}, {**event,'reminders':{'useDefault':True}}, {**event,'start':{'dateTime':(datetime.now(KST)+timedelta(days=1)).isoformat()}}):
            with self.assertRaises(PhoneCalendarError): self.bridge.record_connector_result('command1',changed)
        result=self.bridge.record_connector_result('command1',event)
        self.assertEqual(result['status'],'verified')
        self.assertTrue(self.bridge.status()['external_calendar_verified'])
        self.assertEqual(json.loads(self.bridge.bind_path.read_text(encoding='utf-8'))['event_id'],'syntheticevent1')
        self.assertEqual(self.bridge.apply(self.approved,self.call)['status'],'verified')

    def test_existing_bound_id_cannot_be_replaced_by_another_event(self):
        self.bind.update(event_id='boundevent',etag='"v1"')
        self.bridge.bind_path.write_text(json.dumps(self.bind))
        self.bridge.apply(self.approved,self.call)
        with self.assertRaises(PhoneCalendarError): self.bridge.record_connector_result('command1',self.readback())

    def test_runtime_reuses_get_patch_readback_without_mail_or_drive(self):
        self.bind.update(event_id='syntheticevent1',etag='"before"')
        self.bridge.bind_path.write_text(json.dumps(self.bind))
        before={'id':'syntheticevent1','etag':'"before"','description':MARKER,'summary':'fake test', 'attendees':[], 'reminders':{'useDefault':False},
                'start':{'dateTime':(datetime.now(KST)+timedelta(days=1)).isoformat()},'end':{'dateTime':(datetime.now(KST)+timedelta(days=1,hours=1)).isoformat()}}
        class FakeGoogle:
            def __init__(self): self.event=copy.deepcopy(before); self.patches=[]
            def get_event(self,event_id):
                if event_id!='syntheticevent1': raise AssertionError
                return copy.deepcopy(self.event)
            def patch_event(self,event_id,*,etag,start,end):
                self.patches.append((event_id,etag,start,end))
                self.event.update(start=start,end=end,etag='"after"')
        fake=FakeGoogle()
        bridge=PhoneCalendar(self.data,google=fake)
        result=bridge.apply(self.approved,self.call)
        self.assertEqual(result['status'],'verified')
        self.assertEqual(len(fake.patches),1)
        self.assertEqual(fake.patches[0][1],'"before"')
        bridge.apply(self.approved,self.call)
        self.assertEqual(len(fake.patches),1)

    def test_connector_only_readback_can_omit_etag_without_fabricating_one(self):
        self.bridge.apply(self.approved,self.call)
        event=self.readback()
        event.pop('etag')
        event['event_id']=event.pop('id')
        event['title']=event.pop('summary')
        event['start_time']=event.pop('start')['dateTime']
        event['end_time']=event.pop('end')['dateTime']
        self.assertEqual(self.bridge.record_connector_result('command1',event)['status'],'verified')
        self.assertNotIn('etag',json.loads(self.bridge.bind_path.read_text(encoding='utf-8')))
        recorded=json.loads(self.bridge.outbox_path.read_text(encoding='utf-8'))['operations'][0]
        self.assertFalse(recorded['etag_verified'])
        self.assertEqual(recorded['verification_scope'],'connector_id_marker_times_safety_readback')

    def creator(self, *, lose_response=False, fail_readback=False, conflict=False):
        class FakeCreate:
            def __init__(inner):
                inner.event=None; inner.creates=[]; inner.fail_read=False
            def get_event(inner,event_id):
                if inner.event is None: raise HTTPFailure(404)
                if inner.fail_read:
                    inner.fail_read=False
                    raise GoogleIOError('mock readback unavailable')
                if event_id!=inner.event['id']: raise AssertionError('ID changed')
                return copy.deepcopy(inner.event)
            def create_event(inner,event_id,*,start,end):
                inner.creates.append(event_id)
                inner.event={'id':event_id,'etag':'"created"','description':MARKER,'summary':'test',
                    'start':start,'end':end,'attendees':[],'reminders':{'useDefault':False},
                    'visibility':'private','transparency':'transparent'}
                if fail_readback: inner.fail_read=True
                if conflict: raise HTTPFailure(409)
                if lose_response: raise TimeoutError('mock response loss')
                return copy.deepcopy(inner.event)
        return FakeCreate()

    def test_first_approved_runtime_creates_one_google_valid_deterministic_id(self):
        fake=self.creator()
        bridge=PhoneCalendar(self.data,google=fake)
        with self.assertRaises(PhoneCalendarError): bridge.apply({**self.approved,'status':'pending'},self.call)
        self.assertEqual(fake.creates,[])
        self.assertEqual(bridge.apply(self.approved,self.call)['status'],'verified')
        self.assertEqual(len(fake.creates),1)
        self.assertRegex(fake.creates[0],r'^[0-9a-v]{5,1024}$')
        self.assertEqual(bridge.apply(self.approved,self.call)['status'],'verified')
        self.assertEqual(len(fake.creates),1)

    def test_creation_conflict_or_lost_response_reconciles_same_id(self):
        fake=self.creator(lose_response=True,fail_readback=True)
        bridge=PhoneCalendar(self.data,google=fake)
        with self.assertRaises(PhoneCalendarError): bridge.apply(self.approved,self.call)
        self.assertEqual(bridge.status()['status'],'verification_required')
        self.assertEqual(len(fake.creates),1)
        self.assertEqual(bridge.apply(self.approved,self.call)['status'],'verified')
        self.assertEqual(len(fake.creates),1)

    def test_creation_409_is_verified_by_get_not_an_assumed_success(self):
        fake=self.creator(conflict=True)
        self.assertEqual(PhoneCalendar(self.data,google=fake).apply(self.approved,self.call)['status'],'verified')
        self.assertEqual(len(fake.creates),1)

    def test_narrow_rest_creation_payload_has_no_invites_notifications_or_alerts(self):
        api=object.__new__(_BoundCalendarGoogle)
        api.bound_id='a0'+'a'*64; api.bound_calendar='primary'
        api.mock=True; api.config=GoogleConfig(workspace_root=self.data)
        api.http=QueueHTTP([response({'id':api.bound_id})])
        api.create_event(api.bound_id,start={'dateTime':self.when},end={'dateTime':self.when})
        method,url,_headers,body=api.http.calls[0]
        self.assertEqual(method,'POST'); self.assertTrue(url.endswith('events?sendUpdates=none'))
        self.assertEqual(body['id'],api.bound_id)
        self.assertEqual(body['attendees'],[])
        self.assertEqual(body['reminders'],{'useDefault':False,'overrides':[]})
        self.assertEqual((body['visibility'],body['transparency']),('private','transparent'))


if __name__=='__main__': unittest.main()
