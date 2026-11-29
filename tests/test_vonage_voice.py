"""Synthetic accounts/signatures, generated temporary RSA keys; no real calls."""
import base64
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta
import hashlib
import hmac
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import vonage_voice as voice
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

APP = "11111111-2222-4333-8444-555555555555"
API = "fixture-account-key"
SECRET = "fixture-signature-secret-for-unit-tests-only"
DEST = "+821012345678"


def b64(raw):
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


class VonageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.pem = cls.key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                      serialization.NoEncryption())

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name)
        key_path = self.path / "fixture-private.pem"
        key_path.write_bytes(self.pem)
        self.now = time.time()
        self.when = (datetime.fromtimestamp(self.now, voice.KST) + timedelta(days=7)).replace(hour=14, minute=30, second=0, microsecond=0)
        self.config = voice.VonageConfig(APP, API, SECRET, str(key_path), "https://voice.example.com", True)
        self.requests, self.call_ids, self.parses = [], [], []
        def parse(text):
            self.parses.append(text)
            if "모호" in text or not text.strip():
                return {"status": "clarify"}
            return {"status": "ready", "proposed_at": self.when.isoformat()}
        self.parser = parse
        self.service = voice.VonageVoice(self.config, self.path / "calls.sqlite3", parse,
                                         transport=self.transport, clock=lambda: self.now)

    def tearDown(self):
        self.temp.cleanup()  # Validates immediate Windows SQLite connection close.

    def transport(self, request):
        self.requests.append(request)
        call_id = str(uuid.uuid4())
        self.call_ids.append(call_id)
        return {"uuid": call_id, "status": "started", "direction": "outbound"}

    def start(self, task="job:1", destination=DEST, request="req:1", operator="operator:1"):
        return self.service.start(task, destination, operator_id=operator, request_id=request,
                                  contact_authorized=True, explicit_request=True, agenda="촬영 일정 조율")

    def token(self, raw, *, jti=None, claims=None, secret=SECRET, algorithm="HS256"):
        header = b64(json.dumps({"alg": algorithm, "typ": "JWT"}).encode())
        values = {"iat": int(self.now), "jti": jti or str(uuid.uuid4()), "iss": "Vonage",
                  "api_key": API, "application_id": APP, "payload_hash": hashlib.sha256(raw).hexdigest()}
        values.update(claims or {})
        payload = b64(json.dumps(values).encode())
        unsigned = header + "." + payload
        mac = hmac.new(secret.encode(), unsigned.encode(), hashlib.sha256).digest()
        return "Bearer " + unsigned + "." + b64(mac)

    def callback(self, kind, query, *, text=None, digits=None, status=None, call_id=None,
                 destination=DEST, confidence=0.95, claims=None, raw_override=None):
        body = {"uuid": call_id or self.call_ids[-1], "to": destination[1:]}
        if text is not None:
            body["speech"] = {"results": [{"text": text, "confidence": str(confidence)}]}
        if digits is not None:
            body["dtmf"] = {"digits": digits}
        if status:
            body["status"] = status
        raw = raw_override if raw_override is not None else json.dumps(body, ensure_ascii=False).encode()
        return self.service.webhook(kind, raw, self.token(raw, claims=claims), query)

    def input_query(self, actions=None):
        if actions is None:
            actions = json.loads(self.requests[-1].data)["ncco"]
        url = next(action["eventUrl"][0] for action in actions if action["action"] == "input")
        return {key: value[0] for key, value in parse_qs(urlsplit(url).query).items()}

    def event_query(self):
        url = json.loads(self.requests[-1].data)["event_url"][0]
        return urlsplit(url).query

    def confirm(self):
        actions = self.callback("input", self.input_query(), text="다음 금요일 오후 두 시 반 가능합니다")
        self.assertIsNone(self.service.result("job:1"))
        final = self.callback("input", self.input_query(actions), text="네 맞아요")
        self.assertEqual(len(final), 1)  # Final talk ends the NCCO/call; no further input.
        return self.service.result("job:1")

    def start_calendar_fixture(self, *, injected=False, earliest=None):
        # Exercise both provenance paths. Even the configured-default transport
        # is replaced here with an in-memory fixture before it is captured.
        if not injected:
            with patch.object(voice, "_http", side_effect=self.transport):
                self.service = voice.VonageVoice(self.config, self.path / "owner-fixture.sqlite3",
                                                 self.parser, clock=lambda: self.now)
        return self.service.start("owner-job", DEST, operator_id="operator:1", request_id="owner-req",
                                  contact_authorized=True, explicit_request=True,
                                  calendar_test_from=earliest or self.when.date().isoformat())

    def calendar_review(self):
        prompt=self.callback("input",self.input_query(),text="가능한 촬영 일시를 말씀드립니다")
        self.assertIn(f"{self.when.hour}시 {self.when.minute}분",prompt[0]["text"])
        self.assertIsNone(self.service.result("owner-job"))
        review=self.callback("input",self.input_query(prompt),text="네")
        self.assertIn("구글 캘린더",review[0]["text"])
        self.assertIn("초대 발송과 비용 결제는 없습니다",review[0]["text"])
        self.assertIn("일정 등록을 승인합니다",review[0]["text"])
        self.assertIn(f"{self.when.hour}시 {self.when.minute}분",review[0]["text"])
        self.assertIsNone(self.service.result("owner-job"))
        return review

    def test_owner_calendar_requires_separate_disclosed_approval_and_replay_is_idempotent(self):
        receipt=self.start_calendar_fixture()
        greeting=json.loads(self.requests[0].data)["ncco"][0]["text"]
        self.assertIn("본인이 신청한",greeting)
        self.assertIn("비공개 검증 일정 등록",greeting)
        review=self.calendar_review()
        query=self.input_query(review)
        for text,digits,confidence in (("네",None,.96),(None,"1",.96),
                                       ("일정 등록을 승인합니다",None,.30),("승인합니다",None,.95)):
            with self.subTest(answer=text,digits=digits):
                reprompt=self.callback("input",query,text=text,digits=digits,confidence=confidence)
                self.assertEqual(reprompt[0]["text"],review[0]["text"])
                self.assertIsNone(self.service.result("owner-job"))
                query=self.input_query(reprompt)
        decision=self.callback("input",query,text="일정 등록을 승인합니다.")
        self.assertEqual(len(decision),1)
        self.assertEqual(decision,self.callback("input",query,text="일정 등록을 승인합니다."))
        self.assertTrue(self.service.owner_calendar_approved(receipt["call_id"],"owner-job"))
        with self.service._db() as db:
            binding=db.execute("SELECT review_event,decision_event FROM vonage_owner_calendar").fetchone()
            self.assertNotEqual(binding["review_event"],binding["decision_event"])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM vonage_webhooks WHERE turn=?",
                                        (int(query["turn"]),)).fetchone()[0],1)
        self.assertEqual(len(self.requests),1)

    def test_calendar_refusal_keeps_candidate_out_of_approval(self):
        receipt=self.start_calendar_fixture()
        review=self.calendar_review()
        answer=self.callback("input",self.input_query(review),text="등록을 승인하지 않겠습니다")
        self.assertEqual(len(answer),1)
        self.assertIsNone(self.service.result("owner-job"))
        self.assertEqual(self.service.recent("operator:1")[0]["stage"],"declined")
        with self.assertRaises(voice.VoiceSecurityError):
            self.service.owner_calendar_approved(receipt["call_id"],"owner-job")

    def test_regular_confirmed_call_cannot_claim_owner_calendar_approval(self):
        with patch.object(voice,"_http",side_effect=self.transport):
            self.service=voice.VonageVoice(self.config,self.path/"ordinary.sqlite3",self.parser,clock=lambda:self.now)
        self.start()
        result=self.confirm()
        self.assertFalse(self.service.owner_calendar_approved(result["call_id"],"job:1"))
        self.assertTrue(self.service.verify_result(result["call_id"],"job:1")["signature_verified"])

    def test_owner_calendar_turn_limit_before_explicit_decision(self):
        self.config=replace(self.config,max_turns=3)
        receipt=self.start_calendar_fixture()
        review=self.calendar_review()
        end=self.callback("input",self.input_query(review),text="일정 등록을 승인합니다")
        self.assertEqual(len(end),1)
        self.assertEqual(self.service.recent("operator:1")[0]["stage"],"incomplete")
        self.assertIsNone(self.service.result("owner-job"))
        with self.assertRaises(voice.VoiceSecurityError):
            self.service.owner_calendar_approved(receipt["call_id"],"owner-job")

    def test_owner_calendar_rejects_before_release_and_low_confidence_date(self):
        receipt=self.start_calendar_fixture(earliest=(self.when.date()+timedelta(days=1)).isoformat())
        ask=self.callback("input",self.input_query(),text="후보 시각",confidence=.3)
        self.assertEqual(self.parses,[])
        follow=self.callback("input",self.input_query(ask),text="출시 연기 전 촬영")
        self.assertIn("이후",follow[0]["text"])
        self.assertEqual(self.service.recent("operator:1")[0]["stage"],"collect")
        with self.assertRaises(voice.VoiceSecurityError):
            self.service.owner_calendar_approved(receipt["call_id"],"owner-job")

    def test_owner_calendar_refuses_injected_transport_after_explicit_approval(self):
        receipt=self.start_calendar_fixture(injected=True)
        review=self.calendar_review()
        self.callback("input",self.input_query(review),text="일정 등록을 승인합니다")
        self.assertFalse(self.service.result("owner-job")["proof"]["live_dispatch"])
        with self.assertRaises(voice.VoiceSecurityError):
            self.service.owner_calendar_approved(receipt["call_id"],"owner-job")

    def test_owner_calendar_detects_mismatched_review_or_decision_ledger(self):
        receipt=self.start_calendar_fixture()
        review=self.calendar_review()
        self.callback("input",self.input_query(review),text="일정 등록을 승인합니다")
        with self.service._db() as db:
            record=db.execute("SELECT review_event,decision_event FROM vonage_owner_calendar").fetchone()
            ask_id,approve_id=record["review_event"],record["decision_event"]
            first=db.execute("SELECT account_digest,response FROM vonage_webhooks WHERE id=?",(ask_id,)).fetchone()
        checks=[("UPDATE vonage_owner_calendar SET decision_event=? WHERE task_id=?","owner-job",ask_id,approve_id),
                ("UPDATE vonage_webhooks SET account_digest=? WHERE id=?",ask_id,"another-account",first["account_digest"]),
                ("UPDATE vonage_webhooks SET response=? WHERE id=?",ask_id,'[{"action":"talk","text":"다른 일정"}]',first["response"]),
                ("UPDATE vonage_webhooks SET signature_verified=? WHERE id=?",ask_id,0,1)]
        for sql,record_id,different,original in checks:
            with self.subTest(sql=sql):
                with self.service._db() as db:db.execute(sql,(different,record_id))
                self.assertFalse(self.service.owner_calendar_approved(receipt["call_id"],"owner-job"))
                with self.service._db() as db:db.execute(sql,(original,record_id))
                self.assertTrue(self.service.owner_calendar_approved(receipt["call_id"],"owner-job"))

    def test_configuration_is_disabled_by_default_and_secrets_not_in_repr(self):
        config = voice.VonageConfig.from_env({})
        self.assertFalse(config.enabled)
        self.assertFalse(config.status()["configured"])
        self.assertNotIn(SECRET, repr(self.config))
        self.assertNotIn(API, repr(self.config))
        self.assertEqual(voice.VonageConfig.from_env({"VONAGE_ALLOWED_COUNTRY_CODES": "82,1,82"}).allowed_country_codes, ("82", "1"))
        for url in ("https://[invalid", "https://voice.example.com:invalid", "https://voice.example.com:444"):
            with self.subTest(url=url), self.assertRaises(voice.VoiceError):
                replace(self.config, public_base_url=url).validate()

    def test_operator_and_contact_authorization_are_both_required(self):
        for fields in ({}, {"explicit_request": True}, {"contact_authorized": True}):
            with self.subTest(fields=fields), self.assertRaises(voice.VoiceSecurityError):
                self.service.start("job", DEST, operator_id="operator:1", request_id="r", **fields)
        with self.assertRaises(voice.VoiceSecurityError):
            self.service.start("job", DEST, operator_id="", request_id="r", explicit_request=True, contact_authorized=True)
        self.assertEqual(self.requests, [])

    def test_dynamic_korean_business_mobile_and_seoul_destinations(self):
        self.start()
        first_id = self.call_ids[-1]
        self.callback("event", self.event_query(), status="completed", call_id=first_id)
        second = self.start("job:2", "+82212345678", "req:2")
        payloads = [json.loads(request.data) for request in self.requests]
        self.assertEqual(payloads[0]["to"], [{"type": "phone", "number": "821012345678"}])
        self.assertEqual(payloads[1]["to"], [{"type": "phone", "number": "82212345678"}])
        self.assertTrue(payloads[1]["random_from_number"])
        self.assertNotIn("from", payloads[1])  # No invented 02/010 caller identity.
        self.assertNotEqual(first_id, second["call_id"])

    def test_trial_configuration_requires_registered_international_number(self):
        env = {"VONAGE_ACCOUNT_MODE": "trial", "VONAGE_TRIAL_REGISTERED_NUMBER": DEST}
        self.assertEqual(voice.VonageConfig.from_env(env).trial_registered_number, DEST)
        self.assertEqual(voice.VonageConfig.from_env({}).account_mode, "application")
        trial = replace(self.config, account_mode="trial", trial_registered_number=DEST)
        self.assertTrue(trial.status()["configured"])
        self.assertEqual(trial.status()["caller_selection"], "signup_number_test")
        self.assertNotIn(DEST, repr(trial))
        self.assertNotIn(DEST, json.dumps(trial.status()))
        for invalid in ("", "01012345678", "+12025550101", "+8201012345678", "+8210１２３４５６７８", DEST + "," + DEST):
            with self.subTest(invalid=invalid):
                self.assertFalse(replace(trial, trial_registered_number=invalid).status()["configured"])
        self.assertIn("VONAGE_TRIAL_REGISTERED_NUMBER", replace(trial, trial_registered_number="").status()["missing_fields"])
        self.assertNotIn("VONAGE_TRIAL_REGISTERED_NUMBER", self.config.status()["missing_fields"])
        self.assertFalse(replace(trial, account_mode="typo").status()["configured"])

    def test_trial_rejects_general_calls_and_changed_recipient_before_dispatch(self):
        self.service.config = replace(self.config, account_mode="trial", trial_registered_number=DEST)
        with self.assertRaises(voice.VoiceSecurityError):
            self.start(destination=DEST)
        for number in ("+82212345678", DEST + "," + DEST, "+12025550101"):
            with self.subTest(number=number), self.assertRaises(voice.VoiceError):
                self.service.start("owner-job", number, operator_id="operator:1", request_id="owner-req",
                                   contact_authorized=True, explicit_request=True, calendar_test_from="2026-01-01")
        with self.service._db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM vonage_calls").fetchone()[0], 0)
        self.assertEqual(self.requests, [])

    def test_trial_owner_uses_only_documented_caller_and_separate_calendar_approval(self):
        self.service.config = replace(self.config, account_mode="trial", trial_registered_number=DEST)
        receipt = self.start_calendar_fixture(injected=True)
        self.assertEqual(self.start_calendar_fixture(injected=True)["call_id"], receipt["call_id"])
        payload = json.loads(self.requests[0].data)
        self.assertEqual(payload["from"], {"type": "phone", "number": "123456789"})
        self.assertEqual(payload["to"], [{"type": "phone", "number": DEST[1:]}])
        self.assertNotIn("random_from_number", payload)
        review = self.calendar_review()
        reprompt = self.callback("input", self.input_query(review), text="네")
        self.assertIsNone(self.service.result("owner-job"))
        self.callback("input", self.input_query(reprompt), text="일정 등록을 승인합니다")
        self.assertEqual(self.service.result("owner-job")["call_id"], receipt["call_id"])
        with self.assertRaises(voice.VoiceSecurityError):
            self.service.verify_result(receipt["call_id"], "owner-job")
        self.assertEqual(len(self.requests), 1)

    def test_invalid_or_disallowed_destination_rejected_before_http(self):
        for number in ("01012345678", "+820212345678", "+821012345678,+82212345678", "+12025550101", "sip:a@example.com"):
            with self.subTest(number=number), self.assertRaises(voice.VoiceError):
                self.start(destination=number)
        self.assertEqual(self.requests, [])

    def test_ncco_has_korean_ai_speech_and_no_recording_or_calendar_actions(self):
        self.start()
        request = self.requests[0]
        payload = json.loads(request.data)
        self.assertEqual(request.full_url, "https://api.nexmo.com/v1/calls/")
        self.assertEqual(payload["length_timer"], 180)
        self.assertEqual(payload["machine_detection"], "hangup")
        self.assertIn("인공지능", payload["ncco"][0]["text"])
        self.assertEqual(payload["ncco"][0]["language"], "ko-KR")
        self.assertFalse(payload["ncco"][0]["premium"])
        self.assertEqual(payload["ncco"][1]["speech"]["language"], "ko-KR")
        self.assertFalse(payload["ncco"][1]["speech"]["saveAudio"])
        self.assertNotIn("record", [action["action"] for action in payload["ncco"]])

    def test_outbound_authentication_is_valid_short_lived_rs256(self):
        token = voice.application_jwt(self.config, int(self.now))
        header, payload, signature = token.split(".")
        decoded = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        self.assertEqual(decoded["application_id"], APP)
        self.assertEqual(decoded["exp"] - decoded["iat"], 300)
        self.key.public_key().verify(base64.urlsafe_b64decode(signature + "=" * (-len(signature) % 4)),
                                     (header + "." + payload).encode(), padding.PKCS1v15(), hashes.SHA256())

    def test_task_request_and_parallel_click_idempotency(self):
        with ThreadPoolExecutor(max_workers=8) as pool:
            receipts = list(pool.map(lambda _: self.start(), range(12)))
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(sum(not x["reused"] for x in receipts), 1)
        self.assertTrue(self.start(request="new-request-key")["reused"])
        with self.assertRaises(voice.VoiceSecurityError):
            self.start(destination="+82212345678")
        with self.assertRaises(voice.VoiceSecurityError):
            self.start(task="other-task")

    def test_uncertain_network_post_is_never_retried(self):
        def uncertain(request):
            self.requests.append(request)
            raise TimeoutError(SECRET + DEST)
        self.service.transport = uncertain
        with self.assertRaises(voice.VoiceError) as raised:
            self.start()
        self.assertNotIn(SECRET, str(raised.exception))
        self.assertNotIn(DEST, str(raised.exception))
        receipt = self.start()
        self.assertEqual(receipt["status"], "uncertain")
        self.assertEqual(len(self.requests), 1)

    def test_hourly_rate_and_active_call_limits(self):
        self.service.config = replace(self.config, max_calls_per_hour=1)
        self.start()
        self.callback("event", self.event_query(), status="completed")
        with self.assertRaises(voice.VoiceSecurityError):
            self.start("job:2", "+82212345678", "req:2")
        self.assertEqual(len(self.requests), 1)

    def test_signed_callbacks_reject_tampering_algorithm_account_and_age(self):
        self.start()
        raw = json.dumps({"uuid": self.call_ids[-1], "to": DEST[1:]}).encode()
        query = self.input_query()
        for claims in ({"iss": "other"}, {"api_key": "other"}, {"application_id": str(uuid.uuid4())},
                       {"iat": int(self.now) - 301}, {"iat": int(self.now) + 301}, {"payload_hash": "0" * 64}):
            with self.subTest(claims=claims), self.assertRaises(voice.VoiceSecurityError):
                self.service.webhook("input", raw, self.token(raw, claims=claims), query)
        with self.assertRaises(voice.VoiceSecurityError):
            self.service.webhook("input", raw + b" ", self.token(raw), query)
        with self.assertRaises(voice.VoiceSecurityError):
            self.service.webhook("input", raw, self.token(raw, algorithm="none"), query)
        with self.assertRaises(voice.VoiceSecurityError):
            self.service.webhook("input", raw, "", query)

    def test_wrong_task_leg_destination_and_reused_jti_rejected(self):
        self.start()
        query = self.input_query()
        with self.assertRaises(voice.VoiceSecurityError):
            self.callback("input", query, text="date", call_id=str(uuid.uuid4()))
        with self.assertRaises(voice.VoiceSecurityError):
            self.callback("input", query, text="date", destination="+82212345678")
        raw = json.dumps({"uuid": self.call_ids[-1], "to": DEST[1:], "speech": {"results": []}}).encode()
        authorization = self.token(raw, jti="replayed-unique-token-id")
        first = self.service.webhook("input", raw, authorization, query)
        self.assertEqual(first, self.service.webhook("input", raw, authorization, query))
        with self.assertRaises(voice.VoiceSecurityError):
            self.service.webhook("input", raw, authorization, {**query, "turn": "1"})

    def test_korean_confirmation_persists_proof_but_test_transport_cannot_approve_live(self):
        self.start()
        result = self.confirm()
        self.assertEqual(result["status"], "awaiting_operator_approval")
        self.assertEqual(result["proposed_at"], self.when.isoformat())
        self.assertTrue(result["proof"]["signature_verified"])
        self.assertEqual(len(result["proof"]["body_sha256"]), 64)
        self.assertFalse(result["proof"]["live_dispatch"])
        with self.assertRaises(voice.VoiceSecurityError):
            self.service.verify_result(result["call_id"], "job:1")
        restarted = voice.VonageVoice(self.config, self.path / "calls.sqlite3", self.parser, transport=self.transport, clock=lambda: self.now)
        self.assertEqual(restarted.result("job:1"), result)

    def test_live_verifier_contract_and_local_result_tamper_detection(self):
        # The default HTTP boundary is mocked, not called. No real provider claim.
        with patch.object(voice, "_http", side_effect=self.transport):
            self.service = voice.VonageVoice(self.config, self.path / "live-fixture.sqlite3", self.parser, clock=lambda: self.now)
            self.start()
        result = self.confirm()
        proof = self.service.verify_result(result["call_id"], "job:1")
        self.assertEqual(proof, result["proof"])
        self.assertEqual(proof["proof_sha256"], result["proof"]["proof_sha256"])
        self.assertEqual(proof["provider"], "vonage")
        self.assertTrue(proof["business_call"])
        self.assertEqual(proof["confirmed_text"], result["confirmed_text"])
        with self.service._db() as db:
            db.execute("UPDATE vonage_calls SET proposal=?", ((self.when + timedelta(days=1)).isoformat(),))
        with self.assertRaises(voice.VoiceSecurityError):
            self.service.verify_result(result["call_id"], "job:1")

    def test_low_confidence_alternatives_and_negative_confirmation_do_not_finalize(self):
        self.start()
        query = self.input_query()
        reprompt = self.callback("input", query, text="잘 안 들리는 날짜", confidence=0.4)
        self.assertEqual(self.parses, [])
        candidate = self.callback("input", self.input_query(reprompt), text="일정 후보")
        denied = self.callback("input", self.input_query(candidate), text="아니요")
        self.assertEqual(len(denied), 2)
        self.assertIsNone(self.service.result("job:1"))
        cancelled = self.callback("input", self.input_query(denied), text="통화 종료")
        self.assertEqual(len(cancelled), 1)
        self.assertEqual(self.service.recent("operator:1")[0]["stage"], "declined")

    def test_information_answers_and_recent_are_operator_scoped_and_masked(self):
        self.assertEqual(self.service.recent("operator:1"), [])
        self.service.dialogue_info = lambda task, text: "변경 수수료는 15만 원입니다." if "수수료" in text else None
        self.start()
        answer = self.callback("input", self.input_query(), text="수수료가 얼마인가요")
        self.assertIn("15만 원", answer[0]["text"])
        self.assertEqual(self.parses, [])
        records = self.service.recent("operator:1")
        self.assertEqual(records[0]["destination_masked"], "***5678")
        self.assertNotIn(DEST, json.dumps(records))
        self.assertEqual(self.service.recent("other-operator"), [])
        with self.assertRaises(voice.VoiceSecurityError):
            self.service.recent("")

    def test_status_completion_never_creates_schedule_or_stores_credentials(self):
        self.start()
        self.callback("event", self.event_query(), status="completed")
        self.callback("event", self.event_query(), status="ringing")
        self.assertIsNone(self.service.result("job:1"))
        records = self.service.recent("operator:1")
        self.assertEqual(records[0]["provider_status"], "completed")
        with self.service._db() as db:
            dump = "\n".join(db.iterdump())
        self.assertNotIn(SECRET, dump)
        self.assertNotIn("PRIVATE KEY", dump)
        self.assertEqual(len(self.requests), 1)


if __name__ == "__main__":
    unittest.main()
