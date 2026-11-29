"""Offline browser rehearsal; every test forbids real network transport."""
from datetime import datetime, timedelta
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from phone import KST, PhoneError, PhoneSecurityError
from practice import Practice


class PracticeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "practice.sqlite3"
        self.when = (datetime.now(KST) + timedelta(days=7)).replace(hour=10, minute=0, second=0, microsecond=0)
        self.parsed = []
        def parser(text):
            self.parsed.append(text)
            if "모호" in text:
                return {"status": "clarify", "reason": "가능한 날짜 하나를 다시 말씀해 주세요."}
            return {"status": "ready", "proposed_at": self.when.isoformat()}
        self.parser = parser
        self.no_network = patch("urllib.request.OpenerDirector.open", side_effect=AssertionError("network forbidden"))
        self.no_network.start()
        self.practice = Practice(self.path, self.parser)

    def tearDown(self):
        self.no_network.stop()
        self.temp.cleanup()  # Also verifies that SQLite handles close on Windows.

    def test_start_explains_browser_practice_and_ai_without_credentials(self):
        with patch.dict("os.environ", {"TWILIO_AUTH_TOKEN": "must-not-use", "TWILIO_TEST_TO_NUMBER": "+821012345678"}):
            result = self.practice.start("AX-PO-1128:r1")
        self.assertTrue(result["session"])
        self.assertFalse(result["done"])
        self.assertIn("실제 전화는 걸지 않습니다", result["speech"])
        self.assertIn("인공지능", result["speech"])
        self.assertEqual(result["mode"], "browser-practice")
        self.assertNotIn("must-not-use", json.dumps(result))
        self.assertNotIn("+821012345678", json.dumps(result))

    def test_proposal_and_explicit_voice_confirmation_return_transcript(self):
        initial = self.practice.start("order:r1")
        session = initial["session"]
        candidate = self.practice.turn(session, "금요일 오전 열 시 가능합니다", "order:r1")
        self.assertFalse(candidate["done"])
        self.assertIn("으로 이해했습니다", candidate["speech"])
        self.assertNotIn("confirmed_text", candidate)
        confirmed = self.practice.turn(session, "네 맞아요", "order:r1")
        self.assertTrue(confirmed["done"])
        self.assertEqual(confirmed["confirmed_text"], self.when.strftime("%Y-%m-%d %H:%M") + " KST")
        self.assertIn("금요일 오전 열 시", confirmed["transcript"])
        self.assertIn("별도 승인", confirmed["speech"])
        self.assertEqual(self.practice.turn(session, "네", "order:r1"), confirmed)

    def test_clarification_then_rejection_does_not_confirm(self):
        initial = self.practice.start("order:r1")
        session = initial["session"]
        unclear = self.practice.turn(session, "모호한 시간", "order:r1")
        self.assertIn("다시", unclear["speech"])
        proposed = self.practice.turn(session, "금요일 오전 10시", "order:r1")
        self.assertNotIn("confirmed_text", proposed)
        no = self.practice.turn(session, "아니요", "order:r1")
        self.assertFalse(no["done"])
        self.assertNotIn("confirmed_text", no)

    def test_same_agenda_can_have_multiple_distinct_rehearsals(self):
        first = self.practice.start("same-order:r2")
        second = self.practice.start("same-order:r2")
        self.assertNotEqual(first["session"], second["session"])
        self.practice.turn(first["session"], "가능한 시간", "same-order:r2")
        first_done = self.practice.turn(first["session"], "네", "same-order:r2")
        self.assertTrue(first_done["done"])
        second_turn = self.practice.turn(second["session"], "모호", "same-order:r2")
        self.assertFalse(second_turn["done"])
        with self.practice._db() as db:
            count = db.execute("SELECT COUNT(DISTINCT phone_context) FROM practice_sessions").fetchone()[0]
        self.assertEqual(count, 2)

    def test_restart_continues_persisted_signed_internal_dialogue(self):
        first = self.practice.start("order:r3")
        session = first["session"]
        self.practice.turn(session, "다음 금요일 오전 10시", "order:r3")
        restarted = Practice(self.path, self.parser)
        done = restarted.turn(session, "네", "order:r3")
        self.assertTrue(done["done"])
        self.assertIn("confirmed_text", done)

    def test_cross_context_and_unknown_sessions_are_rejected(self):
        first = self.practice.start("one:r1")
        with self.assertRaises(PhoneSecurityError):
            self.practice.turn(first["session"], "네", "two:r1")
        with self.assertRaises(PhoneSecurityError):
            self.practice.turn("nonexistent", "네", "one:r1")
        self.assertEqual(self.parsed, [])

    def test_arbitrary_real_destination_and_oversized_input_not_accepted(self):
        with self.assertRaises(PhoneError):
            self.practice.start("+821012345678")
        first = self.practice.start("order")
        with self.assertRaises(TypeError):
            self.practice.start("order", to="+821012345678")
        with self.assertRaises(PhoneError):
            self.practice.turn(first["session"], "x" * 1201, "order")

    def test_agenda_questions_receive_original_context_not_session_context(self):
        calls = []
        def info(context_id, text):
            calls.append((context_id, text))
            return "루멘 미니 촬영 일정입니다. 변경 수수료는 15만 원입니다." if "비용" in text else None
        practice = Practice(self.path, self.parser, dialogue_info=info)
        first = practice.start("AX-LUMENFILM01:r7")
        reply = practice.turn(first["session"], "변경 비용이 얼마인가요", "AX-LUMENFILM01:r7")
        self.assertEqual(calls, [("AX-LUMENFILM01:r7", "변경 비용이 얼마인가요")])
        self.assertIn("15만 원", reply["speech"])
        self.assertFalse(reply["done"])
        self.assertNotIn("confirmed_text", reply)
        self.assertEqual(self.parsed, [])


if __name__ == "__main__":
    unittest.main()
