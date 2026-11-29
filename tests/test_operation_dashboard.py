"""Dashboard must not mistake mock, unrelated, or incomplete records for a live result."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from operation_dashboard import dashboard, live_state, response_for


class OperationDashboardTests(unittest.TestCase):
    def setUp(self):
        directory=tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.data=Path(directory.name)
        self.when='2026-12-22T10:00:00+09:00'
        self.service=Mock()
        self.service.verify_result.return_value={'proposed_at':self.when,'proof_sha256':'a'*64}
        self.service.is_owner_calendar_test.return_value=False
        self.engine=Mock()
        self.engine.command_from_call.return_value={'id':'command','status':'approved','proposal':{
            'business_call':{'task_id':'our-task','call_id':'our-call','provider':'vonage','proof_sha256':'a'*64},
            'proposed_at':self.when,'original_text':'SENSITIVE-ORIGINAL-TRANSCRIPT'}}
        self.cal=Mock()
        self.cal.db_path=self.data/'calendar.sqlite3'
        self.cal.status.return_value={'mode':'codex_connector_after_approval'}
        self.cal._validate.return_value=('command',{},'c'*64)
        self.office=SimpleNamespace(data=self.data,business=SimpleNamespace(operator='owner',service=self.service),
            phone_calendar=self.cal,engines={'order':self.engine},use_saved_phone=False,refresh_business=lambda:None)
        with closing(sqlite3.connect(self.data/'business-calls.sqlite3')) as db, db:
            db.execute('CREATE TABLE vonage_calls(task_id,call_id,dispatch_status,stage,provider_status,live_dispatch,operator_id,created_at)')
        with closing(sqlite3.connect(self.cal.db_path)) as db, db:
            db.execute('CREATE TABLE phone_calendar_operations(operation_id,status,payload)')

    def call(self, task='our-task', call='our-call', stage='confirmed', live=1, operator='owner', at=1):
        with closing(sqlite3.connect(self.data/'business-calls.sqlite3')) as db, db:
            db.execute('INSERT INTO vonage_calls VALUES(?,?,?,?,?,?,?,?)',(task,call,'submitted',stage,'',live,operator,at))

    def readback(self, operation='command', proof='c'*64, at=None):
        with closing(sqlite3.connect(self.cal.db_path)) as db, db:
            db.execute('INSERT INTO phone_calendar_operations VALUES(?,?,?)',(operation,'verified',json.dumps({
                'status':'verified','call_proof_sha256':proof,'event_id':'private-event-id','readback_sha256':'b'*64,
                'start':{'dateTime':at or self.when},'evidence_source':'codex_google_calendar_readback'})))

    def test_only_latest_real_call_for_this_operator_is_shown(self):
        self.call(live=0)
        self.call(operator='other')
        self.readback()
        self.assertEqual(live_state(self.office)['call'],'none')
        self.call()
        self.call(task='new',call='second',stage='collect',at=2)
        self.assertEqual(live_state(self.office)['call'],'in_progress')
        self.assertEqual(live_state(self.office)['google'],'none')
        self.service.verify_result.assert_not_called()

    def test_unrelated_calendar_event_and_unsigned_owner_approval_do_not_complete(self):
        self.call()
        self.readback(operation='old-operation')
        self.assertEqual(live_state(self.office)['google'],'waiting')
        self.readback(proof='e'*64)
        self.assertEqual(live_state(self.office)['google'],'waiting')
        self.service.is_owner_calendar_test.return_value=True
        self.service.owner_calendar_approved.return_value=False
        self.assertEqual(live_state(self.office)['approval'],'unverified')

    def test_matching_verified_readback_resolves_without_private_fields(self):
        self.call();self.readback()
        result=live_state(self.office)
        self.assertEqual((result['google'],result['approved_time']),('verified','2026.12.22 10:00'))
        page=dashboard(self.office)
        self.assertIn('원본 재조회 완료',page)
        for private in ('our-task','our-call','private-event-id','SENSITIVE-ORIGINAL-TRANSCRIPT','a'*64):
            self.assertNotIn(private,page)

    def test_next_voice_approval_is_shown_without_premature_completion(self):
        self.call(stage='calendar_review')
        page=dashboard(self.office)
        self.assertIn('통화 중 승인 대기',page)
        self.assertNotIn('원본 재조회 완료',page)
        self.assertEqual(response_for('/status/../data/phone-calendar-bind.json',self.office)[0],404)


if __name__=='__main__':
    unittest.main()
