"""LiveCase + GoogleIO contract integration against a fake REST transport only.

No OAuth files, external network, real email or real calendar is used. The word
live in the application class names describes the integration path under test,
not a claim of verification against a Google account.
"""
import base64
import copy
import datetime as dt
import hashlib
import sys
import tempfile
import unittest
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine import Engine
from google_io import CALENDAR, DRIVE, GoogleConfig, GoogleIO, GoogleIOError, HTTPResponse, UncertainDelivery
from live_flow import LiveCase, KST
from test_google_io import MailHTTP, response


class WorkspaceHTTP(MailHTTP):
    def __init__(self, baseline):
        super().__init__()
        def event(event_id, start, description):
            return {"id": event_id, "etag": '"' + event_id + '-v1"', "summary": "루멘 미니 " + description,
                    "description": description, "start": {"dateTime": start.isoformat(), "timeZone": "Asia/Seoul"},
                    "end": {"dateTime": (start + dt.timedelta(hours=1)).isoformat(), "timeZone": "Asia/Seoul"},
                    "attendees": [{"email": "vendor@example.test"}]}
        self.events = {"release1": event("release1", baseline, "출시"),
                       "sales1": event("sales1", baseline - dt.timedelta(days=3), "시제품 사용 영업 시연"),
                       "shoot1": event("shoot1", baseline + dt.timedelta(days=1), "최종 양산품 촬영")}
        self.patch_calls = []
        self.calendar_gets = []
        self.lose_patch_response = False
        self.change_release_after_patch = False
        self.document = "루멘 미니 AX-PO-1128 발주서\n영업 시연은 시제품 사용, 촬영은 최종 양산품 사용. 일정 변경 수수료 120,000원."

    def request(self, method, url, *, headers, body=None):
        if url.startswith(CALENDAR):
            event_id = urllib.parse.urlsplit(url).path.rsplit("/", 1)[1]
            if method == "GET":
                self.calendar_gets.append(event_id)
                return response(copy.deepcopy(self.events[event_id]))
            if method == "PATCH":
                import json
                patch = json.loads(body)
                self.patch_calls.append({"id": event_id, "headers": dict(headers), "body": patch})
                if headers.get("If-Match") != self.events[event_id]["etag"]:
                    return response({}, 412)
                self.events[event_id].update(copy.deepcopy(patch))
                self.events[event_id]["etag"] = '"shoot-v2"'
                if self.change_release_after_patch:
                    current = dt.datetime.fromisoformat(self.events["release1"]["start"]["dateTime"])
                    self.delay_release(current + dt.timedelta(days=1))
                if self.lose_patch_response:
                    self.lose_patch_response = False
                    raise TimeoutError("Lost mock PATCH response")
                return response(copy.deepcopy(self.events[event_id]))
            raise AssertionError("Unexpected calendar operation")
        if url.startswith(DRIVE):
            encoded = self.document.encode()
            if urllib.parse.parse_qs(urllib.parse.urlsplit(url).query).get("alt") == ["media"]:
                return HTTPResponse(200, encoded)
            return response({"id": "order1", "name": "AX-PO-1128.txt", "mimeType": "text/plain",
                "size": str(len(encoded)), "sha256Checksum": hashlib.sha256(encoded).hexdigest(),
                "capabilities": {"canDownload": True}})
        return super().request(method, url, headers=headers, body=body)

    def delay_release(self, when):
        self.events["release1"]["start"]["dateTime"] = when.isoformat()
        self.events["release1"]["end"]["dateTime"] = (when + dt.timedelta(hours=1)).isoformat()
        self.events["release1"]["etag"] = '"release-v' + when.date().isoformat() + '"'

    def reply(self, text, when, *, message_id="vendorreply1"):
        self.messages[message_id] = {"id": message_id, "threadId": "testthread1",
            "internalDate": str(int(when.timestamp() * 1000)),
            "payload": {"mimeType": "text/plain", "headers": [
                {"name": "From", "value": "vendor@example.test"},
                {"name": "To", "value": "account@example.test"},
                {"name": "Subject", "value": "Re: [AX-PO-1128] 촬영 일정 문의"},
                {"name": "Message-ID", "value": "<" + message_id + "@example.test>"}],
                "body": {"data": base64.urlsafe_b64encode(text.encode()).decode()}}}


class LiveFlowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.baseline = (dt.datetime.now(KST) + dt.timedelta(days=30)).replace(hour=10, minute=0, second=0, microsecond=0)
        self.delayed = self.baseline + dt.timedelta(days=7)
        self.http = WorkspaceHTTP(self.baseline)
        self.google = GoogleIO(GoogleConfig(workspace_root=self.root, calendar_id="isolated-test-calendar",
            test_email="vendor@example.test", account_email="account@example.test", drive_file_ids=("order1",),
            journal_file=self.root / "mail.sqlite3"), http=self.http)
        self.engine = Engine(self.root / "parse.sqlite3")
        self.case = LiveCase(str(self.root / "case.sqlite3"), self.google, self.engine.parse,
            {"release": "release1", "sales": "sales1", "shoot": "shoot1", "file": "order1", "order": "AX-PO-1128", "product": "루멘 미니"})

    def affected(self):
        self.assertEqual(self.case.observe()["phase"], "watching")
        self.http.delay_release(self.delayed)
        return self.case.observe()

    def contacted(self):
        result = self.affected()
        self.assertEqual(result["phase"], "affected")
        return self.case.inquiry()

    def pending(self, days=3, hour=14):
        self.contacted()
        proposed = (self.delayed + dt.timedelta(days=days)).replace(hour=hour)
        self.http.reply(proposed.strftime("%Y-%m-%d") + f" 오후 {hour-12}시 가능합니다", self.delayed)
        return self.case.read_reply()

    def test_observe_and_proposal_do_not_mutate_calendar_before_approval(self):
        original = copy.deepcopy(self.http.events)
        pending = self.pending()
        self.assertEqual(pending["phase"], "pending")
        self.assertEqual(pending["cost"], 120000)
        self.assertEqual(self.http.events["shoot1"], original["shoot1"])
        self.assertEqual(self.http.events["sales1"], original["sales1"])
        self.assertEqual(self.http.patch_calls, [])
        self.assertEqual(len(self.http.sent), 1)  # inquiry only, fake transport
        self.assertEqual(self.google.status()["mode"], "mock")
        self.assertFalse(self.google.status()["live_verified"])

    def test_approval_rereads_same_id_and_preserves_sales_and_mail_thread(self):
        pending = self.pending()
        sales = copy.deepcopy(self.http.events["sales1"])
        approved = self.case.decide("approve", pending["review"])
        self.assertEqual(approved["phase"], "approved")
        self.assertEqual(approved["verified_event"], "shoot1")
        self.assertEqual(len(self.http.patch_calls), 1)
        self.assertEqual(self.http.patch_calls[0]["headers"]["If-Match"], pending["etag"])
        self.assertEqual(self.http.events["shoot1"]["start"]["dateTime"], pending["proposed_at"])
        self.assertEqual(self.http.events["sales1"], sales)
        self.assertEqual(len(self.http.sent), 2)
        self.assertEqual(self.http.sent[1]["request"]["threadId"], approved["thread_id"])
        self.assertEqual(self.http.sent[0]["parsed"]["Subject"], self.http.sent[1]["parsed"]["Subject"])
        self.assertEqual(self.case.decide("approve", pending["review"])["phase"], "approved")
        self.assertEqual(len(self.http.patch_calls), 1)
        self.assertEqual(len(self.http.sent), 2)

    def test_rejection_and_replayed_approval_never_patch_or_send_confirmation(self):
        pending = self.pending()
        original = copy.deepcopy(self.http.events)
        self.assertEqual(self.case.decide("reject", pending["review"])["phase"], "rejected")
        self.assertEqual(self.case.decide("approve", pending["review"])["phase"], "rejected")
        self.assertEqual(self.http.events, original)
        self.assertEqual(self.http.patch_calls, [])
        self.assertEqual(len(self.http.sent), 1)

    def test_two_alternative_dates_request_one_clarification_then_use_new_reply(self):
        self.contacted()
        first = self.delayed + dt.timedelta(days=2)
        second = self.delayed + dt.timedelta(days=3)
        text = first.strftime("%Y-%m-%d") + " 오전 10시 또는 " + second.strftime("%Y-%m-%d") + " 오후 2시 가능합니다"
        self.http.reply(text, self.delayed)
        clarified = self.case.read_reply()
        self.assertEqual(clarified["phase"], "clarify")
        self.assertEqual(len(self.http.sent), 2)
        self.case.read_reply()
        self.assertEqual(len(self.http.sent), 2)
        self.assertEqual(self.http.sent[1]["request"]["threadId"], clarified["thread_id"])
        self.assertEqual(self.http.sent[1]["parsed"]["In-Reply-To"], "<vendorreply1@example.test>")
        self.assertEqual(self.http.patch_calls, [])
        self.http.reply(second.strftime("%Y-%m-%d") + " 오후 2시로 확정 가능합니다", self.delayed + dt.timedelta(hours=1), message_id="vendorreply2")
        proposed = self.case.read_reply()
        self.assertEqual(proposed["phase"], "pending")
        self.assertEqual(proposed["proposed_at"], second.replace(hour=14).isoformat())
        self.case.decide("approve", proposed["review"])
        self.assertEqual(len(self.http.patch_calls), 1)
        self.assertEqual(len(self.http.sent), 3)

    def test_relative_reply_date_is_based_on_received_message_not_machine_day(self):
        self.contacted()
        received = self.delayed + dt.timedelta(days=2)
        self.http.reply("내일 오후 2시 가능합니다", received)
        proposed = self.case.read_reply()
        self.assertEqual(proposed["proposed_at"], (received + dt.timedelta(days=1)).replace(hour=14).isoformat())
        self.assertEqual(self.http.patch_calls, [])

    def test_new_reply_invalidates_old_approval_review(self):
        pending = self.pending()
        newer = self.delayed + dt.timedelta(days=4)
        self.http.reply(newer.strftime("%Y-%m-%d") + " 오후 3시 가능합니다", self.delayed + dt.timedelta(hours=1), message_id="vendorreply2")
        current = self.case.read_reply()
        self.assertNotEqual(current["review"], pending["review"])
        with self.assertRaises(ValueError):
            self.case.decide("approve", pending["review"])
        self.assertEqual(self.http.patch_calls, [])

    def test_lost_patch_response_reconciles_without_second_patch(self):
        pending = self.pending()
        self.http.lose_patch_response = True
        with self.assertRaises(GoogleIOError):
            self.case.decide("approve", pending["review"])
        self.assertEqual(self.case.status()["phase"], "applying")
        self.assertEqual(len(self.http.patch_calls), 1)
        self.assertEqual(len(self.http.sent), 1)
        approved = self.case.decide("approve", pending["review"])
        self.assertEqual(approved["phase"], "approved")
        self.assertEqual(len(self.http.patch_calls), 1)
        self.assertEqual(len(self.http.sent), 2)

    def test_lost_confirmation_response_does_not_repeat_patch_or_mail(self):
        pending = self.pending()
        self.http.lose_next_send_response = True
        with self.assertRaises(UncertainDelivery):
            self.case.decide("approve", pending["review"])
        self.assertEqual(self.case.status()["phase"], "applying")
        self.assertEqual(len(self.http.patch_calls), 1)
        self.assertEqual(len(self.http.sent), 2)
        self.http.search_visible = False
        with self.assertRaises(UncertainDelivery):
            self.case.decide("approve", pending["review"])
        self.assertEqual(len(self.http.sent), 2)
        self.http.search_visible = True
        self.assertEqual(self.case.decide("approve", pending["review"])["phase"], "approved")
        self.assertEqual(len(self.http.patch_calls), 1)
        self.assertEqual(len(self.http.sent), 2)

    def test_release_changes_during_patch_prevent_confirmation_even_on_retry(self):
        pending = self.pending()
        self.http.change_release_after_patch = True
        with self.assertRaises(ValueError):
            self.case.decide("approve", pending["review"])
        self.assertEqual(self.case.status()["phase"], "applying")
        self.assertEqual(len(self.http.patch_calls), 1)
        self.assertEqual(len(self.http.sent), 1)
        with self.assertRaises(ValueError):
            self.case.decide("approve", pending["review"])
        self.assertEqual(len(self.http.sent), 1)

    def test_original_shoot_event_etag_change_blocks_approval(self):
        pending = self.pending()
        self.http.events["shoot1"]["etag"] = '"changed-elsewhere"'
        with self.assertRaises(ValueError):
            self.case.decide("approve", pending["review"])
        self.assertEqual(self.http.patch_calls, [])
        self.assertEqual(len(self.http.sent), 1)


if __name__ == "__main__":
    unittest.main()
