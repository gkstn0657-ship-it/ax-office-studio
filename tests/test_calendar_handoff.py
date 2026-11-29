"""Connector dispatch and reconciliation tests, with synthetic local rows."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from phone_calendar import PhoneCalendar, PhoneCalendarError, KST, MARKER, TITLE


class HandoffTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name)
        self.bridge = PhoneCalendar(self.data)
        self.bind = {'calendar_id':'primary','marker':MARKER,'connector_enabled':True}
        self.bridge.bind_path.write_text(json.dumps(self.bind))
        start = datetime.now(KST).replace(second=0,microsecond=0)+timedelta(days=10)
        self.operation = {'operation_id':'test-approval','fingerprint':'b'*64,'mode':'codex_connector_after_approval',
            'event_id':None,'calendar_id':'primary','marker':MARKER,'title':TITLE,'start':{'dateTime':start.isoformat()},
            'end':{'dateTime':(start+timedelta(hours=1)).isoformat()}}

    def store(self):
        self.bridge._save(self.operation,'awaiting_connector')

    def event(self, desc, **overrides):
        return {'event_id':'testevent123','title':TITLE,'description':desc,'start_time':self.operation['start']['dateTime'],
            'end_time':self.operation['end']['dateTime'],'reminders':{'use_default':False},
            'visibility':'private','transparency':'transparent',**overrides}

    def test_no_pending_cannot_claim_or_create_a_file(self):
        with self.assertRaises(PhoneCalendarError):
            self.bridge.claim_connector('test-approval')
        self.assertFalse(self.bridge.db_path.exists())

    def test_parallel_claims_only_one_create_and_marker_recovery_can_finish(self):
        self.store()
        with ThreadPoolExecutor(2) as pool:
            results=list(pool.map(lambda _: PhoneCalendar(self.data).claim_connector('test-approval'), range(2)))
        self.assertEqual(sorted(r['action'] for r in results), ['create_once','search_existing'])
        args=next(r['args'] for r in results if r['action']=='create_once')
        self.assertFalse(args['notify'])
        self.assertEqual(args['attendees'],[])
        self.assertIn('AXR'+'b'*64,args['description'])
        with self.assertRaises(PhoneCalendarError):
            self.bridge.record_connector_result('test-approval',self.event(MARKER))
        with self.assertRaises(PhoneCalendarError):
            self.bridge.record_connector_result('test-approval',self.event(args['description'],status='cancelled'))
        with self.assertRaises(PhoneCalendarError):
            self.bridge.record_connector_result('test-approval',self.event(args['description'],recurring_event_id='series'))
        self.assertEqual(self.bridge.claim_connector('test-approval')['action'],'search_existing')
        self.assertEqual(self.bridge.record_connector_result('test-approval',self.event(args['description']))['status'],'verified')
        self.assertEqual(self.bridge.claim_connector('test-approval')['action'],'verified')

    def test_conflicting_new_operation_and_desktop_writer_do_not_dispatch_twice(self):
        self.store()
        self.bridge.claim_connector('test-approval')
        self.assertEqual(self.bridge._save(self.operation,'awaiting_connector')['status'],'connector_dispatched')
        with self.assertRaises(PhoneCalendarError):
            self.bridge._save(self.operation,'applying')
        self.bridge._save({**self.operation,'operation_id':'later','fingerprint':'c'*64},'awaiting_connector')
        with self.assertRaises(PhoneCalendarError):
            self.bridge.claim_connector('later')

    def test_bound_update_requires_a_read_and_same_baseline(self):
        old = {'dateTime':'2025-04-05T11:00:00+09:00'}
        end = {'dateTime':'2025-04-05T12:00:00+09:00'}
        self.bind.update(event_id='testevent123',start=old,end=end)
        self.bridge.bind_path.write_text(json.dumps(self.bind))
        self.store()
        self.assertEqual(self.bridge.claim_connector('test-approval')['action'],'read_before_update')
        changed=self.event(MARKER,start=old,end={'dateTime':'2025-04-05T13:00:00+09:00'})
        with self.assertRaises(PhoneCalendarError):
            self.bridge.claim_connector('test-approval',changed)
        before=self.event(MARKER,start=old,end=end)
        result=self.bridge.claim_connector('test-approval',before)
        self.assertEqual(result['action'],'update_once')
        self.assertEqual(result['args']['event_id'],'testevent123')
        self.assertNotIn('description',result['args'])
        self.assertEqual(self.bridge.claim_connector('test-approval')['action'],'read_existing')


if __name__=='__main__':
    unittest.main()
