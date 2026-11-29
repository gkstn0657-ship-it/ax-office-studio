"""Independent Vonage PSTN adapter; no legacy phone/provider imports.

The operator HTTP boundary must authenticate X-AX-Operator against its private
AX_VOICE_OPERATOR_TOKEN and derive operator_id from the authenticated session.
Do not accept operator identity from an anonymous JSON body. This module never
publishes an HTTP listener, creates accounts/numbers, approves fees or edits a
calendar. Every outbound task needs two explicit True authorizations.
"""
from __future__ import annotations

import base64
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import html
import json
import math
import os
from pathlib import Path
import re
import secrets
import sqlite3
import ssl
import time
from typing import Callable
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener
import uuid

KST = timezone(timedelta(hours=9))
E164 = re.compile(r"\+[1-9][0-9]{7,14}\Z")
ROOT = Path(__file__).resolve().parent


class VoiceError(Exception):
    """Sanitized provider/configuration error, safe for the operator UI."""


class VoiceSecurityError(VoiceError):
    pass


def _canonical(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _b64(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def _unb64(value: str) -> bytes:
    if not re.fullmatch(r"[A-Za-z0-9_-]+", value):
        raise ValueError
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON field")
        result[key] = value
    return result


def _json(raw):
    return json.loads(raw, object_pairs_hook=_unique_object,
                      parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))


def _uuid(value) -> str:
    try:
        return str(uuid.UUID(str(value)))
    except (ValueError, TypeError, AttributeError):
        raise VoiceSecurityError("통화 식별자 형식이 올바르지 않습니다.") from None


@dataclass(frozen=True)
class VonageConfig:
    application_id: str = field(default="", repr=False)
    api_key: str = field(default="", repr=False)
    signature_secret: str = field(default="", repr=False)
    private_key_file: str = field(default="", repr=False)
    public_base_url: str = ""
    enabled: bool = False
    max_calls_per_hour: int = 10
    max_call_seconds: int = 180
    max_turns: int = 20
    allowed_country_codes: tuple[str, ...] = ("82",)
    account_mode: str = "application"
    trial_registered_number: str = field(default="", repr=False)

    @classmethod
    def from_env(cls, env=None):
        env = os.environ if env is None else env
        return cls(application_id=env.get("VONAGE_APPLICATION_ID", "").strip(),
                   api_key=env.get("VONAGE_API_KEY", "").strip(),
                   signature_secret=env.get("VONAGE_SIGNATURE_SECRET", "").strip(),
                   private_key_file=env.get("VONAGE_PRIVATE_KEY_FILE", "").strip(),
                   public_base_url=env.get("VONAGE_PUBLIC_BASE_URL", "").strip().rstrip("/"),
                   enabled=env.get("VONAGE_VOICE_ENABLED") == "1",
                   account_mode=env.get("VONAGE_ACCOUNT_MODE", "application").strip(),
                   trial_registered_number=env.get("VONAGE_TRIAL_REGISTERED_NUMBER", "").strip(),
                   allowed_country_codes=tuple(dict.fromkeys(x.strip() for x in env.get("VONAGE_ALLOWED_COUNTRY_CODES", "82").split(",") if x.strip())))

    def validate(self, *, outbound=False):
        if outbound and not self.enabled:
            raise VoiceError("Vonage 실제 발신이 비활성화되어 있습니다.")
        try:
            _uuid(self.application_id)
        except VoiceSecurityError:
            raise VoiceError("VONAGE_APPLICATION_ID 설정이 필요합니다.") from None
        if not self.api_key or len(self.signature_secret) < 16:
            raise VoiceError("Vonage API key와 signed-webhook signature secret을 설정하세요.")
        path = Path(self.private_key_file).expanduser().resolve() if self.private_key_file else None
        if not path or path == ROOT or ROOT in path.parents:
            raise VoiceError("Vonage 애플리케이션 RSA 키 파일을 프로젝트 밖에 지정하세요.")
        try:
            if not path.is_file() or path.stat().st_size > 32768:
                raise OSError
        except OSError:
            raise VoiceError("지정한 Vonage 애플리케이션 키 파일을 읽을 수 없습니다.") from None
        try:
            parsed = urlsplit(self.public_base_url)
            # Accessing these properties also checks malformed brackets/ports.
            host, port = parsed.hostname or "", parsed.port
        except (ValueError, TypeError):
            raise VoiceError("VONAGE_PUBLIC_BASE_URL에 공개 HTTPS origin을 설정하세요.") from None
        if (parsed.scheme != "https" or parsed.username or parsed.password or parsed.query
                or parsed.fragment or parsed.path not in ("", "/") or "." not in host
                or port not in (None, 443)
                or host.lower().endswith((".local", ".localhost", ".internal", ".invalid"))
                or re.fullmatch(r"[\d.]+", host)):
            raise VoiceError("VONAGE_PUBLIC_BASE_URL에 공개 HTTPS origin을 설정하세요.")
        if not 1 <= self.max_calls_per_hour <= 50 or not 30 <= self.max_call_seconds <= 300 or not 2 <= self.max_turns <= 30:
            raise VoiceError("발신 횟수·통화 시간·대화 차례 제한을 확인하세요.")
        if not self.allowed_country_codes or any(not re.fullmatch(r"[1-9]\d{0,2}", x) for x in self.allowed_country_codes):
            raise VoiceError("허용한 국가번호를 설정하세요.")
        if self.account_mode not in ("application", "trial"):
            raise VoiceError("Vonage 계정의 회선 유형을 확인하세요.")
        if self.account_mode == "trial" and not self.allows_number(self.trial_registered_number):
            raise VoiceError("가입할 때 등록한 본인 번호를 허용 국가의 +국가번호 형식으로 지정하세요.")

    def allows_number(self, value):
        return (isinstance(value, str) and bool(E164.fullmatch(value)) and not value.startswith("+820")
                and any(value[1:].startswith(code) for code in self.allowed_country_codes))

    def caller_for(self, destination, *, owner_calendar_test):
        if not self.allows_number(destination):
            raise VoiceError("허용 국가의 수신 번호 하나를 국제 E.164 형식으로 지정하세요.")
        if self.account_mode == "application":
            return {"random_from_number": True}
        if (self.account_mode != "trial" or owner_calendar_test is not True
                or self.trial_registered_number != destination):
            raise VoiceSecurityError("체험 회선은 Vonage 가입 시 등록한 본인 번호의 일정 승인 테스트 전용입니다.")
        return {"from": {"type": "phone", "number": "123456789"}}

    def readiness(self):
        names = {"VONAGE_APPLICATION_ID": self.application_id, "VONAGE_API_KEY": self.api_key,
                 "VONAGE_SIGNATURE_SECRET": self.signature_secret, "VONAGE_PRIVATE_KEY_FILE": self.private_key_file,
                 "VONAGE_PUBLIC_BASE_URL": self.public_base_url}
        if self.account_mode == "trial":
            names["VONAGE_TRIAL_REGISTERED_NUMBER"] = self.trial_registered_number
        try:
            self.validate()
            configured = True
        except (VoiceError, ValueError):
            configured = False
        return {"provider": "vonage", "configured": configured, "enabled": self.enabled,
                "missing_fields": [key for key, value in names.items() if not value],
                "live_pstn_verified": False, "account_mode": self.account_mode,
                "caller_selection": "signup_number_test" if self.account_mode == "trial" else "existing_application_assigned_numbers",
                "caller_id_display_guaranteed": False}

    def status(self):
        return self.readiness()


def application_jwt(config: VonageConfig, now: int) -> str:
    """Short-lived RS256 JWT; cryptography is required only for actual dispatch."""
    try:
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import padding, rsa
        key = serialization.load_pem_private_key(Path(config.private_key_file).expanduser().read_bytes(), password=None)
        if not isinstance(key, rsa.RSAPrivateKey) or key.key_size < 2048:
            raise ValueError
        header = _b64(b'{"alg":"RS256","typ":"JWT"}')
        claims = _b64(_canonical({"application_id": config.application_id, "iat": now,
                                  "exp": now + 300, "jti": str(uuid.uuid4())}).encode())
        unsigned = (header + "." + claims).encode("ascii")
        signature = key.sign(unsigned, padding.PKCS1v15(), hashes.SHA256())
        return unsigned.decode() + "." + _b64(signature)
    except Exception:
        raise VoiceError("Vonage RSA 인증을 준비하지 못했습니다. 키 파일과 cryptography 설치를 확인하세요.") from None


def verify_signed_webhook(config: VonageConfig, raw_body: bytes, authorization: str, now: float) -> dict:
    """HS256, account/app binding, age, and exact raw-body SHA-256 all required."""
    try:
        if not isinstance(raw_body, bytes) or len(raw_body) > 65536 or not authorization.startswith("Bearer "):
            raise ValueError
        token = authorization[7:]
        if len(token) > 8192:
            raise ValueError
        parts = token.split(".")
        if len(parts) != 3:
            raise ValueError
        header, claims = _json(_unb64(parts[0])), _json(_unb64(parts[1]))
        if (header.get("alg") != "HS256" or header.get("typ", "JWT") != "JWT"
                or any(key in header for key in ("crit", "jku", "jwk", "x5u"))):
            raise ValueError
        mac = hmac.new(config.signature_secret.encode(), (parts[0] + "." + parts[1]).encode("ascii"), hashlib.sha256).digest()
        if not hmac.compare_digest(mac, _unb64(parts[2])):
            raise ValueError
        issued = claims.get("iat")
        if (type(issued) is not int or abs(now - issued) > 300 or claims.get("iss") != "Vonage"
                or claims.get("api_key") != config.api_key or claims.get("application_id") != config.application_id
                or not isinstance(claims.get("jti"), str) or not 8 <= len(claims["jti"]) <= 200
                or claims.get("payload_hash") != _sha(raw_body)):
            raise ValueError
        if "exp" in claims and (type(claims["exp"]) is not int or claims["exp"] <= now):
            raise ValueError
        return {"jti": claims["jti"], "issued_at": issued, "body_hash": _sha(raw_body),
                "token_hash": _sha(token.encode()), "account_digest": _sha(config.api_key.encode())}
    except Exception:
        raise VoiceSecurityError("Vonage 콜백 서명 또는 원문 검증에 실패했습니다.") from None


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _http(request):
    context = ssl.create_default_context()
    try:
        import certifi
        context = ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        pass
    try:
        with build_opener(_NoRedirect(), HTTPSHandler(context=context)).open(request, timeout=15) as response:
            raw = response.read(65537)
            if len(raw) > 65536:
                raise ValueError
            return _json(raw)
    except HTTPError as exc:
        raise VoiceError("Vonage 발신 요청이 거절되었습니다. HTTP " + str(exc.code)) from None
    except Exception:
        raise VoiceError("Vonage 발신 응답이 불확실합니다. 자동 재발신하지 않습니다.") from None


class VonageVoice:
    def __init__(self, config: VonageConfig, db_path, parser: Callable,
                 dialogue_info: Callable | None = None, *, transport=None, clock=time.time):
        self.config, self.path, self.parser = config, Path(db_path), parser
        self.dialogue_info, self.transport, self.clock = dialogue_info, transport or _http, clock
        self.live_transport = transport is None
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS vonage_calls (
                    task_id TEXT PRIMARY KEY, request_id TEXT UNIQUE NOT NULL, operator_id TEXT NOT NULL,
                    destination TEXT NOT NULL, agenda TEXT NOT NULL, callback_token TEXT NOT NULL,
                    call_id TEXT UNIQUE, dispatch_status TEXT NOT NULL, provider_status TEXT NOT NULL DEFAULT '',
                    stage TEXT NOT NULL DEFAULT 'collect', proposal TEXT NOT NULL DEFAULT '',
                    transcript TEXT NOT NULL DEFAULT '[]', turn INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL, updated_at REAL NOT NULL, confirmed_at REAL,
                    confirmed_event INTEGER, result_hash TEXT, live_dispatch INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS vonage_webhooks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, jti TEXT UNIQUE NOT NULL, event_key TEXT UNIQUE NOT NULL,
                    task_id TEXT NOT NULL, call_id TEXT NOT NULL, kind TEXT NOT NULL, turn INTEGER,
                    body_hash TEXT NOT NULL, token_hash TEXT NOT NULL, issued_at INTEGER NOT NULL,
                    received_at REAL NOT NULL, account_digest TEXT NOT NULL, signature_verified INTEGER NOT NULL,
                    response TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS vonage_owner_calendar (
                    task_id TEXT PRIMARY KEY, earliest TEXT NOT NULL, review_event INTEGER UNIQUE,
                    decision_event INTEGER UNIQUE
                );
            """)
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

    def _scrub(self, text):
        value = str(text)[:2000]
        for private in (self.config.signature_secret, self.config.api_key):
            if private:
                value = value.replace(private, "[비공개]")
        return re.sub(r"\+\d{8,15}|01[016789][ -]?\d{3,4}[ -]?\d{4}", "[전화번호]", value)

    def _url(self, kind, row, turn=None):
        query = {"task": row["task_id"], "token": row["callback_token"]}
        if turn is not None:
            query["turn"] = str(turn)
        return self.config.public_base_url.rstrip("/") + "/voice/vonage/" + kind + "?" + urlencode(query)

    def _ncco(self, message, row=None, turn=None, done=False):
        actions = [{"action": "talk", "text": html.escape(self._scrub(message)[:1400]),
                    "language": "ko-KR", "style": 0, "premium": False}]
        if not done and row is not None:
            actions.append({"action": "input", "type": ["speech", "dtmf"],
                            "speech": {"language": "ko-KR", "endOnSilence": 2,
                                       "startTimeout": 8, "maxDuration": 30, "saveAudio": False},
                            "dtmf": {"maxDigits": 1, "timeOut": 5},
                            "eventMethod": "POST", "eventUrl": [self._url("input", row, turn)]})
        return actions

    @staticmethod
    def _receipt(row, reused):
        return {"task_id": row["task_id"], "call_id": row["call_id"],
                "status": row["dispatch_status"], "reused": reused, "provider": "vonage",
                "destination_masked": "***" + row["destination"][-4:],
                "live_dispatch": bool(row["live_dispatch"])}

    def start(self, task_id, destination_e164, *, operator_id, request_id,
              contact_authorized=False, explicit_request=False, agenda="", calendar_test_from=None):
        if explicit_request is not True or contact_authorized is not True:
            raise VoiceSecurityError("운영자가 해당 업무의 지정 연락처 발신을 직접 승인해야 합니다.")
        if not isinstance(operator_id, str) or not operator_id.strip() or len(operator_id) > 160:
            raise VoiceSecurityError("인증된 운영자 식별자가 필요합니다.")
        for value in (task_id, request_id):
            if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,160}", value):
                raise VoiceError("업무 또는 요청 식별자가 올바르지 않습니다.")
        caller = self.config.caller_for(destination_e164, owner_calendar_test=calendar_test_from is not None)
        if not isinstance(agenda, str) or len(agenda) > 1500:
            raise VoiceError("통화 안건은 1500자 이내로 입력하세요.")
        if calendar_test_from is not None:
            calendar_test_from = datetime.strptime(calendar_test_from, "%Y-%m-%d").date().isoformat()
        self.config.validate(outbound=True)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT * FROM vonage_calls WHERE task_id=? OR request_id=?", (task_id, request_id)).fetchall()
            if existing:
                row = existing[0]
                review = db.execute("SELECT earliest FROM vonage_owner_calendar WHERE task_id=?", (task_id,)).fetchone()
                if (len(existing) != 1 or row["task_id"] != task_id or row["operator_id"] != operator_id
                        or row["destination"] != destination_e164 or row["agenda"] != self._scrub(agenda)
                        or (review[0] if review else None) != calendar_test_from):
                    raise VoiceSecurityError("이미 사용한 업무·요청의 연락처나 안건을 바꿀 수 없습니다.")
                return self._receipt(row, True)
            now = self.clock()
            count = db.execute("SELECT COUNT(*) FROM vonage_calls WHERE operator_id=? AND created_at>?", (operator_id, now - 3600)).fetchone()[0]
            if count >= self.config.max_calls_per_hour:
                raise VoiceSecurityError("시간당 운영자 발신 한도에 도달했습니다.")
            active = db.execute("SELECT COUNT(*) FROM vonage_calls WHERE operator_id=? AND created_at>? AND provider_status NOT IN ('completed','failed','rejected','busy','timeout','unanswered','cancelled')",
                                (operator_id, now - self.config.max_call_seconds - 60)).fetchone()[0]
            if active:
                raise VoiceSecurityError("이 운영자의 진행 중이거나 결과가 불확실한 통화를 먼저 확인하세요.")
            db.execute("INSERT INTO vonage_calls(task_id,request_id,operator_id,destination,agenda,callback_token,dispatch_status,created_at,updated_at,live_dispatch) VALUES(?,?,?,?,?,?,'dispatching',?,?,?)",
                       (task_id, request_id, operator_id, destination_e164, self._scrub(agenda), secrets.token_urlsafe(32), now, now, int(self.live_transport)))
            row = db.execute("SELECT * FROM vonage_calls WHERE task_id=?", (task_id,)).fetchone()
            if calendar_test_from is not None:
                db.execute("INSERT INTO vonage_owner_calendar(task_id,earliest) VALUES(?,?)",(task_id,calendar_test_from))
        try:
            token = application_jwt(self.config, int(self.clock()))
            greeting = "안녕하세요. 저는 업무 일정 조율을 돕는 인공지능 비서입니다. " + row["agenda"] + " 가능한 날짜와 시각을 확인하고 싶습니다. 통화가 어려우시면 통화 종료라고 말씀해 주세요. 일정이나 비용은 담당자의 별도 승인 전에는 확정되지 않습니다."
            if calendar_test_from:
                day=datetime.fromisoformat(calendar_test_from)
                greeting=f"안녕하세요. AX 인공지능 일정 비서입니다. 본인이 신청한 구글 캘린더 연동 시험 전화입니다. {day.month}월 {day.day}일 이후 가능한 날짜와 시간을 말씀해 주세요. 시간을 다시 확인한 뒤, 비공개 검증 일정 등록을 별도로 여쭙겠습니다."
            payload = {"to": [{"type": "phone", "number": destination_e164[1:]}],
                       **caller, "event_url": [self._url("event", row)],
                       "event_method": "POST", "length_timer": self.config.max_call_seconds,
                       "ringing_timer": 25, "machine_detection": "hangup",
                       "ncco": self._ncco(greeting, row, 0)}
            request = Request("https://api.nexmo.com/v1/calls/", method="POST",
                              data=_canonical(payload).encode(),
                              headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
            response = self.transport(request)  # Exactly one POST; no retry policy here.
            call_id = _uuid(response.get("uuid"))
            with self._db() as db:
                db.execute("BEGIN IMMEDIATE")
                current = db.execute("SELECT * FROM vonage_calls WHERE task_id=?", (task_id,)).fetchone()
                if current["call_id"] and current["call_id"] != call_id:
                    raise VoiceSecurityError("제공자 통화 식별자 대조가 필요합니다.")
                db.execute("UPDATE vonage_calls SET call_id=?,dispatch_status='submitted',updated_at=? WHERE task_id=?", (call_id, self.clock(), task_id))
                current = db.execute("SELECT * FROM vonage_calls WHERE task_id=?", (task_id,)).fetchone()
            return self._receipt(current, False)
        except Exception:
            with self._db() as db:
                db.execute("UPDATE vonage_calls SET dispatch_status='uncertain',updated_at=? WHERE task_id=?", (self.clock(), task_id))
            raise VoiceError("발신 결과가 불확실합니다. 제공자 원본 통화 내역을 대조하기 전에는 재발신하지 않습니다.") from None

    @staticmethod
    def _speech(body):
        speech = body.get("speech", {})
        results = speech.get("results", []) if isinstance(speech, dict) else []
        if not isinstance(results, list):
            return ""
        parsed = []
        for item in results[:5]:
            if not isinstance(item, dict):
                continue
            try:
                confidence = float(item.get("confidence", 0))
                text = item.get("text", "")
                if math.isfinite(confidence) and isinstance(text, str):
                    parsed.append((confidence, text))
            except (ValueError, TypeError):
                pass
        parsed.sort(reverse=True)
        if not parsed or parsed[0][0] < 0.6 or len(parsed[0][1]) > 1200:
            return ""
        if len(parsed) > 1 and parsed[0][0] - parsed[1][0] < 0.08 and parsed[0][1] != parsed[1][1]:
            return ""
        return parsed[0][1].strip()

    def _parse(self, text):
        try:
            result = self.parser(text)
            if not isinstance(result, dict) or result.get("status") != "ready":
                return None
            proposed = datetime.fromisoformat(str(result["proposed_at"]).replace("Z", "+00:00"))
            if proposed.tzinfo is None or proposed.timestamp() <= self.clock():
                return None
            return proposed.astimezone(KST).isoformat()
        except Exception:
            return None

    @staticmethod
    def _confirmation(proposed):
        date = datetime.fromisoformat(proposed)
        return f"한국 시간 {date.year}년 {date.month}월 {date.day}일 {date.hour}시 {date.minute}분으로 이해했습니다. 이 일정 후보가 맞으면 네 또는 1번, 틀리면 아니요 또는 2번으로 알려 주세요."

    @staticmethod
    def _calendar_question(proposed):
        day=datetime.fromisoformat(proposed)
        return (f"한국 시간 {day.year}년 {day.month}월 {day.day}일 {day.hour}시 {day.minute}분에 "
                "내 구글 캘린더에 루멘 미니 촬영 검증 일정을 등록하거나 기존 검증 일정을 이 시각으로 변경합니다. "
                "초대 발송과 비용 결제는 없습니다. 이를 승인하시면 일정 등록을 승인합니다, 라고 말씀해 주세요. 거절하려면 아니요라고 말씀해 주세요.")

    def webhook(self, kind, raw_body: bytes, authorization: str, query=""):
        if kind not in ("input", "event"):
            raise VoiceSecurityError("허용하지 않은 전화 콜백 경로입니다.")
        checked = verify_signed_webhook(self.config, raw_body, authorization, self.clock())
        try:
            if isinstance(query, dict):
                params = {key: value if isinstance(value, list) else [value] for key, value in query.items()}
                if len(params) > 4 or any(not isinstance(x, str) for values in params.values() for x in values):
                    raise ValueError
            else:
                params = parse_qs(query.lstrip("?"), keep_blank_values=True, max_num_fields=4)
            if any(len(value) != 1 for value in params.values()):
                raise ValueError
            task_id, callback_token = params["task"][0], params["token"][0]
            body = _json(raw_body)
            call_id = _uuid(body["uuid"])
            turn = int(params.get("turn", ["-1"])[0])
        except Exception:
            raise VoiceSecurityError("전화 콜백 형식이 올바르지 않습니다.") from None
        event_key = _sha((kind + "?" + _canonical(params) + "\n").encode() + raw_body)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM vonage_calls WHERE task_id=?", (task_id,)).fetchone()
            if (not row or not hmac.compare_digest(row["callback_token"], callback_token)
                    or row["call_id"] and row["call_id"] != call_id):
                raise VoiceSecurityError("등록된 업무의 통화가 아닙니다.")
            if body.get("to") is not None and str(body["to"]).lstrip("+") != row["destination"][1:]:
                raise VoiceSecurityError("업무에 지정한 수신 번호와 다른 콜백입니다.")
            previous = db.execute("SELECT * FROM vonage_webhooks WHERE jti=? OR event_key=?", (checked["jti"], event_key)).fetchall()
            if previous:
                if any(x["event_key"] != event_key or x["body_hash"] != checked["body_hash"] for x in previous):
                    raise VoiceSecurityError("다른 요청에 재사용한 콜백입니다.")
                return _json(previous[0]["response"])
            db.execute("UPDATE vonage_calls SET call_id=?,updated_at=? WHERE task_id=?", (call_id, self.clock(), task_id))
            stage, proposal = row["stage"], row["proposal"]
            review=db.execute("SELECT * FROM vonage_owner_calendar WHERE task_id=?", (task_id,)).fetchone()
            transcript, new_turn = _json(row["transcript"]), row["turn"]
            confirmed_now = False
            review_now = decision_now = False
            if kind == "event":
                allowed = {"started", "ringing", "answered", "machine", "completed", "busy", "cancelled", "failed", "rejected", "timeout", "unanswered"}
                status = body.get("status")
                if status not in allowed:
                    raise VoiceSecurityError("알 수 없는 제공자 통화 상태입니다.")
                terminal = {"completed", "busy", "cancelled", "failed", "rejected", "timeout", "unanswered"}
                if row["provider_status"] not in terminal:
                    db.execute("UPDATE vonage_calls SET provider_status=? WHERE task_id=?", (status, task_id))
                response = {}
            else:
                if turn != row["turn"]:
                    raise VoiceSecurityError("이미 처리했거나 유효하지 않은 대화 차례입니다.")
                new_turn += 1
                text = self._speech(body)
                dtmf = body.get("dtmf", {})
                digits = dtmf.get("digits", "") if isinstance(dtmf, dict) else ""
                terminal_stage = stage in ("confirmed", "declined", "incomplete")
                if text and not terminal_stage:
                    transcript.append({"role": "user", "text": self._scrub(text)})
                normalized = re.sub(r"[\s.!?,。]+", "", text)
                yes = normalized in {"네", "예", "맞아요", "맞습니다", "네맞아요", "네맞습니다", "확인했습니다"}
                no = normalized in {"아니요", "아닙니다", "아니", "틀렸어요"}
                if terminal_stage:
                    message, done = "일정 후보는 이미 기록되었습니다. 감사합니다.", True
                elif self.clock() - row["created_at"] > self.config.max_call_seconds or new_turn >= self.config.max_turns:
                    stage, message, done = "incomplete", "일정을 확실히 확인하지 못했습니다. 담당자에게 전달하겠습니다.", True
                elif re.search(r"통화\s*종료|전화\s*끊|연락하지|전화하지|취소", text) or stage == "collect" and no:
                    stage, message, done = "declined", "알겠습니다. 이 통화는 종료하고 다시 자동 발신하지 않겠습니다.", True
                elif stage == "calendar_review" and review:
                    if normalized in {"일정등록을승인합니다", "일정등록승인합니다", "일정등록을승인해요"} and not digits:
                        stage, confirmed_now, decision_now = "confirmed", True, True
                        message, done = "검증 일정 등록 승인을 받았습니다. 반영 후 구글 캘린더에서 원본을 확인하겠습니다.", True
                    elif no or digits == "2" or re.search("거절|승인하지|승인안",normalized):
                        stage, message, done = "declined", "검증 일정을 등록하지 않겠습니다. 감사합니다.", True
                    else:
                        message,done=self._calendar_question(proposal),False
                elif stage == "confirm" and review and ((yes and not digits) or (not text and digits == "1")):
                    stage, review_now = "calendar_review", True
                    message, done = self._calendar_question(proposal), False
                elif stage == "confirm" and ((yes and not digits) or (not text and digits == "1")):
                    stage, confirmed_now = "confirmed", True
                    message, done = "확인한 일정 후보를 기록했습니다. 담당자의 별도 승인 전에는 일정 변경이나 비용 처리가 확정되지 않습니다. 감사합니다.", True
                elif stage == "confirm" and (no or digits == "2"):
                    stage, proposal = "collect", ""
                    message, done = "알겠습니다. 가능한 날짜와 시각 하나를 다시 말씀해 주세요.", False
                elif stage == "confirm" and not text:
                    message, done = self._confirmation(proposal), False
                else:
                    answer = None
                    if self.dialogue_info and stage != "confirm" and text:
                        try:
                            answer = self.dialogue_info(task_id, text)
                        except Exception:
                            pass
                    if answer:
                        message, done = self._scrub(answer) + " 가능한 날짜와 시각도 알려 주세요.", False
                    else:
                        candidate = self._parse(text) if text else None
                        if candidate and review and candidate[:10] < review["earliest"]:
                            stage,proposal="collect",""
                            message,done=review["earliest"]+" 이후의 가능한 촬영 날짜와 시각을 말씀해 주세요.",False
                        elif candidate:
                            proposal, stage = candidate, "confirm"
                            message, done = self._confirmation(proposal), False
                        else:
                            stage, proposal = "collect", ""
                            message, done = "날짜와 시각을 명확히 듣지 못했습니다. 가능한 연월일과 오전 또는 오후 시각 하나를 다시 말씀해 주세요.", False
                if not terminal_stage:
                    transcript.append({"role": "assistant", "text": self._scrub(message)})
                response = self._ncco(message, row, new_turn, done=done)
                db.execute("UPDATE vonage_calls SET stage=?,proposal=?,transcript=?,turn=?,confirmed_at=CASE WHEN ? THEN ? ELSE confirmed_at END WHERE task_id=?",
                           (stage, proposal, _canonical(transcript), new_turn, int(confirmed_now), self.clock(), task_id))
            cursor = db.execute("INSERT INTO vonage_webhooks(jti,event_key,task_id,call_id,kind,turn,body_hash,token_hash,issued_at,received_at,account_digest,signature_verified,response) VALUES(?,?,?,?,?,?,?,?,?,?,?,1,?)",
                                (checked["jti"], event_key, task_id, call_id, kind, turn, checked["body_hash"], checked["token_hash"], checked["issued_at"], self.clock(), checked["account_digest"], _canonical(response)))
            if review_now:
                db.execute("UPDATE vonage_owner_calendar SET review_event=? WHERE task_id=?",(cursor.lastrowid,task_id))
            if decision_now:
                db.execute("UPDATE vonage_owner_calendar SET decision_event=? WHERE task_id=?",(cursor.lastrowid,task_id))
            if confirmed_now:
                db.execute("UPDATE vonage_calls SET confirmed_event=? WHERE task_id=?", (cursor.lastrowid, task_id))
                fresh = db.execute("SELECT * FROM vonage_calls WHERE task_id=?", (task_id,)).fetchone()
                event = db.execute("SELECT * FROM vonage_webhooks WHERE id=?", (cursor.lastrowid,)).fetchone()
                proof = self._proof(fresh, event)
                db.execute("UPDATE vonage_calls SET result_hash=? WHERE task_id=?", (_sha(_canonical(proof).encode()), task_id))
            return response

    @staticmethod
    def _proof(row, event):
        return {"provider": "vonage", "task_id": row["task_id"], "call_id": row["call_id"],
                "source": "signed_vonage_input_webhook", "signature_verified": bool(event["signature_verified"]),
                "webhook_record_id": event["id"], "provider_jti": event["jti"],
                "issued_at": event["issued_at"], "received_at": event["received_at"],
                "confirmed_at": row["confirmed_at"], "body_sha256": event["body_hash"],
                "signed_token_sha256": event["token_hash"], "transcript_sha256": _sha(row["transcript"].encode()),
                "destination_sha256": _sha(row["destination"].encode()), "proposed_at": row["proposal"],
                "live_dispatch": bool(row["live_dispatch"])}

    def _verified(self, call_id, task_id, require_live):
        with self._db() as db:
            row = db.execute("SELECT * FROM vonage_calls WHERE task_id=? AND call_id=?", (task_id, call_id)).fetchone()
            event = db.execute("SELECT * FROM vonage_webhooks WHERE id=?", (row["confirmed_event"],)).fetchone() if row else None
        if (not row or row["stage"] != "confirmed" or not event or event["kind"] != "input"
                or event["task_id"] != task_id or event["call_id"] != call_id or not event["signature_verified"]
                or require_live and not row["live_dispatch"]):
            raise VoiceSecurityError("실제 제공자 통화의 서명 검증된 확정 원장이 필요합니다.")
        proof = self._proof(row, event)
        if not row["result_hash"] or not hmac.compare_digest(row["result_hash"], _sha(_canonical(proof).encode())):
            raise VoiceSecurityError("통화 결과와 원장 해시가 일치하지 않습니다.")
        return row, proof

    def verify_result(self, call_id, task_id):
        """For the Google approval path: injected test transports are rejected."""
        _, proof = self._verified(_uuid(call_id), task_id, True)
        return self._public_proof(proof)

    def is_owner_calendar_test(self, task_id):
        with self._db() as db:
            return bool(db.execute("SELECT 1 FROM vonage_owner_calendar WHERE task_id=?",(task_id,)).fetchone())

    def owner_calendar_approved(self, call_id, task_id):
        row,proof=self._verified(_uuid(call_id), task_id, True)
        with self._db() as db:
            events=db.execute("""
                SELECT first.turn AS asked, last.turn AS approved, first.response, last.id AS decision,
                       first.account_digest AS first_account, last.account_digest AS last_account
                FROM vonage_owner_calendar consent
                JOIN vonage_webhooks first ON first.id=consent.review_event
                JOIN vonage_webhooks last ON last.id=consent.decision_event
                WHERE consent.task_id=? AND first.task_id=consent.task_id AND last.task_id=first.task_id
                AND first.call_id=? AND last.call_id=first.call_id AND first.kind='input' AND last.kind='input'
                AND first.signature_verified=1 AND last.signature_verified=1
            """,(task_id,row["call_id"])).fetchone()
        return bool(events and events["asked"] < events["approved"] and events["decision"]==proof["webhook_record_id"]
                    and events["first_account"]==events["last_account"]
                    and _json(events["response"])[0]["text"]==self._calendar_question(proof["proposed_at"]))

    @staticmethod
    def _public_proof(proof):
        # Identical record for result() and the direct verifier; convenience
        # fields are derived, while the digest covers the original ledger proof.
        return {**proof, "proof_sha256": _sha(_canonical(proof).encode()),
                "confirmed_text": datetime.fromisoformat(proof["proposed_at"]).strftime("%Y-%m-%d %H:%M") + " KST",
                "business_call": True}

    def result(self, task_id):
        with self._db() as db:
            row = db.execute("SELECT * FROM vonage_calls WHERE task_id=?", (task_id,)).fetchone()
        if not row or row["stage"] != "confirmed":
            return None
        row, proof = self._verified(row["call_id"], task_id, False)
        transcript = _json(row["transcript"])
        return {"task_id": task_id, "call_id": row["call_id"], "provider": "vonage",
                "status": "awaiting_operator_approval", "proposed_at": row["proposal"], "business_call": True,
                "confirmed_text": datetime.fromisoformat(row["proposal"]).strftime("%Y-%m-%d %H:%M") + " KST",
                "transcript": "\n".join(("상대: " if x["role"] == "user" else "AI: ") + x["text"] for x in transcript),
                "proof": self._public_proof(proof)}

    def recent(self, operator_id, limit=15):
        if not isinstance(operator_id, str) or not operator_id.strip() or len(operator_id) > 160:
            raise VoiceSecurityError("인증된 운영자 식별자가 필요합니다.")
        if type(limit) is not int or not 1 <= limit <= 50:
            raise VoiceError("통화 기록 조회 범위가 올바르지 않습니다.")
        with self._db() as db:
            rows = db.execute("SELECT * FROM vonage_calls WHERE operator_id=? ORDER BY created_at DESC,task_id LIMIT ?",
                              (operator_id, limit)).fetchall()
        return [{"task_id": row["task_id"], "call_id": row["call_id"],
                 "destination_masked": "***" + row["destination"][-4:],
                 "stage": row["stage"], "agenda": row["agenda"],
                 "provider_status": row["provider_status"], "dispatch_status": row["dispatch_status"],
                 "created_at": row["created_at"]} for row in rows]
