"""Office questions during a signed fake phone call: no network or real calls."""
import json
from contextlib import closing
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from phone import PhoneConfig, PhoneService, PhoneSecurityError, compute_twilio_signature
from test_phone import ACCOUNT, CALL, TOKEN, FROM, TO, NOW


class OfficeQuestionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "phone.sqlite3"
        self.now = NOW
        self.config = PhoneConfig(ACCOUNT, TOKEN, FROM, TO, "https://voice.example.com", True)
        self.requests = []
        self.info_calls = []
        self.parser_calls = []
        self.answers = {"일정 알려주세요": "출시는 12월 10일이고 촬영은 12월 4일입니다.",
                        "수수료 얼마인가요": "이 발주서의 일정 변경 수수료는 120,000원입니다.",
                        "출시 연기 영향이 뭔가요": "시제품 영업 시연은 유지하고 최종 양산품 촬영을 조율합니다."}
        def transport(request):
            self.requests.append(request)
            return {"sid": CALL, "status": "queued"}
        self.transport = transport
        def information(context, text):
            self.info_calls.append((context, text))
            return self.answers.get(text)
        self.information = information
        self.service = PhoneService(self.config, self.path, transport=self.transport,
            clock=lambda: self.now, dialogue_info=self.information)

    def start(self):
        self.service.start_test_call("order-case-1", "test-call-1", explicit_request=True)
        uri = urlsplit(parse_qs(self.requests[0].data.decode())["Url"][0])
        return self.post(uri.path + "?" + uri.query)

    def post(self, path, speech=None, digits=None):
        form = {"AccountSid": ACCOUNT, "CallSid": CALL, "From": FROM, "To": TO}
        if speech is not None:
            form["SpeechResult"] = speech
        if digits is not None:
            form["Digits"] = digits
        signature = compute_twilio_signature(TOKEN, self.config.public_base_url + path, form)
        return self.service.handle_voice(form, signature, path)

    def next_path(self, xml):
        uri = urlsplit(ET.fromstring(xml).find("Gather").attrib["action"])
        return uri.path + "?" + uri.query

    def row(self):
        with self.service._db() as db:
            return dict(db.execute("SELECT * FROM phone_calls WHERE context_id='order-case-1'").fetchone())

    def test_ai_greeting_offers_office_schedule_questions(self):
        xml = self.start()
        self.assertIn("인공지능", xml)
        self.assertIn("테스트 전화", xml)
        self.assertIn("업무 일정도 물어보실 수 있습니다", xml)
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.info_calls, [])

    def test_agenda_fee_and_impact_are_read_only_answers_in_same_context(self):
        def parser(_text):
            self.fail("An information request must not reach the scheduling parser")
        self.service = PhoneService(self.config, self.path, parser=parser, transport=self.transport,
            clock=lambda: self.now, dialogue_info=self.information)
        xml = self.start()
        for question, answer in self.answers.items():
            xml = self.post(self.next_path(xml), question)
            self.assertIn(answer, xml)
            self.assertIn("더 물어보세요", xml)
            self.assertEqual(self.row()["stage"], "collect")
            self.assertEqual(self.row()["proposal"], "")
            self.assertEqual(self.row()["attempts"], 0)
            self.assertIsNone(self.service.result("order-case-1"))
        self.assertEqual([context for context, _ in self.info_calls], ["order-case-1"] * 3)
        self.assertEqual(len(self.requests), 1)

    def test_replayed_question_does_not_invoke_callback_twice(self):
        xml = self.start()
        path = self.next_path(xml)
        answered = self.post(path, "일정 알려주세요")
        self.assertEqual(answered, self.post(path, "일정 알려주세요"))
        self.assertEqual(len(self.info_calls), 1)
        self.assertEqual(self.row()["turn"], 1)
        with self.assertRaises(PhoneSecurityError):
            self.post(path, "수수료 얼마인가요")
        self.assertEqual(len(self.info_calls), 1)

    def test_information_questions_do_not_exhaust_scheduling_attempts(self):
        self.service = PhoneService(self.config, self.path, transport=self.transport,
            clock=lambda: self.now, max_turns=3, dialogue_info=self.information)
        xml = self.start()
        for _ in range(5):
            xml = self.post(self.next_path(xml), "일정 알려주세요")
            self.assertIsNotNone(ET.fromstring(xml).find("Gather"))
        self.assertEqual(self.row()["attempts"], 0)
        xml = self.post(self.next_path(xml), "2026년 12월 4일 오전 10시 가능합니다")
        self.assertIn("으로 이해했습니다", xml)
        self.assertEqual(self.row()["attempts"], 1)
        xml = self.post(self.next_path(xml), "네")
        self.assertIsNotNone(ET.fromstring(xml).find("Hangup"))
        self.assertEqual(self.service.result("order-case-1")["confirmed_text"], "2026-12-04 10:00 KST")

    def test_information_callback_is_not_used_in_explicit_confirmation(self):
        self.answers["네"] = "THIS MUST NOT BE READ"
        xml = self.start()
        xml = self.post(self.next_path(xml), "2026년 12월 4일 오전 10시 가능합니다")
        previous = len(self.info_calls)
        xml = self.post(self.next_path(xml), "네")
        self.assertEqual(len(self.info_calls), previous)
        self.assertNotIn("THIS MUST NOT BE READ", xml)
        self.assertIsNotNone(self.service.result("order-case-1"))

    def test_question_after_ambiguous_candidate_still_answers_without_proposal(self):
        xml = self.start()
        xml = self.post(self.next_path(xml), "2026-12-04 10:00 또는 2026-12-05 11:00")
        self.assertEqual(self.row()["stage"], "collect")
        attempts = self.row()["attempts"]
        xml = self.post(self.next_path(xml), "수수료 얼마인가요")
        self.assertIn("120,000원", xml)
        self.assertEqual(self.row()["attempts"], attempts)
        self.assertEqual(self.row()["proposal"], "")

    def test_question_containing_date_time_does_not_become_candidate(self):
        question = "2026-12-04 10:00 일정의 수수료 얼마인가요"
        self.answers[question] = "발주서에서 확인한 수수료는 120,000원입니다."
        xml = self.start()
        xml = self.post(self.next_path(xml), question)
        self.assertIn("120,000원", xml)
        self.assertNotIn("으로 이해했습니다", xml)
        self.assertIsNone(self.service.result("order-case-1"))
        self.assertEqual(self.row()["proposal"], "")

    def test_callback_failure_and_xml_content_are_scrubbed_and_not_proposals(self):
        def failed(_context, _text):
            raise RuntimeError(TOKEN + TO)
        self.service = PhoneService(self.config, self.path, transport=self.transport,
            clock=lambda: self.now, dialogue_info=failed)
        xml = self.start()
        xml = self.post(self.next_path(xml), "일정 알려주세요")
        self.assertIn("지금 확인하지 못했습니다", xml)
        self.assertNotIn(TOKEN, xml)
        self.assertNotIn(TO, xml)
        self.assertEqual(self.row()["proposal"], "")
        self.service.dialogue_info = lambda _ctx, _text: "<script>" + TOKEN + TO
        xml = self.post(self.next_path(xml), "수수료 얼마인가요")
        self.assertIn("&lt;script&gt;", xml)
        self.assertNotIn(TOKEN, xml)
        self.assertNotIn(TO, xml)
        self.assertNotIn(TOKEN, self.row()["transcript"])

    def test_lifetime_limit_applies_even_to_only_information_questions(self):
        xml = self.start()
        self.now += 181
        xml = self.post(self.next_path(xml), "일정 알려주세요")
        self.assertIsNotNone(ET.fromstring(xml).find("Hangup"))
        self.assertEqual(self.row()["stage"], "incomplete")
        self.assertEqual(self.info_calls, [])
        self.assertIsNone(self.service.result("order-case-1"))

    def test_total_turn_limit_bounds_information_only_dialogue(self):
        self.service = PhoneService(self.config, self.path, transport=self.transport,
            clock=lambda: self.now, max_turns=2, dialogue_info=self.information)
        xml = self.start()
        for _ in range(self.service.max_total_turns):
            xml = self.post(self.next_path(xml), "일정 알려주세요")
            self.assertIsNotNone(ET.fromstring(xml).find("Gather"))
        calls = len(self.info_calls)
        xml = self.post(self.next_path(xml), "일정 알려주세요")
        self.assertIsNotNone(ET.fromstring(xml).find("Hangup"))
        self.assertEqual(len(self.info_calls), calls)

    def test_date_then_time_and_time_then_date_use_only_explicit_fragments(self):
        xml = self.start()
        xml = self.post(self.next_path(xml), "2026년 12월 4일")
        self.assertEqual(self.row()["fragment"], "2026년 12월 4일")
        xml = self.post(self.next_path(xml), "오전 10시")
        self.assertIn("12월 4일 10시", xml)
        self.assertEqual(self.row()["stage"], "confirm")
        self.assertEqual(self.row()["fragment"], "")
        xml = self.post(self.next_path(xml), digits="2")
        xml = self.post(self.next_path(xml), "오후 2시")
        xml = self.post(self.next_path(xml), "2026년 12월 5일")
        self.assertIn("12월 5일 14시", xml)
        self.assertIsNone(self.service.result("order-case-1"))

    def test_denial_and_information_question_clear_old_fragment(self):
        xml = self.start()
        xml = self.post(self.next_path(xml), "2026년 12월 4일")
        xml = self.post(self.next_path(xml), "아니요 그날은 안 됩니다")
        self.assertEqual(self.row()["fragment"], "")
        xml = self.post(self.next_path(xml), "오전 10시")
        self.assertNotIn("으로 이해했습니다", xml)
        xml = self.post(self.next_path(xml), "일정 알려주세요")
        self.assertEqual(self.row()["fragment"], "")
        xml = self.post(self.next_path(xml), "2026년 12월 5일")
        self.assertNotIn("으로 이해했습니다", xml)

    def test_new_date_replaces_old_fragment_and_explicit_rejection_resets_it(self):
        xml = self.start()
        xml = self.post(self.next_path(xml), "2026년 12월 4일")
        xml = self.post(self.next_path(xml), "2026년 12월 5일")
        xml = self.post(self.next_path(xml), "오전 10시")
        self.assertIn("12월 5일 10시", xml)
        xml = self.post(self.next_path(xml), "아니요")
        self.assertEqual(self.row()["fragment"], "")
        xml = self.post(self.next_path(xml), "오후 2시")
        self.assertNotIn("으로 이해했습니다", xml)
        self.assertEqual(self.row()["stage"], "collect")

    def test_older_persistent_database_migrates_without_replacing_call(self):
        legacy = Path(self.temp.name) / "legacy.sqlite3"
        with closing(sqlite3.connect(legacy)) as db, db:
            db.execute("CREATE TABLE phone_calls(context_id TEXT PRIMARY KEY, idempotency_key TEXT UNIQUE NOT NULL, callback_token TEXT NOT NULL, call_sid TEXT UNIQUE, dispatch_status TEXT NOT NULL, provider_status TEXT NOT NULL DEFAULT '', stage TEXT NOT NULL DEFAULT 'collect', proposal TEXT NOT NULL DEFAULT '', confirmed_text TEXT NOT NULL DEFAULT '', transcript TEXT NOT NULL DEFAULT '[]', turn INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL, updated_at REAL NOT NULL)")
            db.execute("INSERT INTO phone_calls(context_id,idempotency_key,callback_token,call_sid,dispatch_status,created_at,updated_at) VALUES(?,?,?,?,?,?,?)", ("oldcase", "oldkey", "old-callback-token", CALL, "submitted", NOW, NOW))
        service = PhoneService(self.config, legacy, transport=self.transport, clock=lambda: NOW, dialogue_info=self.information)
        self.assertTrue(service.start_test_call("oldcase", "oldkey", explicit_request=True)["reused"])
        with service._db() as db:
            old = dict(db.execute("SELECT * FROM phone_calls WHERE context_id='oldcase'").fetchone())
        self.assertEqual(old["callback_token"], "old-callback-token")
        self.assertEqual(old["attempts"], 0)
        self.assertEqual(old["fragment"], "")
        self.assertEqual(self.requests, [])


if __name__ == "__main__":
    unittest.main()
