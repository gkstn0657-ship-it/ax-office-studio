"""Trusted Vonage proof adapter contracts. All records and calls are fake."""
from contextlib import closing
from datetime import datetime, timedelta
import copy
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from phone_calendar import PhoneCalendar, PhoneCalendarError, MARKER, KST


class VonageCalendarProofTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data=Path(self.tmp.name)
        self.call_id='11111111-2222-4333-8444-555555555555'
        self.task_id='business:fixture-task'
        self.when=(datetime.now(KST)+timedelta(days=60)).replace(second=0,microsecond=0)
        confirmed=self.when.strftime('%Y-%m-%d %H:%M')+' KST'
        self.proof={'provider':'vonage','call_id':self.call_id,'task_id':self.task_id,
            'source':'signed_vonage_input_webhook','signature_verified':True,'live_dispatch':True,
            'business_call':True,'confirmed_text':confirmed,'proposed_at':self.when.isoformat(),
            'transcript_sha256':'a'*64,'body_sha256':'b'*64,'signed_token_sha256':'c'*64,
            'webhook_record_id':7,'provider_jti':'private-fixture-jti','confirmed_at':self.when.timestamp()-60}
        self.proof['proof_sha256']=hashlib.sha256(json.dumps(self.proof,sort_keys=True,separators=(',',':')).encode()).hexdigest()
        self.call={'provider':'vonage','call_id':self.call_id,'task_id':self.task_id,'proposed_at':self.when.isoformat(),
            'confirmed_text':confirmed,'transcript':'private fixture transcript','proof':copy.deepcopy(self.proof)}
        self.proposal={'order_ref':'AX-PO-1128','proposed_at':self.when.isoformat(),'parsed_text':confirmed,
            'business_call':{'provider':'vonage','call_id':self.call_id,'task_id':self.task_id,'proof_sha256':self.proof['proof_sha256']}}
        self.approved={'id':'businesscommand1','status':'approved','proposal':self.proposal}
        self.verifier_calls=[]
        def verify(call_id,task_id):
            self.verifier_calls.append((call_id,task_id))
            return copy.deepcopy(self.proof)
        self.verify=verify
        self.bridge=PhoneCalendar(self.data,verify_business_call=verify)
        self.bridge.bind_path.write_text(json.dumps({'calendar_id':'primary','marker':MARKER,'connector_enabled':True}),encoding='utf-8')
        self.save_ledger()

    def save_ledger(self,*,request_call_id=None,status='approved',proposal=None):
        with closing(sqlite3.connect(self.data/'AX-PO-1128.sqlite3')) as db,db:
            db.executescript('CREATE TABLE IF NOT EXISTS requests(id TEXT,action TEXT,result TEXT); CREATE TABLE IF NOT EXISTS commands(id TEXT,status TEXT,payload TEXT); DELETE FROM requests; DELETE FROM commands;')
            db.execute('INSERT INTO requests VALUES(?,?,?)',('call-'+(request_call_id or self.call_id),'propose',json.dumps({'command_id':self.approved['id']})))
            db.execute('INSERT INTO commands VALUES(?,?,?)',(self.approved['id'],status,json.dumps({'proposal':proposal or self.proposal})))

    def test_signed_business_proof_needs_no_twilio_database_and_remains_private(self):
        self.assertFalse((self.data/'phone.sqlite3').exists())
        first=self.bridge.apply(self.approved,self.call)
        again=self.bridge.apply(self.approved,self.call)
        self.assertEqual(first['status'],'awaiting_connector')
        self.assertEqual(first,again)
        self.assertEqual(self.verifier_calls,[(self.call_id,self.task_id)]*2)
        payload=self.bridge.outbox_path.read_text(encoding='utf-8')
        for private in (self.call_id,self.task_id,self.call['transcript'],self.proof['provider_jti']):
            self.assertNotIn(private,payload)
        self.assertEqual(len(json.loads(payload)['operations']),1)
        self.assertFalse(first['external_calendar_verified'])

    def test_no_trusted_verifier_and_failing_verifier_reject_without_leaking(self):
        with self.assertRaises(PhoneCalendarError): PhoneCalendar(self.data).apply(self.approved,self.call)
        def bad(*_args): raise RuntimeError('fixture-secret-do-not-return')
        with self.assertRaises(PhoneCalendarError) as caught:
            PhoneCalendar(self.data,verify_business_call=bad).apply(self.approved,self.call)
        self.assertNotIn('fixture-secret',str(caught.exception))
        self.assertFalse(self.bridge.outbox_path.exists())

    def test_live_signed_provider_flags_are_required_even_when_payload_matches(self):
        original=copy.deepcopy(self.proof)
        for key,bad in [('signature_verified',False),('live_dispatch',False),('source','browser-practice'),('provider','twilio'),('call_id','66666666-2222-4333-8444-555555555555'),('task_id','other-task')]:
            with self.subTest(key=key):
                self.proof=copy.deepcopy(original);self.proof[key]=bad
                call=copy.deepcopy(self.call);call['proof']=copy.deepcopy(self.proof)
                with self.assertRaises(PhoneCalendarError): self.bridge.apply(self.approved,call)
        self.assertFalse(self.bridge.outbox_path.exists())

    def test_supplied_proof_cannot_replace_trusted_provider_record(self):
        call=copy.deepcopy(self.call);call['proof']['transcript_sha256']='0'*64
        with self.assertRaises(PhoneCalendarError): self.bridge.apply(self.approved,call)
        self.assertFalse(self.bridge.outbox_path.exists())

    def test_approved_business_metadata_must_match_call_task_and_proof(self):
        for key,bad in [('provider','other'),('call_id','66666666-2222-4333-8444-555555555555'),('task_id','other-task'),('proof_sha256','f'*64)]:
            approved=copy.deepcopy(self.approved);approved['proposal']['business_call'][key]=bad
            with self.subTest(key=key),self.assertRaises(PhoneCalendarError): self.bridge.apply(approved,self.call)
        self.assertFalse(self.bridge.outbox_path.exists())

    def test_times_and_exact_confirmed_text_are_bound_to_signed_proof(self):
        altered=copy.deepcopy(self.call);altered['confirmed_text']='different time'
        with self.assertRaises(PhoneCalendarError): self.bridge.apply(self.approved,altered)
        altered=copy.deepcopy(self.call);altered['proposed_at']=(self.when+timedelta(hours=1)).isoformat()
        with self.assertRaises(PhoneCalendarError): self.bridge.apply(self.approved,altered)
        approved=copy.deepcopy(self.approved);approved['proposal']['parsed_text']='changed text'
        with self.assertRaises(PhoneCalendarError): self.bridge.apply(approved,self.call)
        self.assertFalse(self.bridge.outbox_path.exists())

    def test_wrong_ledger_source_or_unapproved_ledger_never_produces_outbox(self):
        self.save_ledger(request_call_id='66666666-2222-4333-8444-555555555555')
        with self.assertRaises(PhoneCalendarError): self.bridge.apply(self.approved,self.call)
        self.save_ledger(status='pending')
        with self.assertRaises(PhoneCalendarError): self.bridge.apply(self.approved,self.call)
        self.assertFalse(self.bridge.outbox_path.exists())

    def test_practice_and_unknown_provider_are_rejected(self):
        call=copy.deepcopy(self.call);call['task_id']='practice:session'
        with self.assertRaises(PhoneCalendarError): self.bridge.apply(self.approved,call)
        call=copy.deepcopy(self.call);call['provider']='browser-practice'
        with self.assertRaises(PhoneCalendarError): self.bridge.apply(self.approved,call)
        self.assertFalse(self.bridge.outbox_path.exists())


if __name__=='__main__': unittest.main()
