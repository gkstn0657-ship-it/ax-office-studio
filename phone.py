"""Optional, single-test-number Twilio voice adapter (Python standard library).

No call is made on import or construction. The server must authenticate the local
user before calling start_test_call(..., explicit_request=True). Public POST
webhooks must retain every form field and the exact request path/query, and return
handle_voice() as application/xml; map PhoneSecurityError to HTTP 403.

Official references checked 2026-11-28:
https://www.twilio.com/docs/usage/security
https://github.com/twilio/twilio-python/blob/main/twilio/request_validator.py
https://www.twilio.com/docs/voice/api/call-resource
https://www.twilio.com/docs/voice/twiml/gather
https://www.twilio.com/docs/voice/twiml/say/text-speech
"""
from __future__ import annotations

import base64
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import time
from typing import Callable, Mapping
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from xml.etree import ElementTree as ET

KST = timezone(timedelta(hours=9))
E164 = re.compile(r"\+[1-9]\d{7,14}\Z")
SID = re.compile(r"CA[0-9a-fA-F]{32}\Z")


class PhoneError(Exception):
    """Safe user-facing exception; never includes provider response bodies."""


class PhoneConfigurationError(PhoneError):
    pass


class PhoneSecurityError(PhoneError):
    pass


@dataclass(frozen=True)
class PhoneConfig:
    account_sid: str = field(default="", repr=False)
    auth_token: str = field(default="", repr=False)
    from_number: str = field(default="", repr=False)
    test_to_number: str = field(default="", repr=False)
    public_base_url: str = ""
    enabled: bool = False

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "PhoneConfig":
        env = os.environ if env is None else env
        return cls(
            account_sid=env.get("TWILIO_ACCOUNT_SID", "").strip(),
            auth_token=env.get("TWILIO_AUTH_TOKEN", "").strip(),
            from_number=env.get("TWILIO_FROM_NUMBER", "").strip(),
            test_to_number=env.get("TWILIO_TEST_TO_NUMBER", "").strip(),
            public_base_url=env.get("PUBLIC_HTTPS_BASE_URL", "").strip().rstrip("/"),
            enabled=env.get("AX_PHONE_ENABLED", "").strip() == "1",
        )

    def validate(self, *, outbound: bool = False) -> None:
        if outbound and not self.enabled:
            raise PhoneConfigurationError("전화 발신은 비활성화 상태입니다.")
        if not re.fullmatch(r"AC[0-9a-fA-F]{32}", self.account_sid):
            raise PhoneConfigurationError("TWILIO_ACCOUNT_SID 설정을 확인하세요.")
        if not self.auth_token:
            raise PhoneConfigurationError("TWILIO_AUTH_TOKEN 설정이 필요합니다.")
        if not E164.fullmatch(self.from_number) or not E164.fullmatch(self.test_to_number):
            raise PhoneConfigurationError("발신번호와 단일 테스트번호를 E.164 형식으로 설정하세요.")
        if self.from_number == self.test_to_number:
            raise PhoneConfigurationError("발신번호와 테스트 수신번호는 달라야 합니다.")
        try:
            uri = urlsplit(self.public_base_url)
            host = uri.hostname or ""
            _ = uri.port
        except ValueError:
            raise PhoneConfigurationError("공개 HTTPS 주소 설정을 확인하세요.") from None
        if (uri.scheme != "https" or not host or uri.username or uri.password
                or uri.path not in ("", "/") or uri.query or uri.fragment):
            raise PhoneConfigurationError("PUBLIC_HTTPS_BASE_URL에 공개 HTTPS origin을 설정하세요.")
        try:
            public = ipaddress.ip_address(host).is_global
        except ValueError:
            public = ("." in host and not host.lower().endswith(
                (".localhost", ".local", ".internal", ".invalid", ".test"))
                and bool(re.fullmatch(r"[A-Za-z0-9.-]+", host)))
        if not public:
            raise PhoneConfigurationError("localhost나 사설 주소는 전화 콜백 주소로 사용할 수 없습니다.")

    def status(self) -> dict:
        try:
            self.validate()
            configured = True
        except PhoneConfigurationError:
            configured = False
        return {"configured": configured, "enabled": self.enabled,
                "test_number_masked": "***" + self.test_to_number[-4:] if self.test_to_number else ""}


def _values(params, key) -> list[str]:
    if hasattr(params, "getall"):
        values = params.getall(key)
    elif hasattr(params, "getlist"):
        values = params.getlist(key)
    else:
        values = params[key]
        if not isinstance(values, (list, tuple)):
            values = [values]
    if not all(isinstance(v, str) for v in values):
        raise PhoneSecurityError("지원하지 않는 콜백 형식입니다.")
    return list(values)


def compute_twilio_signature(auth_token: str, url: str, params: Mapping) -> str:
    """Auth Token HMAC-SHA1 algorithm, including SDK multivalue ordering."""
    pieces = [url]
    for key in sorted(set(params)):
        if not isinstance(key, str):
            raise PhoneSecurityError("지원하지 않는 콜백 형식입니다.")
        for value in sorted(set(_values(params, key))):
            pieces.extend((key, value))
    digest = hmac.new(auth_token.encode(), "".join(pieces).encode("utf-8"), hashlib.sha1).digest()
    return base64.b64encode(digest).decode("ascii")


def validate_twilio_signature(auth_token: str, url: str, params: Mapping, signature: str) -> bool:
    """Form POST only. JSON/bodySHA256 and SharedKey signatures are unsupported.

    Twilio Voice HTTPS may omit the port; its official SDK checks variants with
    and without the port. The server supplies its configured URL, never Host or
    X-Forwarded-Host from an untrusted request.
    """
    if not auth_token or not isinstance(signature, str) or len(signature) > 128:
        return False
    try:
        uri = urlsplit(url)
        hostname = uri.hostname or ""
        host = "[" + hostname + "]" if ":" in hostname else hostname
        variants = {url, urlunsplit(uri._replace(netloc=host)),
                    urlunsplit(uri._replace(netloc=host + ":" + str(uri.port or 443)))}
        valid = False
        for candidate in variants:
            valid = hmac.compare_digest(compute_twilio_signature(auth_token, candidate, params),
                                        signature) or valid
        return valid
    except (TypeError, ValueError, PhoneSecurityError):
        return False


def _one(params, key, default="") -> str:
    if key not in params:
        return default
    values = _values(params, key)
    if len(values) != 1:
        raise PhoneSecurityError("중복된 콜백 필드입니다.")
    return values[0]


def conservative_parse(text: str) -> dict:
    """Fallback: require one explicit year/month/day and unambiguous time.

    Natural-language weekday/relative/negative/multiple-date utterances must be
    clarified, or interpreted by the application's optional parser callback.
    """
    if re.search(r"안\s*돼|안\s*됩|못|어렵|어려|불가|아니|말고|제외|취소|않|또는|혹은|아니면", text):
        return {"status": "clarify", "reason": "가능한 날짜 하나를 연월일과 오전 또는 오후 시각으로 다시 말씀해 주세요."}
    iso = list(re.finditer(r"(?<!\d)(\d{4})-(\d{1,2})-(\d{1,2})[ T]+(\d{1,2}):(\d{2})(?!\d)", text))
    korean = list(re.finditer(r"(\d{4})년\s*(\d{1,2})월\s*(\d{1,2})일\s*(오전|오후)\s*(\d{1,2})시(?:\s*(\d{1,2})분)?", text))
    # Extra date/time alternatives must not be silently discarded.
    date_count = len(re.findall(r"\d{4}-\d{1,2}-\d{1,2}|\d{1,2}월\s*\d{1,2}일", text))
    time_count = len(re.findall(r"\d{1,2}:\d{2}|\d{1,2}시", text))
    if len(iso) + len(korean) != 1 or date_count != 1 or time_count != 1:
        return {"status": "clarify", "reason": "가능한 날짜와 시각 하나를 명확히 말씀해 주세요. 예를 들면 2026년 12월 4일 오전 10시입니다."}
    try:
        if iso:
            year, month, day, hour, minute = map(int, iso[0].groups())
        else:
            year, month, day, period, hour, minute = korean[0].groups()
            year, month, day, hour, minute = int(year), int(month), int(day), int(hour), int(minute or 0)
            if not 1 <= hour <= 12:
                raise ValueError
            hour = hour % 12 + (12 if period == "오후" else 0)
        proposed = datetime(year, month, day, hour, minute, tzinfo=KST)
    except ValueError:
        return {"status": "clarify", "reason": "유효한 날짜와 시각을 다시 말씀해 주세요."}
    return {"status": "ready", "proposed_at": proposed.isoformat(), "reason": "명시한 날짜와 시각"}


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _send_twilio(request: Request) -> dict:
    # A fixed HTTPS endpoint and refused redirects keep Basic credentials local
    # to Twilio. No transport retry: an interrupted POST may have placed a call.
    try:
        with build_opener(_NoRedirect()).open(request, timeout=15) as response:
            body = response.read(65537)
            if len(body) > 65536:
                raise PhoneError("전화 응답 크기가 예상 범위를 벗어났습니다.")
            return json.loads(body.decode("utf-8"))
    except HTTPError as exc:
        raise PhoneError("전화 제공자가 요청을 거절했습니다. HTTP " + str(exc.code)) from None
    except Exception:
        raise PhoneError("전화 요청 결과를 확인하지 못했습니다. 자동으로 다시 발신하지 않습니다.") from None


class PhoneService:
    """Persistent at-most-once dispatch and signed, replay-safe dialogue.

    parser(text) -> {'status': 'ready'|'clarify', 'proposed_at': ISO with +09:00,
                     'reason': human clarification text}
    transport(Request) -> Twilio call-resource dictionary; tests inject a fake.
    dialogue_info(context_id, text) -> read-only spoken information, or None when
    the utterance is a candidate time rather than an information request. It is
    never called during explicit candidate confirmation. It must not mutate a
    calendar, send messages or approve expenses.
    One context can initiate only one call, even if a different key is supplied.
    Network uncertainty requires manual provider review, not another automatic POST.
    """

    def __init__(self, config: PhoneConfig, state_path: str | Path,
                 parser: Callable | None = None, transport: Callable | None = None,
                 *, clock: Callable[[], float] = time.time, max_turns: int = 8,
                 dialogue_info: Callable[[str, str], str | None] | None = None):
        self.config, self.path = config, Path(state_path)
        self.parser, self.transport = parser or conservative_parse, transport or _send_twilio
        self.clock, self.max_turns = clock, max_turns
        self.dialogue_info = dialogue_info
        self.max_total_turns = max(32, max_turns * 4)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS phone_calls (
                    context_id TEXT PRIMARY KEY, idempotency_key TEXT UNIQUE NOT NULL,
                    callback_token TEXT NOT NULL, call_sid TEXT UNIQUE,
                    dispatch_status TEXT NOT NULL, provider_status TEXT NOT NULL DEFAULT '',
                    stage TEXT NOT NULL DEFAULT 'collect', proposal TEXT NOT NULL DEFAULT '',
                    confirmed_text TEXT NOT NULL DEFAULT '', transcript TEXT NOT NULL DEFAULT '[]',
                    turn INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL, updated_at REAL NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0, fragment TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS phone_webhooks (
                    event_key TEXT PRIMARY KEY, context_id TEXT NOT NULL, response TEXT NOT NULL
                );
            """)
            # Preserve calls recorded by earlier versions. Serialize migration
            # with other local constructors; no prior rows are replaced.
            db.execute("BEGIN IMMEDIATE")
            columns = {item[1] for item in db.execute("PRAGMA table_info(phone_calls)")}
            if "attempts" not in columns:
                db.execute("ALTER TABLE phone_calls ADD COLUMN attempts INTEGER NOT NULL DEFAULT 0")
            if "fragment" not in columns:
                db.execute("ALTER TABLE phone_calls ADD COLUMN fragment TEXT NOT NULL DEFAULT ''")
        try:
            self.path.chmod(0o600)
        except OSError:
            pass

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=20)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def _scrub(self, text: str) -> str:
        text = text[:2000]
        for secret in (self.config.auth_token, self.config.account_sid,
                       self.config.from_number, self.config.test_to_number):
            if secret:
                text = text.replace(secret, "[비공개]")
        return re.sub(r"\+\d{8,15}|01[016789][ -]?\d{3,4}[ -]?\d{4}", "[전화번호]", text)

    def _callback_path(self, route: str, row, *, turn: int | None = None) -> str:
        query = {"context_id": row["context_id"], "token": row["callback_token"]}
        if turn is not None:
            query["turn"] = str(turn)
        return route + "?" + urlencode(query)

    def _callback_url(self, path: str) -> str:
        return self.config.public_base_url.rstrip("/") + path

    @staticmethod
    def _receipt(row, reused: bool) -> dict:
        return {"context_id": row["context_id"], "call_sid": row["call_sid"],
                "status": row["dispatch_status"], "reused": reused}

    def start_test_call(self, context_id: str, idempotency_key: str,
                        explicit_request: bool = False) -> dict:
        if explicit_request is not True:
            raise PhoneSecurityError("사용자가 테스트 전화 발신을 명시적으로 요청해야 합니다.")
        self.config.validate(outbound=True)
        for value in (context_id, idempotency_key):
            if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,160}", value):
                raise PhoneError("전화 요청 식별자가 올바르지 않습니다.")
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT * FROM phone_calls WHERE context_id=? OR idempotency_key=?",
                                  (context_id, idempotency_key)).fetchall()
            if existing:
                if any(row["context_id"] != context_id for row in existing):
                    raise PhoneSecurityError("다른 업무에 사용한 발신 키입니다.")
                return self._receipt(existing[0], True)
            now = self.clock()
            db.execute("INSERT INTO phone_calls(context_id,idempotency_key,callback_token,dispatch_status,created_at,updated_at) VALUES(?,?,?,'dispatching',?,?)",
                       (context_id, idempotency_key, secrets.token_urlsafe(32), now, now))
            row = db.execute("SELECT * FROM phone_calls WHERE context_id=?", (context_id,)).fetchone()
        payload = {
            "To": self.config.test_to_number, "From": self.config.from_number,
            "Url": self._callback_url(self._callback_path("/phone/voice", row)), "Method": "POST",
            "StatusCallback": self._callback_url(self._callback_path("/phone/status", row)),
            "StatusCallbackMethod": "POST", "StatusCallbackEvent": ["initiated", "ringing", "answered", "completed"],
            "Timeout": "25", "Record": "false", "TimeLimit": "180",
        }
        authorization = base64.b64encode((self.config.account_sid + ":" + self.config.auth_token).encode()).decode()
        request = Request("https://api.twilio.com/2010-04-01/Accounts/" + self.config.account_sid + "/Calls.json",
                          data=urlencode(payload, doseq=True).encode("ascii"), method="POST",
                          headers={"Authorization": "Basic " + authorization,
                                   "Content-Type": "application/x-www-form-urlencoded"})
        try:
            answer = self.transport(request)
            call_sid = answer.get("sid", "")
            if not isinstance(call_sid, str) or not SID.fullmatch(call_sid):
                raise PhoneError("전화 제공자의 통화 식별자를 확인하지 못했습니다.")
            with self._db() as db:
                db.execute("BEGIN IMMEDIATE")
                current = db.execute("SELECT * FROM phone_calls WHERE context_id=?", (context_id,)).fetchone()
                if current["call_sid"] and current["call_sid"] != call_sid:
                    raise PhoneSecurityError("통화 식별자 확인이 필요합니다.")
                db.execute("UPDATE phone_calls SET call_sid=?,dispatch_status='submitted',updated_at=? WHERE context_id=?",
                           (call_sid, self.clock(), context_id))
                row = db.execute("SELECT * FROM phone_calls WHERE context_id=?", (context_id,)).fetchone()
            return self._receipt(row, False)
        except Exception:
            with self._db() as db:
                db.execute("UPDATE phone_calls SET dispatch_status='uncertain',updated_at=? WHERE context_id=?",
                           (self.clock(), context_id))
            raise PhoneError("발신 결과가 불확실합니다. 제공자 통화 내역을 확인하기 전에는 재발신하지 않습니다.") from None

    def _twiml(self, message: str, row=None, *, turn: int | None = None, hangup=False) -> str:
        root = ET.Element("Response")
        container = root
        if not hangup and row is not None:
            container = ET.SubElement(root, "Gather", {
                "input": "speech dtmf", "language": "ko-KR", "speechModel": "experimental_utterances",
                "speechTimeout": "2", "timeout": "7", "numDigits": "1", "method": "POST",
                "actionOnEmptyResult": "true",
                "action": self._callback_url(self._callback_path("/phone/gather", row, turn=turn)),
            })
        ET.SubElement(container, "Say", {"language": "ko-KR", "voice": "Polly.Seoyeon"}).text = self._scrub(message)
        if hangup:
            ET.SubElement(root, "Hangup")
        return ET.tostring(root, encoding="unicode", xml_declaration=False)

    def _interpret(self, speech: str) -> dict:
        try:
            parsed = self.parser(speech)
            if not isinstance(parsed, dict) or parsed.get("status") != "ready":
                reason = parsed.get("reason", "날짜와 시각을 다시 말씀해 주세요.") if isinstance(parsed, dict) else "날짜와 시각을 다시 말씀해 주세요."
                return {"status": "clarify", "reason": self._scrub(str(reason))[:500]}
            proposed = datetime.fromisoformat(str(parsed.get("proposed_at", "")).replace("Z", "+00:00"))
            if proposed.utcoffset() != timedelta(hours=9) or proposed.timestamp() <= self.clock():
                raise ValueError
            return {"status": "ready", "proposed_at": proposed.isoformat()}
        except Exception:
            return {"status": "clarify", "reason": "한국 시간 기준의 가능한 날짜와 시각 하나를 다시 말씀해 주세요."}

    def _information(self, context_id: str, speech: str) -> str | None:
        if self.dialogue_info is None:
            return None
        try:
            answer = self.dialogue_info(context_id, speech)
        except Exception:
            # A failed read must neither leak callback details nor turn a
            # question containing a date into a scheduling proposal.
            return "업무 정보를 지금 확인하지 못했습니다. 업무 화면에서 연결 상태를 확인해 주세요."
        if not isinstance(answer, str) or not answer.strip():
            return None
        return self._scrub(answer.strip())[:1400]

    @staticmethod
    def _fragment_parts(text: str) -> tuple[bool, bool]:
        return (bool(re.search(r"\d{4}-\d{2}-\d{2}|\d+월\s*\d+일|[월화수목금토일]요일|내일|모레|글피|오늘", text)),
                bool(re.search(r"\d{1,2}:\d{2}|(?:오전|오후)\s*[\d한두세네다섯여섯일곱여덟아홉열]+\s*시", text)))

    @classmethod
    def _single_fragment(cls, text: str) -> bool:
        # Never carry a refusal, multiple candidates, information question or
        # explicit reset forward into an otherwise valid time-only utterance.
        return (bool(text) and len(text) < 60 and sum(cls._fragment_parts(text)) == 1
                and not re.search(r"안\s*(?:돼|되|됩|될)|못|어렵|어려|불가|아니|또는|혹은|거절|취소|말고|제외|않|다시|처음|새로|알려|궁금|수수료|비용|브리핑|영향|어떻게|왜|무엇|언제|인가요|나요|가요|\?", text))

    @classmethod
    def _complement(cls, left: str, right: str) -> bool:
        return cls._single_fragment(left) and cls._single_fragment(right) and cls._fragment_parts(left) != cls._fragment_parts(right)

    def handle_voice(self, form: Mapping, signature: str, request_path: str = "/phone/voice") -> str:
        self.config.validate()
        if not isinstance(request_path, str) or not request_path.startswith("/phone/") or "\r" in request_path or "\n" in request_path:
            raise PhoneSecurityError("유효하지 않은 전화 콜백입니다.")
        path = urlsplit(request_path)
        if path.scheme or path.netloc or path.fragment or path.path not in ("/phone/voice", "/phone/gather", "/phone/status"):
            raise PhoneSecurityError("유효하지 않은 전화 콜백입니다.")
        if not validate_twilio_signature(self.config.auth_token, self._callback_url(request_path), form, signature):
            raise PhoneSecurityError("전화 콜백 서명이 올바르지 않습니다.")
        query = parse_qs(path.query, keep_blank_values=True, max_num_fields=8)
        context_id, token = _one(query, "context_id"), _one(query, "token")
        call_sid = _one(form, "CallSid")
        if (_one(form, "AccountSid") != self.config.account_sid or not SID.fullmatch(call_sid)
                or _one(form, "To") != self.config.test_to_number or _one(form, "From") != self.config.from_number):
            raise PhoneSecurityError("허용되지 않은 테스트 통화입니다.")
        canonical = json.dumps({key: _values(form, key) for key in sorted(form)}, ensure_ascii=False, sort_keys=True)
        if len(canonical) > 65536:
            raise PhoneSecurityError("전화 콜백이 너무 큽니다.")
        event_key = hashlib.sha256((request_path + "\n" + canonical).encode()).hexdigest()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM phone_calls WHERE context_id=?", (context_id,)).fetchone()
            if not row or not token or not hmac.compare_digest(row["callback_token"], token):
                raise PhoneSecurityError("등록되지 않은 테스트 통화입니다.")
            if row["call_sid"] and row["call_sid"] != call_sid:
                raise PhoneSecurityError("등록되지 않은 테스트 통화입니다.")
            cached = db.execute("SELECT response FROM phone_webhooks WHERE event_key=?", (event_key,)).fetchone()
            if cached:
                return cached["response"]
            db.execute("UPDATE phone_calls SET call_sid=?,updated_at=? WHERE context_id=?", (call_sid, self.clock(), context_id))
            if path.path == "/phone/status":
                status = _one(form, "CallStatus")
                ranks = {"queued": 0, "initiated": 1, "ringing": 2, "in-progress": 3,
                         "completed": 4, "busy": 4, "failed": 4, "no-answer": 4, "canceled": 4}
                if status not in ranks:
                    raise PhoneSecurityError("알 수 없는 통화 상태입니다.")
                if ranks[status] >= ranks.get(row["provider_status"], -1):
                    db.execute("UPDATE phone_calls SET provider_status=? WHERE context_id=?", (status, context_id))
                response = "<Response />"
            elif path.path == "/phone/voice":
                # Retries of the initial callback must not reset dialogue state.
                if row["turn"] > 0 or row["stage"] == "confirmed":
                    response = self._twiml("이미 안내한 통화입니다. 업무 화면에서 결과를 확인해 주세요.", hangup=True)
                else:
                    response = self._twiml("안녕하세요. 저는 에이 엑스 오피스의 인공지능 일정 조율 도우미입니다. 테스트 전화입니다. 업무 일정도 물어보실 수 있습니다. 가능한 일정 하나를 연월일과 오전 또는 오후 시각으로 말씀해 주세요. 이 통화는 예약이나 비용 승인을 확정하지 않습니다.", row, turn=0)
            else:
                try:
                    requested_turn = int(_one(query, "turn", "-1"))
                except ValueError:
                    raise PhoneSecurityError("유효하지 않은 대화 차례입니다.") from None
                if requested_turn != row["turn"]:
                    raise PhoneSecurityError("이미 처리했거나 유효하지 않은 대화 차례입니다.")
                speech = _one(form, "SpeechResult").strip()[:1200]
                digits = _one(form, "Digits")
                transcript = json.loads(row["transcript"])
                if speech:
                    transcript.append({"role": "user", "text": self._scrub(speech)})
                stage, proposal, confirmed = row["stage"], row["proposal"], row["confirmed_text"]
                turn = row["turn"] + 1
                fragment = row["fragment"]
                expired = self.clock() - row["created_at"] >= 180 or turn > self.max_total_turns
                information = self._information(context_id, speech) if stage == "collect" and speech and not digits and not expired else None
                attempts = row["attempts"] + (0 if information is not None else 1)
                normalized = re.sub(r"[\s.!?,。]+", "", speech)
                yes = normalized in {"네", "예", "맞아요", "맞습니다", "네맞아요", "네맞습니다", "확인", "확인했습니다", "동의합니다"}
                no = normalized in {"아니요", "아닙니다", "아니", "틀렸어요", "틀렸습니다"}
                if stage == "confirmed":
                    response = self._twiml("일정 후보는 이미 기록되었습니다. 감사합니다.", hangup=True)
                elif expired:
                    stage, proposal, fragment = "incomplete", "", ""
                    response = self._twiml("테스트 통화 시간이 끝났습니다. 업무 화면에서 대화를 이어 주세요. 감사합니다.", hangup=True)
                elif stage == "confirm" and ((not speech and digits == "1") or (yes and not digits)):
                    confirmed = datetime.fromisoformat(proposal).strftime("%Y-%m-%d %H:%M") + " KST"
                    stage = "confirmed"
                    message = "확인한 일정 후보를 기록했습니다. 담당자의 별도 승인 전에는 예약이나 비용 처리가 확정되지 않습니다. 감사합니다."
                    transcript.append({"role": "assistant", "text": message})
                    response = self._twiml(message, hangup=True)
                elif attempts >= self.max_turns:
                    stage = "incomplete"
                    fragment = ""
                    response = self._twiml("일정을 확실히 확인하지 못했습니다. 담당자에게 전달하겠습니다. 감사합니다.", hangup=True)
                elif stage == "confirm" and not speech and not digits:
                    message = self._confirmation(proposal)
                    response = self._twiml(message, row, turn=turn)
                elif stage == "confirm" and (no or digits == "2"):
                    stage, proposal, fragment = "collect", "", ""
                    message = "알겠습니다. 가능한 날짜와 시각 하나를 다시 말씀해 주세요."
                    response = self._twiml(message, row, turn=turn)
                elif stage == "confirm" and (yes or digits):
                    # Conflicting speech and DTMF never count as confirmation.
                    message = "확인이 모호합니다. 맞으면 네 또는 1번, 틀리면 아니요 또는 2번으로 알려 주세요."
                    response = self._twiml(message, row, turn=turn)
                else:
                    if information is not None:
                        stage, proposal, fragment = "collect", "", ""
                        message = information + " 가능한 날짜와 시각을 말씀하시거나 업무에 대해 더 물어보세요."
                        transcript.append({"role": "assistant", "text": message, "kind": "information"})
                    else:
                        parsed = self._interpret(speech) if speech else {"status": "clarify", "reason": "말씀을 듣지 못했습니다. 가능한 날짜와 시각을 다시 말씀해 주세요."}
                        if parsed["status"] != "ready" and fragment and self._complement(fragment, speech):
                            combined = fragment + " " + speech if self._fragment_parts(fragment)[0] else speech + " " + fragment
                            parsed = self._interpret(combined)
                        if parsed["status"] == "ready":
                            proposal, stage, fragment = parsed["proposed_at"], "confirm", ""
                            message = self._confirmation(proposal)
                        else:
                            stage, proposal = "collect", ""
                            # Silence is not another utterance. Keep an isolated
                            # date/time only until a substantive next utterance.
                            fragment = (speech if self._single_fragment(speech) else "") if speech else fragment
                            message = parsed["reason"]
                        transcript.append({"role": "assistant", "text": message})
                    response = self._twiml(message, row, turn=turn)
                db.execute("UPDATE phone_calls SET stage=?,proposal=?,confirmed_text=?,transcript=?,turn=?,updated_at=?,attempts=?,fragment=? WHERE context_id=?",
                           (stage, proposal, confirmed, json.dumps(transcript, ensure_ascii=False), turn, self.clock(), attempts, fragment, context_id))
            db.execute("INSERT INTO phone_webhooks(event_key,context_id,response) VALUES(?,?,?)", (event_key, context_id, response))
            return response

    @staticmethod
    def _confirmation(proposal: str) -> str:
        value = datetime.fromisoformat(proposal)
        label = f"한국 시간 {value.year}년 {value.month}월 {value.day}일 {value.hour}시 {value.minute}분"
        return label + "으로 이해했습니다. 이 일정 후보가 맞으면 네 또는 1번, 틀리면 아니요 또는 2번으로 알려 주세요."

    def result(self, context_id: str) -> dict | None:
        with self._db() as db:
            row = db.execute("SELECT * FROM phone_calls WHERE context_id=?", (context_id,)).fetchone()
        if not row or row["stage"] != "confirmed":
            return None
        transcript = json.loads(row["transcript"])
        return {"confirmed_text": row["confirmed_text"], "proposed_at": row["proposal"],
                "transcript": "\n".join(("상대: " if x["role"] == "user" else "AI: ") + x["text"] for x in transcript),
                "call_sid": row["call_sid"]}
