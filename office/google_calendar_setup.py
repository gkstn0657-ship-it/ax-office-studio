"""Explicit one-time native Desktop OAuth setup for calendar.events only.

Import/discovery never launches a browser or imports arbitrary credentials.
Only a user-selected Desktop OAuth app JSON can start authorization. Generation
files and refresh tokens remain outside the project in LocalAppData; a small
completed-consent profile atomically selects the credential pair.
"""
from __future__ import annotations
import json
import os
from pathlib import Path
import re
import secrets

from google_io import GoogleConfig, GoogleIOError, authorize_desktop

CALENDAR_SCOPE = 'https://www.googleapis.com/auth/calendar.events'
PROFILE_MARKER = 'AXOFFICE_GOOGLE_CALENDAR_DESKTOP_V1'
ROOT = Path(__file__).resolve().parent


def settings_root(local_appdata=None):
    value = local_appdata if local_appdata is not None else os.environ.get('LOCALAPPDATA')
    if not value or not Path(value).is_absolute():
        raise GoogleIOError('Windows LocalAppData 위치를 확인할 수 없습니다.')
    return Path(value).resolve() / 'AXOffice' / 'google-calendar'


def discover_calendar_authorization(workspace_root=ROOT, *, local_appdata=None):
    """Read only our completed opt-in profile; never scan for credential files."""
    try:
        root = settings_root(local_appdata)
        workspace = Path(workspace_root).resolve()
        if root.resolve().is_relative_to(workspace):
            return None
        profile_file = root / 'profile.json'
        if not profile_file.is_file() or profile_file.stat().st_size > 4096:
            return None
        profile = json.loads(profile_file.read_text(encoding='utf-8-sig'))
        generation = profile.get('generation', '')
        if (profile.get('marker') != PROFILE_MARKER or profile.get('consent_completed') is not True
                or profile.get('scopes') != [CALENDAR_SCOPE] or not isinstance(generation, str)
                or not re.fullmatch(r'[0-9a-f]{24}', generation)):
            return None
        folder = root / 'authorizations' / generation
        client, token = folder / 'desktop-client.json', folder / 'token.json'
        # Reject a redirected/symlinked profile generation; fixed known paths
        # are the only credentials eligible for automatic reuse.
        if (folder.resolve().is_relative_to(workspace) or not folder.resolve().is_relative_to(root.resolve())
                or folder.resolve().parent != (root / 'authorizations').resolve()
                or any(not p.is_file() or p.resolve().parent != folder.resolve() for p in (client, token))):
            return None
        return {'enabled': True, 'source': 'desktop_consent_profile',
                'token_file': token, 'oauth_client_file': client, 'scopes': (CALENDAR_SCOPE,)}
    except (OSError, ValueError, TypeError, AttributeError, GoogleIOError):
        return None


def connect_calendar(client_file, *, workspace_root=ROOT, local_appdata=None, authorize=None):
    """Authorize only after the user explicitly supplies an app JSON path.

    The optional authorize callback is for offline tests. Its default is the
    existing Desktop OAuth + PKCE loopback implementation. It creates no event.
    """
    if not client_file:
        raise GoogleIOError('Google Cloud 데스크톱 앱 OAuth JSON 파일을 선택해 주세요.')
    selected = Path(client_file).expanduser().resolve()
    try:
        if not selected.is_file() or selected.stat().st_size > 32768:
            raise ValueError
        client = json.loads(selected.read_text(encoding='utf-8-sig'))
        installed = client.get('installed')
        if not isinstance(installed, dict) or not installed.get('client_id') or not installed.get('client_secret'):
            raise ValueError
    except (OSError, ValueError, TypeError, AttributeError):
        raise GoogleIOError('Google Cloud에서 받은 데스크톱 앱 OAuth 클라이언트 JSON을 선택해 주세요.') from None
    root = settings_root(local_appdata)
    workspace = Path(workspace_root).resolve()
    if root.resolve().is_relative_to(workspace):
        raise GoogleIOError('OAuth 연결 정보는 프로젝트 밖의 LocalAppData에 저장해야 합니다.')
    generation = secrets.token_hex(12)
    folder = root / 'authorizations' / generation
    folder.mkdir(parents=True, exist_ok=False)
    client_target, token_target = folder / 'desktop-client.json', folder / 'token.json'
    profile_temp = root / ('profile-' + generation + '.tmp')
    committed = False
    try:
        if folder.resolve().is_relative_to(workspace) or not folder.resolve().is_relative_to(root.resolve()):
            raise GoogleIOError('연결 정보 저장 위치가 LocalAppData 밖으로 연결되어 있습니다.')
        cfg = GoogleConfig(workspace_root=workspace, live=True,
            calendar_id='phone-calendar-desktop-setup', token_file=token_target,
            oauth_client_file=client_target)
        cfg.validate()  # Validate resolved destinations before copying any secret.
        with client_target.open('x', encoding='utf-8') as stream:
            os.chmod(client_target, 0o600)
            json.dump({'installed': installed}, stream)
        result = (authorize or authorize_desktop)(cfg, scopes=(CALENDAR_SCOPE,))
        if not isinstance(result, dict) or result.get('authorized') is not True or not token_target.is_file():
            raise GoogleIOError('Google 캘린더 승인이 완료되지 않았습니다.')
        # Google's response may omit scope when it is identical to the request.
        # Reject a supplied broad grant rather than automatically reusing it.
        token = json.loads(token_target.read_text(encoding='utf-8-sig'))
        granted = token.get('scope')
        if granted is not None and set(str(granted).split()) != {CALENDAR_SCOPE}:
            raise GoogleIOError('캘린더 일정 권한으로만 새 승인을 진행해 주세요.')
        if not (token.get('access_token') or token.get('token')) or not token.get('refresh_token'):
            raise GoogleIOError('지속적으로 사용할 캘린더 OAuth 승인이 완료되지 않았습니다.')
        os.chmod(token_target, 0o600)
        profile = {'marker': PROFILE_MARKER, 'generation': generation,
                   'consent_completed': True, 'scopes': [CALENDAR_SCOPE]}
        profile_temp.write_text(json.dumps(profile, indent=2), encoding='utf-8')
        os.replace(profile_temp, root / 'profile.json')
        committed = True
        return {'authorized': True, 'scope': 'calendar.events', 'source': 'desktop_consent_profile',
                'credentials_returned': False, 'event_created': False}
    except GoogleIOError:
        raise
    except Exception:
        raise GoogleIOError('Google 캘린더 연결을 완료하지 못했습니다. 선택한 앱과 승인 상태를 확인해 주세요.') from None
    finally:
        profile_temp.unlink(missing_ok=True)
        if not committed:
            # This attempt owns only these two fixed files. Never recursively
            # remove a directory or alter an earlier completed generation.
            for owned in (client_target, token_target):
                if owned.parent.resolve() == folder.resolve():
                    owned.unlink(missing_ok=True)
            try:
                folder.rmdir()
            except OSError:
                pass


def main():
    import tkinter as tk
    from tkinter import filedialog, messagebox
    window = tk.Tk()
    window.withdraw()
    try:
        selected = filedialog.askopenfilename(parent=window, title='Google 일정 연결: 데스크톱 OAuth 앱 선택',
            filetypes=[('Google Desktop OAuth JSON', '*.json')])
        if not selected:
            return 0
        connect_calendar(selected)
        messagebox.showinfo('Google 일정 연결', '캘린더 연결을 완료했습니다. AX Office에서 실제 통화 결과를 확인하고 별도로 승인하면 일정에 반영합니다.', parent=window)
        return 0
    except Exception as error:
        message = str(error) if isinstance(error, GoogleIOError) and re.search('[가-힣]', str(error)) else '캘린더 연결을 완료하지 못했습니다. 선택한 데스크톱 앱과 Google 승인 상태를 확인해 주세요.'
        messagebox.showerror('Google 일정 연결', message, parent=window)
        return 1
    finally:
        window.destroy()


if __name__ == '__main__':
    raise SystemExit(main())
