"""Opt-in Google test-account I/O. Importing this module performs no I/O.

App OAuth is independent of the Codex Google connector. No credentials or Google
account are inferred from the browser or the connector. Secrets must be supplied
as files outside ``workspace_root``; their values are never logged or returned.
Only the configured calendar, mailbox counterpart and Drive IDs are exposed.

Official API references checked 2026-11-28:
https://developers.google.com/identity/protocols/oauth2/native-app
https://developers.google.com/workspace/calendar/api/guides/version-resources
https://developers.google.com/workspace/calendar/api/v3/reference/events/patch
https://developers.google.com/workspace/gmail/api/guides/threads
https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.messages/list
https://developers.google.com/workspace/drive/api/guides/manage-downloads

Gmail does not promise exactly-once delivery for messages.send. A durable pending
record is committed BEFORE sending. An ambiguous delivery is reconciled using a
deterministic RFC Message-ID, never automatically resent. Retain the journal.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.message import EmailMessage
from email.header import decode_header, make_header
from email.policy import SMTP
from email.utils import getaddresses
from pathlib import Path
from typing import Any, Mapping

SCOPES = (
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/drive.readonly",
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.send",
)
CALENDAR = "https://www.googleapis.com/calendar/v3/calendars/"
DRIVE = "https://www.googleapis.com/drive/v3/files/"
GMAIL = "https://gmail.googleapis.com/gmail/v1/users/me/"
TOKEN_URL = "https://oauth2.googleapis.com/token"
MAX_BYTES = 2 * 1024 * 1024
_ID = re.compile(r"^[A-Za-z0-9_-]{1,256}$")


class GoogleIOError(RuntimeError):
    """Safe, value-free error suitable for displaying in the application."""


class LiveDisabled(GoogleIOError):
    pass


class ScopeViolation(GoogleIOError):
    pass


class VerificationError(GoogleIOError):
    pass


class IdempotencyConflict(GoogleIOError):
    pass


class UncertainDelivery(GoogleIOError):
    """A send may have succeeded. Reconcile; do not create another operation."""


class HTTPFailure(GoogleIOError):
    def __init__(self, status: int):
        self.status = status
        super().__init__(f"Google API HTTP {status}; response details suppressed")


def _email(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+", value):
        raise ScopeViolation("A single explicit test email address is required")
    return value.lower()


def _identifier(value: str) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise ScopeViolation("Invalid resource identifier")
    return value


def _outside(path: Path | None, workspace: Path) -> None:
    if path is not None and (not path.is_absolute() or path.resolve().is_relative_to(workspace.resolve())):
        raise ScopeViolation("OAuth files must use explicit absolute paths outside the workspace")


@dataclass(frozen=True, repr=False)
class GoogleConfig:
    workspace_root: Path
    live: bool = False
    calendar_id: str = ""
    test_email: str = ""
    account_email: str = ""
    drive_file_ids: tuple[str, ...] = ()
    token_file: Path | None = None
    oauth_client_file: Path | None = None
    journal_file: Path | None = None

    @classmethod
    def from_env(cls, workspace_root: str | Path, environ: Mapping[str, str] | None = None) -> "GoogleConfig":
        env = os.environ if environ is None else environ
        root = Path(workspace_root).resolve()
        def path(key: str) -> Path | None:
            return Path(env[key]).expanduser() if env.get(key) else None
        config = cls(
            workspace_root=root, live=env.get("AX_GOOGLE_LIVE") == "1",
            calendar_id=env.get("AX_GOOGLE_TEST_CALENDAR_ID", ""),
            test_email=env.get("AX_GOOGLE_TEST_EMAIL", ""),
            account_email=env.get("AX_GOOGLE_ACCOUNT_EMAIL", env.get("AX_GOOGLE_TEST_EMAIL", "")),
            drive_file_ids=tuple(x.strip() for x in env.get("AX_GOOGLE_DRIVE_FILE_IDS", "").split(",") if x.strip()),
            token_file=path("AX_GOOGLE_TOKEN_FILE"), oauth_client_file=path("AX_GOOGLE_OAUTH_CLIENT_FILE"),
            journal_file=path("AX_GOOGLE_JOURNAL_FILE") or root / "state" / "google-mail.sqlite3",
        )
        config.validate()
        return config

    def validate(self) -> None:
        _outside(self.token_file, self.workspace_root)
        _outside(self.oauth_client_file, self.workspace_root)
        if self.calendar_id and (self.calendar_id == "primary" or any(x in self.calendar_id for x in "\r\n")):
            raise ScopeViolation("Configure one explicit test calendar; primary is not accepted")
        if self.test_email:
            _email(self.test_email)
        if self.account_email:
            _email(self.account_email)
        for file_id in self.drive_file_ids:
            _identifier(file_id)


@dataclass(repr=False)
class HTTPResponse:
    status: int
    body: bytes
    headers: Mapping[str, str] = field(default_factory=dict)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Do not forward bearer credentials to a redirect destination.
        return None


class UrllibHTTP:
    """Bounded HTTPS transport; does not log request/response values."""
    def request(self, method: str, url: str, *, headers: Mapping[str, str], body: bytes | None = None) -> HTTPResponse:
        parts = urllib.parse.urlsplit(url)
        if parts.scheme != "https" or parts.hostname not in {"www.googleapis.com", "gmail.googleapis.com", "oauth2.googleapis.com"}:
            raise ScopeViolation("HTTP destination is outside the Google API allowlist")
        request = urllib.request.Request(url, data=body, headers=dict(headers), method=method)
        try:
            with urllib.request.build_opener(_NoRedirect()).open(request, timeout=20) as response:
                data = response.read(MAX_BYTES + 1)
                if len(data) > MAX_BYTES:
                    raise GoogleIOError("Google response exceeds the configured size limit")
                return HTTPResponse(response.status, data, dict(response.headers))
        except urllib.error.HTTPError as exc:
            # Never include a URL, request headers or provider error body.
            raise HTTPFailure(exc.code) from None
        except (urllib.error.URLError, TimeoutError, OSError):
            raise GoogleIOError("Google connection failed; request outcome may be unknown") from None


def _json(response: HTTPResponse) -> dict[str, Any]:
    if not 200 <= response.status < 300:
        raise HTTPFailure(response.status)
    try:
        value = json.loads(response.body)
    except (UnicodeError, ValueError):
        raise GoogleIOError("Google returned invalid JSON") from None
    if not isinstance(value, dict):
        raise GoogleIOError("Google returned an unexpected JSON shape")
    return value


def _read_secret(path: Path | None) -> dict[str, Any]:
    try:
        if path is None:
            raise ValueError
        value = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(value, dict):
            raise ValueError
        return value
    except (OSError, ValueError):
        raise GoogleIOError("OAuth file is missing or invalid; values suppressed") from None


def _write_secret(path: Path, value: dict[str, Any]) -> None:
    # The destination is user-selected and validated outside the workspace.
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + "." + secrets.token_hex(8) + ".tmp")
    try:
        with temporary.open("x", encoding="utf-8") as stream:
            os.chmod(temporary, 0o600)
            json.dump(value, stream)
        os.replace(temporary, path)
    except OSError:
        raise GoogleIOError("Unable to save OAuth file; values suppressed") from None
    finally:
        if temporary.exists():
            temporary.unlink()


class _Tokens:
    def __init__(self, config: GoogleConfig):
        self.config = config

    def access_token(self) -> str:
        data = _read_secret(self.config.token_file)
        token = data.get("access_token") or data.get("token")
        expires = data.get("expires_at")
        if expires is None and data.get("expiry"):
            try:
                expires = datetime.fromisoformat(data["expiry"].replace("Z", "+00:00")).timestamp()
            except (ValueError, TypeError):
                raise GoogleIOError("OAuth expiry metadata is invalid") from None
        try:
            fresh = token and expires is not None and float(expires) > time.time() + 60
        except (ValueError, TypeError):
            raise GoogleIOError("OAuth expiry metadata is invalid") from None
        if fresh:
            return str(token)
        client = _read_secret(self.config.oauth_client_file).get("installed", {}) if self.config.oauth_client_file else data
        if not all(client.get(k) for k in ("client_id", "client_secret")) or not data.get("refresh_token"):
            raise GoogleIOError("An approved Desktop OAuth token with refresh credentials is required")
        body = urllib.parse.urlencode({"client_id": client["client_id"], "client_secret": client["client_secret"], "refresh_token": data["refresh_token"], "grant_type": "refresh_token"}).encode()
        result = _json(UrllibHTTP().request("POST", TOKEN_URL, headers={"Content-Type": "application/x-www-form-urlencoded"}, body=body))
        if not result.get("access_token"):
            raise GoogleIOError("OAuth refresh did not return an access token")
        data.update(result)
        data["expires_at"] = time.time() + float(result.get("expires_in", 3600))
        assert self.config.token_file is not None
        _write_secret(self.config.token_file, data)
        return str(data["access_token"])


def authorize_desktop(config: GoogleConfig, *, timeout_seconds: int = 180, scopes: tuple[str, ...] = SCOPES) -> dict[str, Any]:
    """Explicit user action only: system-browser Desktop OAuth + PKCE loopback.

    Never called by import, status(), or GoogleIO construction. The token file
    remains outside the workspace. Calling this does not send email or patch an
    event. The Google Cloud project must have these APIs enabled and this user
    configured as a test user when its consent screen is in testing mode.
    """
    import http.server
    import webbrowser
    config.validate()
    if not config.live:
        raise LiveDisabled("Desktop authorization requires explicit live opt-in")
    if isinstance(scopes, str) or not scopes or any(scope not in SCOPES for scope in scopes):
        raise ScopeViolation("Choose supported explicit OAuth scopes")
    requested_scopes = tuple(dict.fromkeys(scopes))
    if config.token_file is None:
        raise GoogleIOError("Choose an OAuth token file outside the workspace first")
    client = _read_secret(config.oauth_client_file).get("installed")
    if not isinstance(client, dict) or not client.get("client_id") or not client.get("client_secret"):
        raise GoogleIOError("A Google Desktop OAuth client file is required")
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    answer: dict[str, str] = {}
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass  # Callback URLs contain an authorization code.

        def do_GET(self):
            parts = urllib.parse.urlsplit(self.path)
            params = urllib.parse.parse_qs(parts.query)
            valid = parts.path == "/" and hmac.compare_digest(params.get("state", [""])[0], state)
            if not valid:
                self.send_response(400)
                self.end_headers()
                return
            answer["code"] = params.get("code", [""])[0]
            answer["error"] = "denied" if params.get("error") else ""
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"You may close this window and return to AX Office.")
    with http.server.HTTPServer(("127.0.0.1", 0), Handler) as server:
        server.timeout = 1
        redirect = f"http://127.0.0.1:{server.server_port}/"
        url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode({"client_id": client["client_id"], "redirect_uri": redirect, "response_type": "code", "scope": " ".join(requested_scopes), "state": state, "code_challenge": challenge, "code_challenge_method": "S256", "access_type": "offline", "prompt": "consent"})
        if not webbrowser.open(url):
            raise GoogleIOError("System browser could not be opened for Desktop OAuth")
        deadline = time.monotonic() + timeout_seconds
        while not answer and time.monotonic() < deadline:
            server.handle_request()
    if answer.get("error") or not answer.get("code"):
        raise GoogleIOError("Desktop OAuth was denied or timed out")
    body = urllib.parse.urlencode({"client_id": client["client_id"], "client_secret": client["client_secret"], "code": answer["code"], "code_verifier": verifier, "redirect_uri": redirect, "grant_type": "authorization_code"}).encode()
    result = _json(UrllibHTTP().request("POST", TOKEN_URL, headers={"Content-Type": "application/x-www-form-urlencoded"}, body=body))
    if not result.get("access_token") or not result.get("refresh_token"):
        raise GoogleIOError("Desktop OAuth did not return offline credentials")
    result["expires_at"] = time.time() + float(result.get("expires_in", 3600))
    _write_secret(config.token_file, result)
    return {"authorized": True, "mode": "live", "credentials_returned": False}


def _headers(message: dict[str, Any]) -> dict[str, str]:
    try:
        return {h["name"].lower(): str(make_header(decode_header(h.get("value", "")))) for h in message.get("payload", {}).get("headers", []) if h.get("name")}
    except (LookupError, UnicodeError, ValueError):
        raise VerificationError("Mail header encoding is invalid") from None


def _addresses(value: str) -> set[str]:
    return {address.lower() for _, address in getaddresses([value]) if address}


def _plain(payload: dict[str, Any]) -> str:
    texts = []
    if payload.get("mimeType") == "text/plain" and payload.get("body", {}).get("data"):
        try:
            encoded = payload["body"]["data"]
            texts.append(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)).decode("utf-8", errors="replace"))
        except (ValueError, TypeError):
            raise VerificationError("Mail text encoding is invalid") from None
    for part in payload.get("parts", []):
        texts.append(_plain(part))
    return "\n".join(texts)[:100_000]


def _instant(value: dict[str, str]) -> datetime:
    if set(value) - {"dateTime", "timeZone"} or not value.get("dateTime"):
        raise ScopeViolation("Only an explicit timed event is supported")
    try:
        instant = datetime.fromisoformat(value["dateTime"].replace("Z", "+00:00"))
    except (ValueError, TypeError):
        raise ScopeViolation("An RFC3339 event time with a UTC offset is required") from None
    if instant.tzinfo is None:
        raise ScopeViolation("Event times must include an explicit UTC offset")
    return instant.astimezone(timezone.utc)


class GoogleIO:
    def __init__(self, config: GoogleConfig, http: Any = None):
        config.validate()
        self.config = config
        self.mock = http is not None
        self.http = http if self.mock else UrllibHTTP()
        self.tokens = _Tokens(config)
        self._account_checked = False

    def status(self) -> dict[str, Any]:
        # Report presence only; never read credential values or expose identifiers.
        return {"mode": "mock" if self.mock else ("live" if self.config.live else "disabled"), "live_verified": False, "account_verified": bool(self._account_checked and not self.mock), "calendar_configured": bool(self.config.calendar_id), "mail_configured": bool(self.config.test_email and self.config.account_email), "drive_allowlist_count": len(self.config.drive_file_ids), "oauth_token_file_present": bool(self.config.token_file and self.config.token_file.is_file()), "connector_credentials_reused": False}

    def _call(self, method: str, url: str, *, payload: Any = None, extra_headers: Mapping[str, str] | None = None, raw: bool = False):
        if not self.mock and not self.config.live:
            raise LiveDisabled("Google live I/O is disabled; use explicit opt-in or an injected mock")
        if not self.mock and not self._account_checked and url != GMAIL + "profile":
            self._check_account()
        token = "mock-not-a-credential" if self.mock else self.tokens.access_token()
        headers = {"Authorization": "Bearer " + token, "Accept": "application/json"}
        headers.update(extra_headers or {})
        body = None
        if payload is not None:
            body = json.dumps(payload, ensure_ascii=False).encode()
            headers["Content-Type"] = "application/json; charset=utf-8"
        try:
            response = self.http.request(method, url, headers=headers, body=body)
        except GoogleIOError:
            raise
        except Exception:
            raise GoogleIOError("Google transport failed; request outcome may be unknown") from None
        if not 200 <= response.status < 300:
            raise HTTPFailure(response.status)
        if len(response.body) > MAX_BYTES:
            raise GoogleIOError("Google response exceeds the configured size limit")
        return response.body if raw else _json(response)

    def _calendar_url(self, event_id: str) -> str:
        _identifier(event_id)
        if not self.config.calendar_id or self.config.calendar_id == "primary":
            raise ScopeViolation("One explicit test calendar must be configured")
        return CALENDAR + urllib.parse.quote(self.config.calendar_id, safe="") + "/events/" + event_id

    def get_event(self, event_id: str) -> dict[str, Any]:
        event = self._call("GET", self._calendar_url(event_id))
        if event.get("id") != event_id:
            raise VerificationError("Calendar returned a different event identifier")
        return event

    def patch_event(self, event_id: str, *, etag: str, start: dict[str, str], end: dict[str, str]) -> dict[str, Any]:
        if not etag or any(c in etag for c in "\r\n"):
            raise ScopeViolation("A previously read event ETag is required")
        if _instant(end) <= _instant(start):
            raise ScopeViolation("Event end must be later than its start")
        before = self.get_event(event_id)
        if before.get("etag") != etag:
            raise VerificationError("Calendar event changed; read and review it again")
        if before.get("recurringEventId") or before.get("recurrence") or before.get("status") == "cancelled" or before.get("eventType", "default") != "default":
            raise ScopeViolation("Only a non-recurring active test event may be patched")
        allowed = {_email(v) for v in (self.config.test_email, self.config.account_email) if v}
        if any(a.get("email", "").lower() not in allowed for a in before.get("attendees", [])):
            raise ScopeViolation("Test event includes an unapproved attendee")
        result = self._call("PATCH", self._calendar_url(event_id) + "?sendUpdates=none", payload={"start": start, "end": end}, extra_headers={"If-Match": etag})
        if result.get("id") != event_id:
            raise VerificationError("Patch returned a different event; modification may have occurred")
        after = self.get_event(event_id)
        for key, requested in (("start", start), ("end", end)):
            actual = after.get(key, {})
            if _instant(actual) != _instant(requested) or (requested.get("timeZone") and actual.get("timeZone") != requested["timeZone"]):
                raise VerificationError("Calendar readback time mismatch; modification may have occurred")
        return {"mode": "mock" if self.mock else "live", "verified": True, "event_id": event_id, "before": before, "after": after}

    def read_evidence(self, file_id: str) -> dict[str, Any]:
        if file_id not in self.config.drive_file_ids:
            raise ScopeViolation("Drive file is outside the explicit evidence allowlist")
        _identifier(file_id)
        url = DRIVE + file_id
        metadata = self._call("GET", url + "?" + urllib.parse.urlencode({"fields": "id,name,mimeType,size,webViewLink,md5Checksum,sha256Checksum,capabilities(canDownload)"}))
        if metadata.get("id") != file_id or not metadata.get("capabilities", {}).get("canDownload"):
            raise VerificationError("Drive evidence identity or download permission could not be verified")
        mime = metadata.get("mimeType", "")
        exported = mime == "application/vnd.google-apps.document"
        if exported:
            data = self._call("GET", url + "/export?mimeType=text%2Fplain", raw=True)
        elif mime.startswith("text/") or mime == "application/json":
            if int(metadata.get("size", 0)) > MAX_BYTES:
                raise ScopeViolation("Evidence file exceeds the configured size limit")
            data = self._call("GET", url + "?alt=media", raw=True)
        else:
            raise ScopeViolation("This adapter reads text evidence and Google Docs only")
        digest = hashlib.sha256(data).hexdigest()
        checked = False
        if not exported:
            if metadata.get("size") is not None and int(metadata["size"]) != len(data):
                raise VerificationError("Drive evidence size mismatch")
            for field_name, actual in (("sha256Checksum", digest), ("md5Checksum", hashlib.md5(data).hexdigest())):
                if metadata.get(field_name):
                    if metadata[field_name].lower() != actual:
                        raise VerificationError("Drive evidence checksum mismatch")
                    checked = True
        try:
            text = data.decode("utf-8-sig")
        except UnicodeError:
            raise VerificationError("Evidence is not valid UTF-8 text") from None
        return {"mode": "mock" if self.mock else "live", "file_id": file_id, "name": metadata.get("name"), "source_url": metadata.get("webViewLink"), "mime_type": mime, "content_kind": "google-doc-text-export" if exported else "original-file-bytes", "byte_count": len(data), "sha256": digest, "provider_checksum_verified": checked, "text": text}

    def _db(self) -> sqlite3.Connection:
        if self.config.journal_file is None:
            raise GoogleIOError("A durable mail idempotency journal must be configured")
        self.config.journal_file.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.config.journal_file, timeout=5, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("CREATE TABLE IF NOT EXISTS mail_operations (operation_id TEXT NOT NULL, phase TEXT NOT NULL, payload_hash TEXT NOT NULL, subject TEXT NOT NULL, thread_id TEXT, message_id TEXT, rfc_id TEXT NOT NULL, status TEXT NOT NULL, PRIMARY KEY(operation_id, phase))")
        return db

    def _check_account(self) -> None:
        if not self.config.test_email or not self.config.account_email:
            raise ScopeViolation("Configure the test counterpart and expected OAuth mailbox")
        if not self._account_checked:
            profile = self._call("GET", GMAIL + "profile")
            if profile.get("emailAddress", "").lower() != _email(self.config.account_email):
                raise ScopeViolation("OAuth mailbox differs from the explicitly configured test account")
            self._account_checked = True

    def _message(self, message_id: str) -> dict[str, Any]:
        return self._call("GET", GMAIL + "messages/" + _identifier(message_id) + "?format=full")

    def _verify_message(self, message: dict[str, Any], row: Mapping[str, Any], thread_id: str | None = None) -> None:
        h = _headers(message)
        if (not message.get("id") or not message.get("threadId") or h.get("message-id") != row["rfc_id"] or h.get("subject") != row["subject"] or _addresses(h.get("from", "")) != {_email(self.config.account_email)} or _addresses(h.get("to", "")) != {_email(self.config.test_email)} or h.get("cc") or h.get("bcc")):
            raise VerificationError("Sent mail readback differs from the approved test message")
        if thread_id and message["threadId"] != thread_id:
            raise VerificationError("Sent mail is outside the original inquiry thread")

    def _recover(self, db: sqlite3.Connection, row: Mapping[str, Any]) -> dict[str, Any]:
        if row["status"] == "sent":
            message = self._message(row["message_id"])
            if message.get("id") != row["message_id"]:
                raise VerificationError("Gmail returned a different message identifier")
        else:
            query = urllib.parse.urlencode({"q": "in:sent rfc822msgid:" + row["rfc_id"], "maxResults": 2})
            search = self._call("GET", GMAIL + "messages?" + query)
            found = search.get("messages", [])
            if len(found) != 1 or search.get("nextPageToken"):
                raise UncertainDelivery("Delivery is unresolved; preserve this operation and do not resend")
            message = self._message(found[0]["id"])
        self._verify_message(message, row, row["thread_id"])
        db.execute("UPDATE mail_operations SET status='sent', thread_id=?, message_id=? WHERE operation_id=? AND phase=?", (message["threadId"], message["id"], row["operation_id"], row["phase"]))
        return {"mode": "mock" if self.mock else "live", "verified": True, "reused": True, "message_id": message["id"], "thread_id": message["threadId"]}

    def send_mail(self, operation_id: str, phase: str, subject: str, body: str, *, thread_id: str | None = None, reply_to_message_id: str | None = None) -> dict[str, Any]:
        if not self.mock and not self.config.live:
            raise LiveDisabled("Google live mail is disabled")
        _identifier(operation_id)
        if phase not in {"inquiry", "clarification", "confirmation"} or not subject or any(c in subject for c in "\r\n") or len(body) > 100_000:
            raise ScopeViolation("Only bounded inquiry/clarification/confirmation test messages are supported")
        self._check_account()
        digest = hashlib.sha256(json.dumps([_email(self.config.test_email), _email(self.config.account_email), subject, body], ensure_ascii=False).encode()).hexdigest()
        rfc_id = "<ax-office-" + hashlib.sha256((operation_id + ":" + phase + ":" + self.config.account_email).encode()).hexdigest() + "@ax-office.invalid>"
        db = self._db()
        try:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT * FROM mail_operations WHERE operation_id=? AND phase=?", (operation_id, phase)).fetchone()
            if existing:
                if existing["payload_hash"] != digest or (thread_id and thread_id != existing["thread_id"]):
                    raise IdempotencyConflict("An existing mail operation has different content or thread")
                db.commit()
                return self._recover(db, existing)
            parent = None
            if phase in {"clarification", "confirmation"}:
                inquiry = db.execute("SELECT * FROM mail_operations WHERE operation_id=? AND phase='inquiry' AND status='sent'", (operation_id,)).fetchone()
                if not inquiry or inquiry["subject"] != subject or (thread_id and thread_id != inquiry["thread_id"]):
                    raise ScopeViolation("A follow-up requires the original verified inquiry and matching subject/thread")
                thread_id = inquiry["thread_id"]
                parent = self._message(reply_to_message_id or inquiry["message_id"])
                if parent.get("threadId") != thread_id:
                    raise ScopeViolation("Reply parent is outside the inquiry thread")
                h = _headers(parent)
                if h.get("subject") not in {subject, "Re: " + subject} or not h.get("message-id") or not _addresses(h.get("from", "")) or not _addresses(h.get("from", "")).issubset({_email(self.config.test_email), _email(self.config.account_email)}):
                    raise ScopeViolation("Reply parent differs from the test conversation")
                participants = set().union(*(_addresses(h.get(key, "")) for key in ("from", "to", "cc", "bcc")))
                if not participants.issubset({_email(self.config.test_email), _email(self.config.account_email)}):
                    raise ScopeViolation("Reply parent includes an unapproved test participant")
            elif thread_id or reply_to_message_id:
                raise ScopeViolation("An initial inquiry starts its own test conversation")
            db.execute("INSERT INTO mail_operations VALUES (?,?,?,?,?,?,?,?)", (operation_id, phase, digest, subject, thread_id, None, rfc_id, "pending"))
            db.commit()  # Persist before any non-idempotent network request.
            row = {"operation_id": operation_id, "phase": phase, "rfc_id": rfc_id, "subject": subject}
            message = EmailMessage(policy=SMTP)
            message["From"] = _email(self.config.account_email)
            message["To"] = _email(self.config.test_email)
            message["Subject"] = subject
            message["Message-ID"] = rfc_id
            if parent:
                h = _headers(parent)
                ids = re.findall(r"<[^<>\s]{1,250}@[^<>\s]{1,250}>", h.get("references", "") + " " + h["message-id"])
                if not ids:
                    raise ScopeViolation("Reply parent has an invalid RFC Message-ID")
                message["In-Reply-To"] = ids[-1]
                references = list(dict.fromkeys(ids))[-20:]
                while len(" ".join(references)) > 8000:
                    references.pop(0)
                message["References"] = " ".join(references)
            message.set_content(body)
            payload = {"raw": base64.urlsafe_b64encode(message.as_bytes()).decode()}
            if thread_id:
                payload["threadId"] = thread_id
            try:
                sent = self._call("POST", GMAIL + "messages/send", payload=payload)
                sent_id = _identifier(sent.get("id", ""))
                actual = self._message(sent_id)
                if actual.get("id") != sent_id or actual.get("threadId") != sent.get("threadId"):
                    raise VerificationError("Send response and message readback differ")
                self._verify_message(actual, row, thread_id)
            except GoogleIOError:
                raise UncertainDelivery("Send outcome is unresolved; reconcile the same operation without resending") from None
            db.execute("UPDATE mail_operations SET status='sent', thread_id=?, message_id=? WHERE operation_id=? AND phase=?", (actual["threadId"], actual["id"], operation_id, phase))
            return {"mode": "mock" if self.mock else "live", "verified": True, "reused": False, "message_id": actual["id"], "thread_id": actual["threadId"]}
        finally:
            if db.in_transaction:
                db.rollback()
            db.close()

    def read_replies(self, thread_id: str) -> dict[str, Any]:
        if not self.mock and not self.config.live:
            raise LiveDisabled("Google live mail is disabled")
        _identifier(thread_id)
        db = self._db()
        try:
            rows = db.execute("SELECT * FROM mail_operations WHERE thread_id=? AND status='sent'", (thread_id,)).fetchall()
        finally:
            db.close()
        if not rows:
            raise ScopeViolation("Only a locally verified test inquiry thread may be read")
        self._check_account()
        thread = self._call("GET", GMAIL + "threads/" + thread_id + "?format=full")
        if thread.get("id") != thread_id:
            raise VerificationError("Gmail returned another thread")
        sent_ids = {row["message_id"] for row in rows}
        allowed = {_email(self.config.test_email), _email(self.config.account_email)}
        replies = []
        for message in thread.get("messages", []):
            h = _headers(message)
            participants = _addresses(h.get("from", "")) | _addresses(h.get("to", "")) | _addresses(h.get("cc", "")) | _addresses(h.get("bcc", ""))
            if not participants or not participants.issubset(allowed) or h.get("subject") not in {rows[0]["subject"], "Re: " + rows[0]["subject"]}:
                raise ScopeViolation("Thread contains a message outside the approved test conversation")
            if message.get("threadId") not in {None, thread_id}:
                raise VerificationError("Gmail message has a mismatched thread")
            if message.get("id") not in sent_ids and _addresses(h.get("from", "")) == {_email(self.config.test_email)}:
                replies.append({"message_id": message.get("id"), "thread_id": thread_id, "internal_date": message.get("internalDate"), "text": _plain(message.get("payload", {}))})
        return {"mode": "mock" if self.mock else "live", "thread_id": thread_id, "replies": replies}
