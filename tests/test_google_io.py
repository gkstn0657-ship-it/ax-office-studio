"""Contract tests using in-memory HTTP fakes. No Google account is accessed."""
import base64
import hashlib
import json
import sqlite3
import sys
import tempfile
import unittest
import urllib.parse
from email import policy
from email.parser import BytesParser
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from google_io import (CALENDAR, DRIVE, GMAIL, GoogleConfig, GoogleIO,
                       GoogleIOError, HTTPFailure, HTTPResponse, IdempotencyConflict,
                       LiveDisabled, ScopeViolation, UncertainDelivery,
                       VerificationError, authorize_desktop)


def response(value, status=200):
    return HTTPResponse(status, json.dumps(value, ensure_ascii=False).encode())


class QueueHTTP:
    def __init__(self, values):
        self.values = list(values)
        self.calls = []

    def request(self, method, url, *, headers, body=None):
        self.calls.append((method, url, headers, json.loads(body) if body else None))
        if not self.values:
            raise AssertionError("Unexpected HTTP request")
        result = self.values.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


class MailHTTP:
    """Tiny fake official REST API; records sends but sends no real mail."""
    def __init__(self):
        self.sent = []
        self.messages = {}
        self.calls = []
        self.lose_next_send_response = False
        self.search_visible = True
        self.profile_email = "account@example.test"
        self.extra_reply = None

    def request(self, method, url, *, headers, body=None):
        self.calls.append((method, url))
        if url == GMAIL + "profile":
            return response({"emailAddress": self.profile_email})
        if method == "POST" and url == GMAIL + "messages/send":
            data = json.loads(body)
            parsed = BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(data["raw"]))
            message_id = "message" + str(len(self.sent) + 1)
            thread_id = data.get("threadId", "testthread1")
            message = {"id": message_id, "threadId": thread_id, "payload": {"mimeType": "text/plain", "headers": [{"name": k, "value": str(v)} for k, v in parsed.items()], "body": {"data": base64.urlsafe_b64encode(parsed.get_content().encode()).decode()}}}
            self.sent.append({"request": data, "parsed": parsed})
            self.messages[message_id] = message
            if self.lose_next_send_response:
                self.lose_next_send_response = False
                raise TimeoutError("Test failure deliberately contains mock secret")
            return response({"id": message_id, "threadId": thread_id})
        if method == "GET" and url.startswith(GMAIL + "messages?"):
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["q"][0]
            rfc = query.split("rfc822msgid:", 1)[1]
            matches = [{"id": m["id"], "threadId": m["threadId"]} for m in self.messages.values() if any(h["name"].lower() == "message-id" and h["value"] == rfc for h in m["payload"]["headers"])]
            return response({"messages": matches if self.search_visible else []})
        if method == "GET" and url.startswith(GMAIL + "messages/"):
            message_id = url.split("messages/", 1)[1].split("?", 1)[0]
            return response(self.messages[message_id])
        if method == "GET" and url.startswith(GMAIL + "threads/"):
            messages = list(self.messages.values())
            if self.extra_reply:
                messages.append(self.extra_reply)
            return response({"id": "testthread1", "messages": messages})
        raise AssertionError("Unexpected mock route")


class GoogleIOTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        self.config = GoogleConfig(workspace_root=self.workspace,
            calendar_id="test-calendar@group.calendar.google.com",
            test_email="vendor@example.test", account_email="account@example.test",
            drive_file_ids=("evidence1",), journal_file=self.workspace / "mail.sqlite3")

    def test_default_is_disabled_and_import_constructor_do_not_read_tokens(self):
        with patch("google_io._read_secret", side_effect=AssertionError("secret read")), patch("google_io.UrllibHTTP.request", side_effect=AssertionError("network")):
            io = GoogleIO(self.config)
            self.assertEqual(io.status()["mode"], "disabled")
            with self.assertRaises(LiveDisabled):
                io.get_event("event1")
            with self.assertRaises(LiveDisabled):
                io.send_mail("op1", "inquiry", "Test", "body")
            with self.assertRaises(LiveDisabled):
                authorize_desktop(self.config)
        self.assertFalse(self.config.journal_file.exists())

    def test_configuration_rejects_workspace_secrets_and_primary_calendar(self):
        with self.assertRaises(ScopeViolation):
            GoogleConfig.from_env(self.workspace, {"AX_GOOGLE_TOKEN_FILE": str(self.workspace / "token.json")})
        with self.assertRaises(ScopeViolation):
            GoogleConfig.from_env(self.workspace, {"AX_GOOGLE_TEST_CALENDAR_ID": "primary"})
        with self.assertRaises(ScopeViolation):
            GoogleConfig.from_env(self.workspace, {"AX_GOOGLE_TEST_EMAIL": "a@example.test,b@example.test"})
        cfg = GoogleConfig.from_env(self.workspace, {"AX_GOOGLE_TOKEN_FILE": str(self.root / "private" / "token.json")})
        self.assertFalse(cfg.live)
        self.assertNotIn("token.json", repr(cfg))

    def test_resource_allowlists_reject_before_http(self):
        http = QueueHTTP([])
        io = GoogleIO(self.config, http)
        with self.assertRaises(ScopeViolation):
            io.read_evidence("not-allowed")
        with self.assertRaises(ScopeViolation):
            io.get_event("../other")
        with self.assertRaises(ScopeViolation):
            io.read_replies("unrecordedthread")
        self.assertEqual(http.calls, [])

    def event(self, etag='"before"', start="2026-11-28T10:00:00+09:00", end="2026-11-28T11:00:00+09:00"):
        return {"id": "event1", "etag": etag, "start": {"dateTime": start, "timeZone": "Asia/Seoul"}, "end": {"dateTime": end, "timeZone": "Asia/Seoul"}, "attendees": [{"email": self.config.test_email}]}

    def test_calendar_patch_uses_etag_and_rereads_same_event_times(self):
        before = self.event()
        after = self.event('"after"', "2026-11-29T10:00:00+09:00", "2026-11-29T11:00:00+09:00")
        http = QueueHTTP([response(before), response(after), response(after)])
        io = GoogleIO(self.config, http)
        result = io.patch_event("event1", etag=before["etag"], start=after["start"], end=after["end"])
        self.assertTrue(result["verified"])
        self.assertEqual(result["mode"], "mock")
        self.assertEqual([c[0] for c in http.calls], ["GET", "PATCH", "GET"])
        self.assertEqual(http.calls[1][2]["If-Match"], before["etag"])
        self.assertEqual(http.calls[1][3], {"start": after["start"], "end": after["end"]})
        self.assertIn("test-calendar%40group.calendar.google.com", http.calls[1][1])
        self.assertTrue(http.calls[1][1].endswith("sendUpdates=none"))

    def test_calendar_conflict_is_not_retried(self):
        before = self.event()
        http = QueueHTTP([response(before), response({}, 412)])
        io = GoogleIO(self.config, http)
        with self.assertRaises(HTTPFailure) as caught:
            io.patch_event("event1", etag=before["etag"], start=before["start"], end=before["end"])
        self.assertEqual(caught.exception.status, 412)
        self.assertEqual(len(http.calls), 2)

    def test_calendar_readback_mismatch_and_other_attendees_are_blocked(self):
        before = self.event()
        after = self.event('"after"', "2026-11-29T10:00:00+09:00", "2026-11-29T11:00:00+09:00")
        http = QueueHTTP([response(before), response(after), response(before)])
        with self.assertRaises(VerificationError):
            GoogleIO(self.config, http).patch_event("event1", etag=before["etag"], start=after["start"], end=after["end"])
        before["attendees"] = [{"email": "real-customer@example.test"}]
        http = QueueHTTP([response(before)])
        with self.assertRaises(ScopeViolation):
            GoogleIO(self.config, http).patch_event("event1", etag=before["etag"], start=after["start"], end=after["end"])
        self.assertEqual(len(http.calls), 1)

    def test_drive_original_text_checksum_and_export_distinction(self):
        data = "루멘 미니 인계 근거".encode()
        metadata = {"id": "evidence1", "name": "handoff.txt", "mimeType": "text/plain", "size": str(len(data)), "sha256Checksum": hashlib.sha256(data).hexdigest(), "capabilities": {"canDownload": True}}
        io = GoogleIO(self.config, QueueHTTP([response(metadata), HTTPResponse(200, data)]))
        result = io.read_evidence("evidence1")
        self.assertTrue(result["provider_checksum_verified"])
        self.assertEqual(result["text"], data.decode())
        self.assertEqual(result["content_kind"], "original-file-bytes")
        metadata["mimeType"] = "application/vnd.google-apps.document"
        metadata["size"] = "10000"
        io = GoogleIO(self.config, QueueHTTP([response(metadata), HTTPResponse(200, data)]))
        result = io.read_evidence("evidence1")
        self.assertFalse(result["provider_checksum_verified"])
        self.assertEqual(result["content_kind"], "google-doc-text-export")

    def test_drive_checksum_failure_is_not_reported_as_verified(self):
        metadata = {"id": "evidence1", "mimeType": "text/plain", "sha256Checksum": "bad", "capabilities": {"canDownload": True}}
        with self.assertRaises(VerificationError):
            GoogleIO(self.config, QueueHTTP([response(metadata), HTTPResponse(200, b"text")])).read_evidence("evidence1")

    def test_inquiry_confirmation_share_thread_rfc_headers_and_idempotency(self):
        http = MailHTTP()
        io = GoogleIO(self.config, http)
        first = io.send_mail("demo1", "inquiry", "루멘 미니 일정 문의", "문의 본문")
        again = io.send_mail("demo1", "inquiry", "루멘 미니 일정 문의", "문의 본문")
        self.assertTrue(again["reused"])
        self.assertEqual(first["message_id"], again["message_id"])
        second = io.send_mail("demo1", "confirmation", "루멘 미니 일정 문의", "확정 본문", thread_id=first["thread_id"])
        self.assertEqual(first["thread_id"], second["thread_id"])
        self.assertEqual(len(http.sent), 2)
        self.assertEqual(http.sent[1]["request"]["threadId"], first["thread_id"])
        self.assertEqual(http.sent[1]["parsed"]["In-Reply-To"], http.sent[0]["parsed"]["Message-ID"])
        self.assertEqual(http.sent[1]["parsed"]["References"], http.sent[0]["parsed"]["Message-ID"])
        with self.assertRaises(IdempotencyConflict):
            io.send_mail("demo1", "inquiry", "루멘 미니 일정 문의", "다른 본문")
        self.assertEqual(len(http.sent), 2)

    def test_ambiguous_send_is_reconciled_without_duplicate(self):
        http = MailHTTP()
        io = GoogleIO(self.config, http)
        http.lose_next_send_response = True
        with self.assertRaises(UncertainDelivery) as caught:
            io.send_mail("demo1", "inquiry", "Test", "body")
        self.assertNotIn("mock secret", str(caught.exception))
        http.search_visible = False
        with self.assertRaises(UncertainDelivery):
            io.send_mail("demo1", "inquiry", "Test", "body")
        self.assertEqual(len(http.sent), 1)
        http.search_visible = True
        recovered = io.send_mail("demo1", "inquiry", "Test", "body")
        self.assertTrue(recovered["reused"])
        self.assertEqual(len(http.sent), 1)

    def test_clarification_is_one_idempotent_followup_in_the_inquiry_thread(self):
        http = MailHTTP()
        io = GoogleIO(self.config, http)
        inquiry = io.send_mail("demo1", "inquiry", "Test", "Which date?")
        clarify = io.send_mail("demo1", "clarification", "Test", "Please confirm the exact date.", thread_id=inquiry["thread_id"], reply_to_message_id=inquiry["message_id"])
        again = io.send_mail("demo1", "clarification", "Test", "Please confirm the exact date.")
        self.assertEqual(clarify["message_id"], again["message_id"])
        self.assertEqual(clarify["thread_id"], inquiry["thread_id"])
        self.assertTrue(again["reused"])
        self.assertEqual(len(http.sent), 2)
        self.assertEqual(http.sent[1]["parsed"]["In-Reply-To"], http.sent[0]["parsed"]["Message-ID"])
        io.send_mail("demo1", "confirmation", "Test", "Date confirmed")
        self.assertEqual(len(http.sent), 3)
        self.assertEqual(http.sent[2]["request"]["threadId"], inquiry["thread_id"])
        with self.assertRaises(IdempotencyConflict):
            io.send_mail("demo1", "clarification", "Test", "A changed clarification")
        self.assertEqual(len(http.sent), 3)

    def test_wrong_account_and_confirmation_without_inquiry_never_send(self):
        http = MailHTTP()
        http.profile_email = "another@example.test"
        with self.assertRaises(ScopeViolation):
            GoogleIO(self.config, http).send_mail("demo1", "inquiry", "Test", "body")
        self.assertFalse(http.sent)
        http.profile_email = self.config.account_email
        with self.assertRaises(ScopeViolation):
            GoogleIO(self.config, http).send_mail("demo1", "confirmation", "Test", "body")
        self.assertFalse(http.sent)

    def test_replies_are_read_only_and_restricted_to_known_test_thread(self):
        http = MailHTTP()
        io = GoogleIO(self.config, http)
        io.send_mail("demo1", "inquiry", "Test", "body")
        http.extra_reply = {"id": "reply1", "threadId": "testthread1", "payload": {"mimeType": "text/plain", "headers": [{"name": "From", "value": self.config.test_email}, {"name": "To", "value": self.config.account_email}, {"name": "Subject", "value": "Re: Test"}], "body": {"data": base64.urlsafe_b64encode("가능합니다".encode()).decode()}}}
        replies = io.read_replies("testthread1")
        self.assertEqual(replies["replies"][0]["text"], "가능합니다")
        self.assertEqual(len(http.sent), 1)
        http.extra_reply["payload"]["headers"][0]["value"] = "unknown@example.test"
        with self.assertRaises(ScopeViolation):
            io.read_replies("testthread1")


if __name__ == "__main__":
    unittest.main()
