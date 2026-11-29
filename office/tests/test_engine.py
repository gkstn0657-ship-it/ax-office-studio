import concurrent.futures
import tempfile
import unittest
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine import Engine, KST


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.engine = Engine(Path(self.tmp.name) / 'ledger.sqlite3')
        self.engine.bootstrap()
        self.clock = datetime(2031, 4, 7, 9, 0, tzinfo=KST)  # Monday fixture, not application seed.

    def tearDown(self):
        self.tmp.cleanup()

    def proposal(self, day_offset=60, hour=10, **kwargs):
        when = datetime.now(KST) + timedelta(days=day_offset)
        return self.engine.propose(when.strftime('%Y-%m-%d') + f' 오전 {hour}시 가능합니다', **kwargs)

    def test_negative_weekday_excluded_and_kst(self):
        p = self.engine.parse('목요일은 어렵고 금요일 오전 10시 가능합니다', self.clock)
        self.assertEqual(p['status'], 'ready')
        self.assertEqual(p['proposed_at'], '2031-04-11T10:00:00+09:00')
        self.assertEqual(len(p['rejected']), 1)

    def test_negative_time_excluded(self):
        p = self.engine.parse('금요일 오전 10시는 안 되고 오후 2시 가능합니다', self.clock)
        self.assertEqual(p['status'], 'ready')
        self.assertEqual(p['proposed_at'], '2031-04-11T14:00:00+09:00')

    def test_two_dates_or_two_times_require_question(self):
        for text in ['목요일 오전 10시 또는 금요일 오후 2시 가능합니다', '금요일 오전 10시 또는 오후 2시 가능합니다']:
            self.assertEqual(self.engine.parse(text, self.clock)['status'], 'clarify')

    def test_missing_or_invalid_time_not_guessed(self):
        for text in ['금요일 가능합니다', '금요일 10시 가능합니다', '금요일 오후 25시', '2031-02-30 오전 10시']:
            self.assertEqual(self.engine.parse(text, self.clock)['status'], 'clarify')

    def test_only_refusals_no_proposal(self):
        self.assertEqual(self.engine.parse('금요일 오전 10시는 불가능합니다', self.clock)['status'], 'noop')

    def test_uncertain_or_question_is_not_confirmation(self):
        for text in ['아마 금요일 오전 10시 가능할 수도 있습니다', '금요일 오전 10시쯤', '금요일 오전 10시 가능할까요?']:
            self.assertEqual(self.engine.parse(text, self.clock)['status'], 'clarify')

    def test_relative_date_and_24_hour(self):
        self.assertEqual(self.engine.parse('내일 14:30 가능', self.clock)['proposed_at'], '2031-04-08T14:30:00+09:00')

    def test_spoken_korean_hour_and_half(self):
        self.assertEqual(self.engine.parse('금요일 오전 열 시 반 가능합니다', self.clock)['proposed_at'], '2031-04-11T10:30:00+09:00')
        self.assertEqual(self.engine.parse('금요일 오후 두 시 삼십 분 가능합니다', self.clock)['proposed_at'], '2031-04-11T14:30:00+09:00')

    def test_release_delay_keeps_sales_and_flags_shooting(self):
        before = self.engine.state()
        original = {e['kind']: e for e in before['calendar_events']}
        release = datetime.fromisoformat(before['project']['release_after']) + timedelta(days=7)
        changed = self.engine.delay(release.date().isoformat(), request_id='delay1')
        actions = {i['kind']: i['action'] for i in changed['impacts']}
        self.assertEqual(actions, {'sales_demo': 'maintain', 'shooting': 'ask_alternative'})
        for event in changed['state']['calendar_events']:
            self.assertEqual(event['start'], original[event['kind']]['start'])
            self.assertEqual(event['event_id'], original[event['kind']]['event_id'])
        self.assertTrue(self.engine.delay(release.date().isoformat(), request_id='delay1')['repeated'])

    def test_approval_exactly_once_preserves_id_and_persists(self):
        before = self.engine.state()
        p = self.proposal(request_id='reply1')
        self.assertEqual(p['status'], 'pending')
        self.assertEqual(self.engine.state()['effects'], [])
        approved = self.engine.decide(p['command_id'], request_id='approval1')
        again = self.engine.decide(p['command_id'], request_id='approval2')
        self.assertEqual(approved['status'], 'approved')
        self.assertTrue(again['repeated'])
        reopened = Engine(self.engine.db_path).state()
        self.assertEqual(len(reopened['effects']), 2)
        self.assertEqual({e['event_id'] for e in before['calendar_events']}, {e['event_id'] for e in reopened['calendar_events']})
        shoot = next(e for e in reopened['calendar_events'] if e['kind'] == 'shooting')
        self.assertEqual(shoot['start'], p['proposal']['proposed_at'])
        self.assertTrue(all(not e['external_sent'] for e in reopened['effects']))

    def test_rejection_never_mutates_calendar_or_sends(self):
        before = self.engine.state()['calendar_events']
        p = self.proposal()
        self.assertEqual(self.engine.decide(p['command_id'], 'reject')['status'], 'rejected')
        self.assertEqual(self.engine.decide(p['command_id'], 'approve')['status'], 'conflict')
        self.assertEqual(self.engine.state()['calendar_events'], before)
        self.assertEqual(self.engine.state()['effects'], [])

    def test_concurrent_approval_one_set_of_effects(self):
        p = self.proposal()
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda n: self.engine.decide(p['command_id'], request_id=f'approve-{n}'), range(8)))
        self.assertTrue(all(r['status'] == 'approved' for r in results))
        self.assertEqual(len(self.engine.state()['effects']), 2)

    def test_stale_proposal_cannot_overwrite_newer_approval(self):
        p1, p2 = self.proposal(60), self.proposal(61)
        self.engine.decide(p2['command_id'])
        self.assertEqual(self.engine.decide(p1['command_id'])['status'], 'stale')
        shoot = next(e for e in self.engine.state()['calendar_events'] if e['kind'] == 'shooting')
        self.assertEqual(shoot['start'], p2['proposal']['proposed_at'])

    def test_two_orders_not_summed_or_overwritten(self):
        self.assertEqual(self.proposal()['proposal']['cost'], 120000)
        self.engine.bootstrap('AX-LUMENFILM01')
        p = self.proposal(61)
        self.assertEqual(p['proposal']['cost'], 150000)
        self.assertEqual(p['proposal']['order_ref'], 'AX-LUMENFILM01')
        self.assertEqual([o['change_fee'] for o in self.engine.state()['purchase_orders']], [120000, 150000])

    def test_request_id_conflict_and_original_text_preserved(self):
        p = self.proposal(request_id='reply', original_text='전체 회신 원문')
        self.assertEqual(p['proposal']['original_text'], '전체 회신 원문')
        with self.assertRaises(ValueError):
            self.proposal(request_id='reply', original_text='다른 원문')
        self.assertEqual(len(self.engine.state()['commands']), 1)

    def test_new_reply_supersedes_old_before_either_is_approved(self):
        first, second = self.proposal(60), self.proposal(61)
        self.assertEqual(self.engine.decide(first['command_id'])['status'], 'stale')
        self.assertEqual(self.engine.state()['effects'], [])
        self.assertEqual(self.engine.decide(second['command_id'])['status'], 'approved')

    def test_identical_reply_can_be_resubmitted_after_revision_change(self):
        first = self.proposal(60, request_id='first-reply')
        duplicate = self.proposal(60)
        self.assertEqual(duplicate['command_id'], first['command_id'])
        self.engine.decide(first['command_id'])
        new = self.proposal(60, request_id='new-reply')
        self.assertNotEqual(new['command_id'], first['command_id'])
        self.assertEqual(new['status'], 'pending')
        replay = self.proposal(60, request_id='first-reply')
        self.assertEqual(replay['command_id'], first['command_id'])
        self.assertEqual(replay['status'], 'approved')


if __name__ == '__main__':
    unittest.main()
