"""Local phone setup: current-user DPAPI, read-only number lookup, optional relay.

No account, number, payment, call or tunnel is created on import. Setup never
places calls. Secrets are absent from command arguments, readiness and errors.
Official references:
https://www.twilio.com/docs/phone-numbers/api/incomingphonenumber-resource
https://www.twilio.com/docs/usage/webhooks/getting-started-twilio-webhooks
https://developers.cloudflare.com/tunnel/get-started/quick-tunnels/
"""
from __future__ import annotations

import base64
import ctypes
from ctypes import wintypes
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import ssl
import subprocess
import threading
import urllib.error
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, ProxyHandler, Request, build_opener

from phone import E164, PhoneConfig, PhoneConfigurationError

FIELDS = ("TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_FROM_NUMBER",
          "TWILIO_TEST_TO_NUMBER", "PUBLIC_HTTPS_BASE_URL")
ROOT = Path(__file__).resolve().parent


class SetupError(Exception):
    """Safe to show in a local UI; never contains credentials or full numbers."""


def settings_path() -> Path:
    location = os.environ.get("LOCALAPPDATA")
    if not location:
        raise SetupError("Windows 사용자 저장 위치를 확인할 수 없습니다.")
    return Path(location) / "AXOffice" / "phone-settings.dpapi"


def _profile_path(path=None) -> Path:
    target = Path(path) if path is not None else settings_path()
    target = target.resolve()
    if target == ROOT or ROOT in target.parents:
        raise SetupError("인증 정보는 프로젝트 폴더 밖에 저장해야 합니다.")
    return target


class _Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_ubyte))]


def _dpapi(data: bytes, decrypt=False) -> bytes:
    if os.name != "nt":
        raise SetupError("이 설정 보관 기능은 Windows 사용자 계정 전용입니다.")
    buffer = ctypes.create_string_buffer(data)
    source = _Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
    result = _Blob()
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    if decrypt:
        function = crypt32.CryptUnprotectData
        function.argtypes = [ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.c_void_p,
                             ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_Blob)]
        description = None
    else:
        function = crypt32.CryptProtectData
        function.argtypes = [ctypes.POINTER(_Blob), wintypes.LPCWSTR, ctypes.c_void_p,
                             ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_Blob)]
        description = "AX Office phone setup"
    function.restype = wintypes.BOOL
    # UI forbidden; no machine-wide flag: only this Windows user's DPAPI context.
    if not function(ctypes.byref(source), description, None, None, None, 1, ctypes.byref(result)):
        raise SetupError("같은 Windows 사용자 계정에서 전화 설정을 저장하거나 열어 주세요.")
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        kernel32.LocalFree(result.data)


def _normalize(values) -> dict:
    if not isinstance(values, dict) or set(values) - set(FIELDS):
        raise SetupError("지원하지 않는 전화 설정 항목입니다.")
    clean = {}
    for key in FIELDS:
        value = values.get(key, "")
        if not isinstance(value, str) or len(value) > 1024:
            raise SetupError("전화 설정의 형식이 올바르지 않습니다.")
        clean[key] = value.strip()
    if not re.fullmatch(r"AC[0-9a-fA-F]{32}", clean["TWILIO_ACCOUNT_SID"]):
        raise SetupError("Account SID 형식을 확인하세요.")
    if not clean["TWILIO_AUTH_TOKEN"]:
        raise SetupError("Auth Token을 입력하세요.")
    if not E164.fullmatch(clean["TWILIO_TEST_TO_NUMBER"]):
        raise SetupError("테스트 수신 번호 하나를 +국가번호 형식으로 입력하세요.")
    if clean["TWILIO_FROM_NUMBER"] and not E164.fullmatch(clean["TWILIO_FROM_NUMBER"]):
        raise SetupError("발신 번호 하나를 +국가번호 형식으로 입력하세요.")
    if clean["TWILIO_FROM_NUMBER"] == clean["TWILIO_TEST_TO_NUMBER"]:
        raise SetupError("발신 번호와 테스트 수신 번호는 달라야 합니다.")
    # Missing From/public URL may be saved while provider/relay setup is pending.
    candidate = {**clean, "TWILIO_FROM_NUMBER": clean["TWILIO_FROM_NUMBER"] or "+12025550101",
                 "PUBLIC_HTTPS_BASE_URL": clean["PUBLIC_HTTPS_BASE_URL"] or "https://callback.example.com"}
    if not clean["TWILIO_FROM_NUMBER"] and candidate["TWILIO_FROM_NUMBER"] == clean["TWILIO_TEST_TO_NUMBER"]:
        candidate["TWILIO_FROM_NUMBER"] = "+12025550102"
    try:
        PhoneConfig.from_env(candidate).validate()
    except PhoneConfigurationError:
        raise SetupError("발신 번호 또는 공개 HTTPS 주소의 형식을 확인하세요.") from None
    clean["PUBLIC_HTTPS_BASE_URL"] = clean["PUBLIC_HTTPS_BASE_URL"].rstrip("/")
    return clean


def save_settings(values, *, consent_confirmed=False, path=None) -> dict:
    clean = _normalize(values)
    target = _profile_path(path)
    document = {"version": 1, "values": clean, "consent_confirmed": consent_confirmed is True,
                "saved_at": datetime.now(timezone.utc).isoformat()}
    sealed = _dpapi(json.dumps(document, ensure_ascii=False).encode("utf-8"))
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + "." + secrets.token_hex(8) + ".tmp")
    try:
        with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
            stream.write(sealed)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    return {"profile_saved": True, "windows_current_user_protection": True,
            "missing_fields": [key for key in FIELDS if not clean[key]],
            "recipient_consent_confirmed": consent_confirmed is True,
            "call_placed": False}


def read_saved_settings(path=None):
    target = _profile_path(path)
    if not target.exists():
        return None
    try:
        if target.stat().st_size > 65536:
            raise ValueError
        document = json.loads(_dpapi(target.read_bytes(), decrypt=True).decode("utf-8"))
        if document.get("version") != 1:
            raise ValueError
        return {"values": _normalize(document["values"]),
                "consent_confirmed": document.get("consent_confirmed") is True}
    except Exception:
        raise SetupError("저장한 전화 설정을 열 수 없습니다. 같은 Windows 계정의 연결 창에서 다시 저장하세요.") from None


def load_into_environment(*, override=True, env=None, path=None):
    """Hot-load only phone fields into the calling process; never Windows global env."""
    profile = read_saved_settings(path)
    if profile is None:
        return None
    env = os.environ if env is None else env
    values = profile["values"]
    enabled = profile["consent_confirmed"] and all(values[key] for key in FIELDS)
    for key, value in {**values, "AX_PHONE_ENABLED": "1" if enabled else "0"}.items():
        if override or key not in env:
            env[key] = value
    return readiness(env=env, path=path)


def readiness(*, env=None, path=None) -> dict:
    env = os.environ if env is None else env
    present = {key: bool(env.get(key, "").strip()) for key in FIELDS}
    configured = False
    if all(present.values()):
        try:
            PhoneConfig.from_env(env).validate()
            configured = True
        except PhoneConfigurationError:
            pass
    return {"profile_present": _profile_path(path).exists(), "fields_present": present,
            "missing_fields": [key for key, found in present.items() if not found],
            "configured": configured, "enabled": configured and env.get("AX_PHONE_ENABLED") == "1",
            "single_test_recipient_configured": present["TWILIO_TEST_TO_NUMBER"],
            "provider_account_verified": False, "call_placed": False}


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _get_json(request):
    context = ssl.create_default_context()
    try:
        import certifi
        context = ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        pass
    try:
        with build_opener(_NoRedirect(), HTTPSHandler(context=context)).open(request, timeout=12) as response:
            body = response.read(1024 * 1024 + 1)
            if len(body) > 1024 * 1024:
                raise ValueError
            return json.loads(body.decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise SetupError("계정 번호 조회가 거절되었습니다. HTTP " + str(exc.code)) from None
    except Exception:
        raise SetupError("Twilio 번호 조회 연결을 확인하지 못했습니다. 인증값은 표시하지 않았습니다.") from None


def owned_voice_numbers(account_sid, auth_token, *, transport=None) -> list[str]:
    """Read already-owned numbers only. Never query purchase inventory or POST."""
    if not isinstance(account_sid, str) or not re.fullmatch(r"AC[0-9a-fA-F]{32}", account_sid):
        raise SetupError("Account SID 형식을 확인하세요.")
    if not isinstance(auth_token, str) or not auth_token or len(auth_token) > 1024:
        raise SetupError("Auth Token을 입력하세요.")
    get = transport or _get_json
    prefix = "/2010-04-01/Accounts/" + account_sid + "/IncomingPhoneNumbers.json"
    path, numbers = prefix + "?PageSize=100", set()
    credential = base64.b64encode((account_sid + ":" + auth_token).encode()).decode()
    for _ in range(10):
        request = Request("https://api.twilio.com" + path, method="GET",
                          headers={"Authorization": "Basic " + credential, "Accept": "application/json"})
        try:
            result = get(request)
            for number in result.get("incoming_phone_numbers", []):
                capabilities = number.get("capabilities", {})
                phone = number.get("phone_number", "")
                if capabilities.get("voice", capabilities.get("Voice", False)) is True and E164.fullmatch(phone):
                    numbers.add(phone)
            next_path = result.get("next_page_uri")
            if not next_path:
                return sorted(numbers)
            # Credentials can only be sent to the same account's exact resource.
            parsed = urlsplit(next_path)
            if parsed.scheme or parsed.netloc or parsed.path != prefix or parsed.fragment:
                raise ValueError
            path = next_path
        except SetupError:
            raise
        except Exception:
            raise SetupError("계정 번호 목록의 형식을 확인하지 못했습니다.") from None
    raise SetupError("번호가 많아 자동 선택을 완료하지 못했습니다. 콘솔에서 기존 발신 번호를 확인하세요.")


def loopback_port(value) -> int:
    if not re.fullmatch(r'[0-9]{1,5}', str(value)) or not 1 <= int(value) <= 65535:
        raise ValueError('로컬 TCP 포트 번호를 1~65535로 지정하세요.')
    return int(value)


_callback_open = build_opener(ProxyHandler({}), _NoRedirect()).open


def callback_listener_ready(port=None) -> bool:
    try:
        port = loopback_port(os.getenv('AX_CALLBACK_PORT', '8766') if port is None else port)
        with _callback_open(f"http://127.0.0.1:{port}/phone/readiness", timeout=2) as response:
            body = json.loads(response.read(4096))
        legacy_default = port == 8766 and 'instance' not in body
        same_project = body.get('instance') == hashlib.sha256(str(ROOT).encode()).hexdigest()
        return body.get("app") == "AX Office" and body.get("callback_only") is True and (same_project or legacy_default)
    except Exception:
        return False


class PhoneTunnel:
    """Only an already-installed cloudflared, only the loopback callback listener."""
    def __init__(self):
        self.port = loopback_port(os.getenv('AX_CALLBACK_PORT', '8766'))
        self.executable = shutil.which("cloudflared")
        if not self.executable and os.environ.get("LOCALAPPDATA"):
            installed = (Path(os.environ["LOCALAPPDATA"]) / "Microsoft" / "WinGet" / "Packages" /
                         "Cloudflare.cloudflared_Microsoft.Winget.Source_8wekyb3d8bbwe" / "cloudflared.exe")
            try:
                if installed.is_file():
                    self.executable = str(installed)
            except OSError:
                # Restricted Codex sandbox may not access LG's WinGet package.
                # The normal LG GUI can; do not weaken ACLs or install a copy.
                pass
        self.process = None
        self.url = None
        self._ready = threading.Event()
        self._lock = threading.Lock()

    def start(self, values, *, consent_confirmed=False):
        clean = _normalize(values)
        if consent_confirmed is not True or not clean["TWILIO_FROM_NUMBER"]:
            raise SetupError("동의한 테스트 수신 번호와 기존 발신 번호를 먼저 지정하세요.")
        return self.start_callback_only()

    def start_callback_only(self):
        if not self.executable:
            raise SetupError("기존에 설치한 cloudflared가 없습니다. 공개 HTTPS 주소를 직접 입력할 수 있습니다.")
        if not callback_listener_ready(self.port):
            raise SetupError("AX Office의 전용 전화 콜백 리스너를 먼저 준비하세요.")
        with self._lock:
            if self.process and self.process.poll() is None:
                if self.url:
                    return self.url
                raise SetupError("임시 연결을 준비하고 있습니다. 잠시 기다려 주세요.")
            ready = self._ready = threading.Event()
            self.url = None
            process = self.process = subprocess.Popen(
                [self.executable, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{self.port}"],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        def capture():
            try:
                for line in process.stdout:
                    if self.process is not process:
                        break
                    match = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com\b", line)
                    if match and not self.url:
                        self.url = match.group(0)
                        ready.set()
                    # Continue draining child output without storing or logging it.
            except (OSError, ValueError):
                pass
            finally:
                ready.set()
        threading.Thread(target=capture, daemon=True).start()
        if not ready.wait(25) or not self.url or process.poll() is not None:
            self.stop()
            raise SetupError("임시 HTTPS 연결을 준비하지 못했습니다. 이 도우미의 연결 시도는 종료했습니다.")
        return self.url

    def stop(self):
        # This instance's own child only; never locate or stop another process.
        with self._lock:
            process, self.process = self.process, None
            self._ready.set()
        if process is not None:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=3)
            if process.stdout:
                process.stdout.close()
        self.url = None


if __name__ == "__main__":
    # Intentionally no --dial mode and no secret-valued command-line arguments.
    try:
        load_into_environment()
        print(json.dumps(readiness(), ensure_ascii=False))
    except SetupError as exc:
        print(json.dumps({"configured": False, "error": str(exc)}, ensure_ascii=False))
