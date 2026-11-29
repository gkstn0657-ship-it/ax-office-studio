"""No network, real calls, credentials, account creation or exposed ports."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
import sys
import tempfile
import unittest
from urllib.parse import parse_qs, urlsplit
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from phone import (PhoneConfig, PhoneService, PhoneError, PhoneConfigurationError,
                   PhoneSecurityError, compute_twilio_signature,
                   validate_twilio_signature, conservative_parse)

ACCOUNT = "AC" + "a" * 32
CALL = "CA" + "b" * 32
TOKEN = "unit-test-secret-never-a-real-token"
FROM = "+12025550101"
TO = "+12025550102"
NOW = datetime.fromisoformat("2026-11-28T12:00:00+09:00").timestamp()


class SignatureTests(unittest.TestCase):
    def test_official_twilio_sdk_vector(self):
        # Published fixture in twilio-python/tests/unit/test_request_validator.py.
        url = "https://mycompany.com/myapp.php?foo=1&bar=2"
        params = {"CallSid": "CA1234567890ABCDE", "Digits": "1234", "From": "+14158675309",
                  "To": "+18005551212", "Caller": "+14158675309"}
        signature = "RSOYDt4T1cUTdK1PDd93/VVr8B8="
        self.assertEqual(compute_twilio_signature("12345", url, params), signature)
        self.assertTrue(validate_twilio_signature("12345", url, params, signature))
        self.assertTrue(validate_twilio_signature("12345", url.replace(".com", ".com:443"), params, signature))
        self.assertFalse(validate_twilio_signature("wrong", url, params, signature))
        self.assertFalse(validate_twilio_signature("12345", url + "&changed=1", params, signature))

    def test_official_multivalue_vector_and_extra_fields(self):
        url = "https://mycompany.com/myapp.php?foo=1&bar=2"
        params = {"Sid": "CA123", "SidAccount": "AC123", "Digits": ["5678", "1234", "1234"]}
        self.assertEqual(compute_twilio_signature("12345", url, params), "IK+Dwps556ElfBT0I3Rgjkr1wJU=")
        sig = compute_twilio_signature(TOKEN, url, params)
        self.assertFalse(validate_twilio_signature(TOKEN, url, {**params, "NewField": "new"}, sig))


class PhoneTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "phone.sqlite3"
        self.config = PhoneConfig(ACCOUNT, TOKEN, FROM, TO, "https://voice.example.com", True)
        self.requests = []
        def fake(request):
            self.requests.append(request)
            return {"sid": CALL, "status": "queued"}
        self.transport = fake
        self.service = PhoneService(self.config, self.db, transport=fake, clock=lambda: NOW)

    def tearDown(self):
        self.temp.cleanup()

    def start(self):
        return self.service.start_test_call("ctx-1", "key-1", explicit_request=True)

    def initial_path(self):
        return urlsplit(parse_qs(self.requests[0].data.decode())["Url"][0]).path + "?" + urlsplit(parse_qs(self.requests[0].data.decode())["Url"][0]).query

    def form(self, **extras):
        return {"AccountSid": ACCOUNT, "CallSid": CALL, "From": FROM, "To": TO, **extras}

    def post(self, path, **extras):
        form = self.form(**extras)
        signature = compute_twilio_signature(TOKEN, self.config.public_base_url + path, form)
        return self.service.handle_voice(form, signature, path)

    def next_path(self, xml):
        uri = urlsplit(ET.fromstring(xml).find("Gather").attrib["action"])
        return uri.path + "?" + uri.query

    def test_disabled_and_explicit_request_guard(self):
        with self.assertRaises(PhoneSecurityError):
            self.service.start_test_call("ctx-1", "key-1")
        disabled = PhoneService(PhoneConfig(ACCOUNT, TOKEN, FROM, TO, "https://voice.example.com", False), self.db, transport=self.transport)
        with self.assertRaises(PhoneConfigurationError):
            disabled.start_test_call("ctx-1", "key-1", explicit_request=True)
        self.assertEqual(self.requests, [])

    def test_public_https_and_single_number_config(self):
        for url in ("http://voice.example.com", "https://localhost", "https://127.0.0.1", "https://192.168.1.4", "https://voice.example.com/path", "https://user:pass@voice.example.com"):
            with self.subTest(url=url), self.assertRaises(PhoneConfigurationError):
                PhoneConfig(ACCOUNT, TOKEN, FROM, TO, url, True).validate()
        for number in ("01012345678", TO + ",+12025550103", "", "https://example.com"):
            with self.subTest(number=number), self.assertRaises(PhoneConfigurationError):
                PhoneConfig(ACCOUNT, TOKEN, FROM, number, "https://voice.example.com", True).validate()

    def test_env_is_opt_in_and_repr_protects_secrets(self):
        config = PhoneConfig.from_env({"TWILIO_AUTH_TOKEN": TOKEN, "TWILIO_TEST_TO_NUMBER": TO})
        self.assertFalse(config.enabled)
        self.assertNotIn(TOKEN, repr(config))
        self.assertNotIn(TO, repr(config))
        self.assertEqual(self.config.status()["test_number_masked"], "***0102")

    def test_only_configured_test_destination_and_no_recording(self):
        self.start()
        request = self.requests[0]
        form = parse_qs(request.data.decode())
        self.assertEqual(form["To"], [TO])
        self.assertEqual(form["From"], [FROM])
        self.assertEqual(form["Record"], ["false"])
        self.assertEqual(form["TimeLimit"], ["180"])
        self.assertTrue(request.full_url.startswith("https://api.twilio.com/"))
        self.assertNotIn(TOKEN, request.full_url)

    def test_persistent_idempotency_and_same_context_different_key(self):
        self.start()
        restarted = PhoneService(self.config, self.db, transport=self.transport, clock=lambda: NOW)
        self.assertTrue(restarted.start_test_call("ctx-1", "key-1", True)["reused"])
        self.assertTrue(restarted.start_test_call("ctx-1", "different-key", True)["reused"])
        with self.assertRaises(PhoneSecurityError):
            restarted.start_test_call("other-context", "key-1", True)
        self.assertEqual(len(self.requests), 1)

    def test_parallel_clicks_dispatch_once(self):
        with ThreadPoolExecutor(max_workers=6) as pool:
            receipts = list(pool.map(lambda _: self.service.start_test_call("ctx-1", "key-1", True), range(12)))
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(sum(not x["reused"] for x in receipts), 1)

    def test_uncertain_post_is_never_automatically_retried(self):
        def timeout(request):
            self.requests.append(request)
            raise TimeoutError(TOKEN + TO)
        service = PhoneService(self.config, self.db, transport=timeout)
        with self.assertRaises(PhoneError) as raised:
            service.start_test_call("ctx-1", "key-1", True)
        self.assertNotIn(TOKEN, str(raised.exception))
        self.assertNotIn(TO, str(raised.exception))
        receipt = service.start_test_call("ctx-1", "key-1", True)
        self.assertTrue(receipt["reused"])
        self.assertEqual(receipt["status"], "uncertain")
        self.assertEqual(len(self.requests), 1)

    def test_signed_korean_ai_gather_and_no_result_before_confirmation(self):
        self.start()
        initial = self.post(self.initial_path())
        self.assertIn("인공지능", initial)
        gather = ET.fromstring(initial).find("Gather")
        self.assertEqual(gather.attrib["language"], "ko-KR")
        self.assertEqual(gather.attrib["actionOnEmptyResult"], "true")
        self.assertEqual(gather.find("Say").attrib["voice"], "Polly.Seoyeon")
        self.assertGreater(int(gather.attrib["speechTimeout"]), 0)
        proposal = self.post(self.next_path(initial), SpeechResult="2026년 12월 4일 오전 10시 가능합니다")
        self.assertIn("12월 4일 10시", proposal)
        self.assertIsNone(self.service.result("ctx-1"))
        final = self.post(self.next_path(proposal), SpeechResult="네 맞아요")
        self.assertIsNotNone(ET.fromstring(final).find("Hangup"))
        result = self.service.result("ctx-1")
        self.assertEqual(result["confirmed_text"], "2026-12-04 10:00 KST")
        self.assertIn("2026년 12월 4일", result["transcript"])
        self.assertEqual(result["call_sid"], CALL)

    def test_bad_signature_wrong_number_and_query_tampering_rejected(self):
        self.start()
        path = self.initial_path()
        with self.assertRaises(PhoneSecurityError):
            self.service.handle_voice(self.form(), "invalid", path)
        original = compute_twilio_signature(TOKEN, self.config.public_base_url + path, self.form())
        with self.assertRaises(PhoneSecurityError):
            self.service.handle_voice(self.form(), original, path + "&extra=1")
        with self.assertRaises(PhoneSecurityError):
            self.post(path, To="+12025550199")
        with self.assertRaises(PhoneSecurityError):
            self.post(path, CallSid="CA" + "c" * 32)

    def test_ambiguous_negative_and_multiple_dates_reprompt(self):
        self.start()
        reply = self.post(self.initial_path())
        for utterance in ("금요일 오전 10시", "2026년 12월 4일 오전 10시는 안 됩니다", "2026-12-04 10:00 또는 2026-12-05 11:00"):
            reply = self.post(self.next_path(reply), SpeechResult=utterance)
            self.assertIsNone(self.service.result("ctx-1"))
            self.assertNotIn("으로 이해했습니다", reply)

    def test_parser_callback_and_duplicate_gather_replay(self):
        calls = []
        def parse(text):
            calls.append(text)
            return {"status": "ready", "proposed_at": "2026-12-04T10:00:00+09:00", "reason": "checked"}
        self.service = PhoneService(self.config, self.db, parser=parse, transport=self.transport, clock=lambda: NOW)
        self.start()
        initial = self.post(self.initial_path())
        path = self.next_path(initial)
        result = self.post(path, SpeechResult="목요일은 어렵고 금요일 오전 10시 가능합니다")
        self.assertEqual(result, self.post(path, SpeechResult="목요일은 어렵고 금요일 오전 10시 가능합니다"))
        self.assertEqual(len(calls), 1)
        with self.assertRaises(PhoneSecurityError):
            self.post(path, SpeechResult="다른 날짜")
        # A bare yes embedded in a correction must never approve.
        correction = self.post(self.next_path(result), SpeechResult="네 아니요 날짜가 달라요")
        self.assertIsNone(self.service.result("ctx-1"))
        self.assertIn("Gather", correction)

    def test_no_and_dtmf_confirmation(self):
        self.start()
        initial = self.post(self.initial_path())
        proposal = self.post(self.next_path(initial), SpeechResult="2026-12-04 10:00")
        rejected = self.post(self.next_path(proposal), Digits="2")
        self.assertIsNone(self.service.result("ctx-1"))
        proposal = self.post(self.next_path(rejected), SpeechResult="2026-12-05 11:00")
        self.post(self.next_path(proposal), Digits="1")
        self.assertEqual(self.service.result("ctx-1")["confirmed_text"], "2026-12-05 11:00 KST")

    def test_empty_gathers_terminate_and_invalid_parser_does_not_approve(self):
        self.service = PhoneService(self.config, self.db, parser=lambda _: {"status": "ready", "proposed_at": "2026-12-04T10:00:00"},
                                    transport=self.transport, clock=lambda: NOW, max_turns=3)
        self.start()
        reply = self.post(self.initial_path())
        reply = self.post(self.next_path(reply), SpeechResult="some time")
        self.assertNotIn("으로 이해했습니다", reply)
        reply = self.post(self.next_path(reply))
        reply = self.post(self.next_path(reply))
        self.assertIsNotNone(ET.fromstring(reply).find("Hangup"))
        self.assertIsNone(self.service.result("ctx-1"))

    def test_transcript_redaction_and_xml_escaping(self):
        self.service = PhoneService(self.config, self.db, parser=lambda _: {"status": "clarify", "reason": "<script>" + TOKEN + TO},
                                    transport=self.transport, clock=lambda: NOW)
        self.start()
        reply = self.post(self.initial_path())
        reply = self.post(self.next_path(reply), SpeechResult="010-1234-5678 " + TOKEN)
        self.assertNotIn(TOKEN, reply)
        self.assertNotIn(TO, reply)
        self.assertIn("&lt;script&gt;", reply)
        with self.service._db() as db:
            text = db.execute("SELECT transcript FROM phone_calls").fetchone()[0]
        self.assertNotIn("010-1234-5678", text)
        self.assertNotIn(TOKEN, text)

    def test_status_callbacks_never_downgrade_and_do_not_place_calls(self):
        self.start()
        uri = urlsplit(parse_qs(self.requests[0].data.decode())["StatusCallback"][0])
        path = uri.path + "?" + uri.query
        self.post(path, CallStatus="completed")
        self.post(path, CallStatus="ringing")
        with self.service._db() as db:
            status = db.execute("SELECT provider_status FROM phone_calls").fetchone()[0]
        self.assertEqual(status, "completed")
        self.assertEqual(len(self.requests), 1)


if __name__ == "__main__":
    unittest.main()
