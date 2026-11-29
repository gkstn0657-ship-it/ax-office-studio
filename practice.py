"""Browser voice rehearsal using the actual phone dialogue, without Twilio I/O.

The browser supplies speech-to-text and plays returned ``speech`` using TTS.
Every session is independent, persisted, and tied to its original agenda ID.
There is no destination-number input, environment credential access, approval,
calendar write or network transport in this module.
"""
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import secrets
import sqlite3
import time
from urllib.parse import parse_qs, urlsplit
from xml.etree import ElementTree as ET

from phone import (PhoneConfig, PhoneError, PhoneSecurityError, PhoneService,
                   compute_twilio_signature)

_ACCOUNT = "AC" + "0" * 32
# NANP 555-0100..0199 are fictional-use numbers, never sent over a network.
_FROM = "+12025550101"
_TO = "+12025550102"
_BASE = "https://practice.example.com"


class Practice:
    def __init__(self, db_path, parser, dialogue_info=None):
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.dialogue_info = dialogue_info
        with self._db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS practice_meta (
                    name TEXT PRIMARY KEY, value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS practice_sessions (
                    session TEXT PRIMARY KEY, context_id TEXT NOT NULL,
                    phone_context TEXT UNIQUE NOT NULL,
                    next_path TEXT NOT NULL DEFAULT '',
                    done INTEGER NOT NULL DEFAULT 0,
                    response TEXT NOT NULL DEFAULT '{}', created_at REAL NOT NULL
                );
            """)
            db.execute("INSERT OR IGNORE INTO practice_meta(name,value) VALUES('signing_key',?)",
                       (secrets.token_hex(32),))
            signing_key = db.execute("SELECT value FROM practice_meta WHERE name='signing_key'").fetchone()[0]
        self.config = PhoneConfig(_ACCOUNT, signing_key, _FROM, _TO, _BASE, True)
        self.phone = PhoneService(self.config, self.path, parser=parser,
                                  transport=self._offline_transport,
                                  dialogue_info=self._agenda_info)

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=20)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def _offline_transport(request):
        """Return a synthetic call resource. This function cannot perform I/O."""
        form = parse_qs(request.data.decode("ascii"), strict_parsing=True)
        if (form.get("To") != [_TO] or form.get("From") != [_FROM]
                or urlsplit(request.full_url).hostname != "api.twilio.com"
                or urlsplit(form.get("Url", [""])[0]).hostname != "practice.example.com"):
            raise PhoneSecurityError("브라우저 연습 전용 요청이 아닙니다.")
        # Stable synthetic SID permits restart and does not contact a provider.
        sid = hashlib.sha256(form["Url"][0].encode()).hexdigest()[:32]
        return {"sid": "CA" + sid, "status": "queued", "practice": True}

    @staticmethod
    def _context(context_id):
        if (not isinstance(context_id, str) or not context_id.strip()
                or len(context_id) > 240 or any(ord(c) < 32 for c in context_id)
                or context_id.startswith("+")):
            raise PhoneError("연습할 업무 식별자가 올바르지 않습니다.")

    def _agenda_info(self, phone_context, text):
        if self.dialogue_info is None:
            return None
        with self._db() as db:
            row = db.execute("SELECT context_id FROM practice_sessions WHERE phone_context=?",
                             (phone_context,)).fetchone()
        if not row:
            raise PhoneSecurityError("등록되지 않은 연습 업무입니다.")
        return self.dialogue_info(row["context_id"], text)

    def _internal_post(self, row, path, text=None):
        with self.phone._db() as db:
            call = db.execute("SELECT * FROM phone_calls WHERE context_id=?",
                              (row["phone_context"],)).fetchone()
        if not call:
            raise PhoneError("연습 통화를 준비하지 못했습니다.")
        form = {"AccountSid": _ACCOUNT, "CallSid": call["call_sid"], "From": _FROM, "To": _TO}
        if text is not None:
            form["SpeechResult"] = text
        signature = compute_twilio_signature(self.config.auth_token, _BASE + path, form)
        return self.phone.handle_voice(form, signature, path)

    def _save_response(self, row, xml, *, introduction=False):
        response = ET.fromstring(xml)
        speech = " ".join(element.text or "" for element in response.iter("Say"))
        if introduction:
            speech = "브라우저 통화 연습입니다. 실제 전화는 걸지 않습니다. " + speech
        gather = response.find("Gather")
        done = gather is None
        next_path = ""
        if gather is not None:
            action = urlsplit(gather.attrib["action"])
            if action.scheme != "https" or action.netloc != "practice.example.com" or action.path != "/phone/gather":
                raise PhoneSecurityError("연습 대화의 콜백 주소가 올바르지 않습니다.")
            next_path = action.path + "?" + action.query
        payload = {"session": row["session"], "speech": speech, "done": done,
                   "mode": "browser-practice"}
        confirmed = self.phone.result(row["phone_context"])
        if confirmed:
            payload.update({key: confirmed[key] for key in ("confirmed_text", "transcript", "proposed_at")})
        elif done:
            with self.phone._db() as db:
                call = db.execute("SELECT transcript FROM phone_calls WHERE context_id=?",
                                  (row["phone_context"],)).fetchone()
            if call:
                transcript = json.loads(call["transcript"])
                payload["transcript"] = "\n".join(("상대: " if x["role"] == "user" else "AI: ") + x["text"] for x in transcript)
        with self._db() as db:
            db.execute("UPDATE practice_sessions SET next_path=?,done=?,response=? WHERE session=?",
                       (next_path, int(done), json.dumps(payload, ensure_ascii=False), row["session"]))
        return payload

    def start(self, context_id):
        self._context(context_id)
        session = secrets.token_urlsafe(24)
        phone_context = "practice:" + session
        with self._db() as db:
            db.execute("INSERT INTO practice_sessions(session,context_id,phone_context,created_at) VALUES(?,?,?,?)",
                       (session, context_id, phone_context, time.time()))
            row = db.execute("SELECT * FROM practice_sessions WHERE session=?", (session,)).fetchone()
        # This is the real phone state machine with a mandatory offline-only transport.
        self.phone.start_test_call(phone_context, "practice:" + session, explicit_request=True)
        with self.phone._db() as db:
            call = db.execute("SELECT * FROM phone_calls WHERE context_id=?", (phone_context,)).fetchone()
        path = self.phone._callback_path("/phone/voice", call)
        return self._save_response(row, self._internal_post(row, path), introduction=True)

    def turn(self, session, text, context_id):
        self._context(context_id)
        if not isinstance(session, str) or not isinstance(text, str) or len(text) > 1200:
            raise PhoneError("연습 발화 형식이 올바르지 않습니다.")
        with self._db() as db:
            row = db.execute("SELECT * FROM practice_sessions WHERE session=?", (session,)).fetchone()
        if not row or row["context_id"] != context_id:
            raise PhoneSecurityError("해당 업무의 연습 세션이 아닙니다.")
        if row["done"]:
            return json.loads(row["response"])
        if not row["next_path"]:
            raise PhoneError("연습 세션이 아직 준비되지 않았습니다.")
        return self._save_response(row, self._internal_post(row, row["next_path"], text))
