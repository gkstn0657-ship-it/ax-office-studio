"""Calendar bridge for an approved, persisted, real signed phone result only.

The connector mode is a durable handoff, not an executed Calendar write. No
Google/phone operation occurs on import, construction, status(), or local chat.
Private refs and minimal outbox evidence live under the git-ignored data folder.
"""
from __future__ import annotations
from contextlib import closing
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import threading
import time
from urllib.parse import quote

from google_io import CALENDAR, GoogleConfig, GoogleIO, HTTPFailure

TITLE = '[AX 전화 연동 검증] 루멘 미니 가상 촬영'
MARKER = 'AX-OFFICE-PHONE-VERIFY-v1'
KST = timezone(timedelta(hours=9))


class PhoneCalendarError(ValueError):
    pass


def instant(value):
    try:
        tick = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        if tick.tzinfo is None:
            raise ValueError
        return tick.astimezone(KST)
    except (TypeError, ValueError):
        raise PhoneCalendarError('시간대가 포함된 일정 시각을 확인하세요.') from None


class _BoundCalendarGoogle(GoogleIO):
    """Reuse token refresh, If-Match and readback without Gmail/Drive scopes.

    This separate bridge permits primary ONLY for the explicitly bound synthetic
    event. Legacy GoogleIO's primary-calendar restriction remains unchanged.
    OAuth is supplied as a user-approved calendar.events token outside workspace;
    no Gmail profile lookup or all-service authorization flow is invoked.
    """
    def __init__(self, root, bind, settings=None):
        self.bound_id = bind['event_id']
        self.bound_calendar = bind['calendar_id']
        settings = settings or {'token_file': os.environ.get('AX_PHONE_CALENDAR_TOKEN_FILE'),
                               'oauth_client_file': os.environ.get('AX_PHONE_CALENDAR_OAUTH_CLIENT_FILE')}
        cfg = GoogleConfig(workspace_root=root, live=True, calendar_id='phone-bound-event',
            token_file=Path(settings['token_file']).expanduser(),
            oauth_client_file=Path(settings['oauth_client_file']).expanduser()
                if settings.get('oauth_client_file') else None)
        super().__init__(cfg)
        self._account_checked = True  # No Gmail scope: token + bound event are the authority.

    def _calendar_url(self, event_id):
        if event_id != self.bound_id or not re.fullmatch(r'[A-Za-z0-9_-]{1,256}', event_id):
            raise PhoneCalendarError('지정한 가상 일정만 갱신할 수 있습니다.')
        return CALENDAR + quote(self.bound_calendar, safe='') + '/events/' + event_id

    def create_event(self, event_id, *, start, end):
        self._calendar_url(event_id)  # Enforce the single deterministic ID.
        return self._call('POST', CALENDAR + quote(self.bound_calendar, safe='') + '/events?sendUpdates=none',
            payload={'id': event_id, 'summary': TITLE, 'description': MARKER,
                'start': start, 'end': end, 'attendees': [], 'reminders': {'useDefault': False, 'overrides': []},
                'visibility': 'private', 'transparency': 'transparent', 'guestsCanModify': False})


class PhoneCalendar:
    def __init__(self, data, google=None, verify_business_call=None):
        self.data = Path(data).resolve()
        self.bind_path = self.data / 'phone-calendar-bind.json'
        self.db_path = self.data / 'phone-calendar.sqlite3'
        self.outbox_path = self.data / 'phone-calendar-outbox.json'
        self.google = google  # Tests may inject an in-memory Google adapter.
        # Server-owned provider verifier, never selected by a browser payload.
        self.verify_business_call = verify_business_call
        self.lock = threading.RLock()

    def _bind(self):
        if not self.bind_path.exists() and self._runtime_settings().get('enabled'):
            return {'calendar_id':'primary', 'marker':MARKER, 'connector_enabled':True}
        try:
            value = json.loads(self.bind_path.read_text(encoding='utf-8-sig'))
            if not isinstance(value, dict) or value.get('calendar_id') != 'primary' or value.get('marker') != MARKER or value.get('connector_enabled') is not True:
                return None
            if value.get('event_id') and not re.fullmatch(r'[A-Za-z0-9_-]{1,256}', value['event_id']):
                return None
            return value
        except (OSError, ValueError, TypeError):
            return None

    def _rows(self):
        if not self.db_path.is_file():
            return []
        with closing(sqlite3.connect(self.db_path)) as db:
            db.row_factory = sqlite3.Row
            return [dict(r) for r in db.execute('SELECT * FROM phone_calendar_operations ORDER BY updated_at')]

    def _runtime_settings(self):
        names = ('AX_PHONE_CALENDAR_LIVE', 'AX_PHONE_CALENDAR_TOKEN_FILE', 'AX_PHONE_CALENDAR_OAUTH_CLIENT_FILE')
        if any(name in os.environ for name in names):
            # An explicit disabled/incomplete environment configuration must
            # not silently switch to another account's stored credentials.
            return {'enabled': os.getenv('AX_PHONE_CALENDAR_LIVE') == '1' and bool(os.getenv('AX_PHONE_CALENDAR_TOKEN_FILE')),
                    'source': 'explicit_environment', 'token_file': os.getenv('AX_PHONE_CALENDAR_TOKEN_FILE'),
                    'oauth_client_file': os.getenv('AX_PHONE_CALENDAR_OAUTH_CLIENT_FILE')}
        from google_calendar_setup import discover_calendar_authorization
        return discover_calendar_authorization(self.data.parent) or {'enabled': False, 'source': None}

    def status(self):
        bind = self._bind()
        rows = self._rows()
        settings = self._runtime_settings()
        runtime = bool(bind and settings.get('enabled'))
        return {'ready': bool(bind), 'status': rows[-1]['status'] if rows else ('awaiting_real_call_approval' if bind else 'not_configured'),
                'mode': 'desktop_oauth_bound_event' if runtime else 'codex_connector_after_approval',
                'oauth_source': settings.get('source'),
                'external_calendar_verified': bool(rows and rows[-1]['status'] == 'verified'),
                'write_requires_approved_real_call': True}

    def _validate(self, approved, call):
        if not isinstance(approved, dict) or approved.get('status') != 'approved' or not isinstance(call, dict):
            raise PhoneCalendarError('담당자가 승인한 실제 통화 변경안이 필요합니다.')
        command_id = approved.get('id') or approved.get('command_id')
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', str(command_id)):
            raise PhoneCalendarError('실제 통화와 승인 식별자를 확인하세요.')
        proposal = approved.get('proposal', {})
        ref = proposal.get('order_ref')
        if ref not in ('AX-PO-1128', 'AX-LUMENFILM01'):
            raise PhoneCalendarError('지정한 발주서의 통화만 반영할 수 있습니다.')
        phone_db = self.data / 'phone.sqlite3'
        ledger_db = self.data / (ref + '.sqlite3')
        provider = call.get('provider', 'twilio')
        if provider not in ('twilio', 'vonage'):
            raise PhoneCalendarError('검증된 실제 전화 제공자 결과만 반영합니다.')
        if not ledger_db.is_file() or (provider == 'twilio' and not phone_db.is_file()):
            raise PhoneCalendarError('실제 통화 원장과 승인 원장이 필요합니다. 연습 결과는 반영하지 않습니다.')
        try:
            if provider == 'vonage':
                sid, call_proof = self._validate_business_call(call, proposal)
            else:
                sid = call.get('call_sid', '')
                if not isinstance(sid, str) or not re.fullmatch(r'CA[0-9a-fA-F]{32}', sid):
                    raise PhoneCalendarError('실제 통화 식별자를 확인하세요.')
                with closing(sqlite3.connect(phone_db.as_uri() + '?mode=ro', uri=True)) as db:
                    db.row_factory = sqlite3.Row
                    row = db.execute('SELECT * FROM phone_calls WHERE call_sid=?', (sid,)).fetchone()
                    if not row or row['stage'] != 'confirmed' or row['dispatch_status'] != 'submitted' or row['context_id'].startswith('practice:'):
                        raise PhoneCalendarError('서명 검증을 거친 확정된 실제 통화만 반영합니다.')
                    proof = db.execute("SELECT event_key FROM phone_webhooks WHERE context_id=? AND response LIKE '%확인한 일정 후보를 기록했습니다%'", (row['context_id'],)).fetchone()
                    if not proof or instant(row['proposal']) != instant(call.get('proposed_at')) or instant(row['proposal']) != instant(proposal.get('proposed_at')) or row['confirmed_text'] != call.get('confirmed_text'):
                        raise PhoneCalendarError('통화에서 확인한 시각과 승인한 시각이 일치하지 않습니다.')
                    call_proof = hashlib.sha256((sid + proof[0]).encode()).hexdigest()
            with closing(sqlite3.connect(ledger_db.as_uri() + '?mode=ro', uri=True)) as db:
                db.row_factory = sqlite3.Row
                request = db.execute("SELECT result FROM requests WHERE id=? AND action='propose'", ('call-' + sid,)).fetchone()
                saved = db.execute('SELECT status,payload FROM commands WHERE id=?', (command_id,)).fetchone()
                if not request or not saved or saved['status'] != 'approved' or json.loads(request['result']).get('command_id') != command_id or json.loads(saved['payload']).get('proposal') != proposal:
                    raise PhoneCalendarError('이 실제 통화로 생성된 승인 원본을 확인할 수 없습니다.')
        except (sqlite3.Error, KeyError, TypeError, json.JSONDecodeError):
            raise PhoneCalendarError('통화 및 승인 원장의 대응 증거를 확인할 수 없습니다.') from None
        return str(command_id), proposal, call_proof

    def _validate_business_call(self, call, proposal):
        call_id, task_id = call.get('call_id'), call.get('task_id')
        if (not isinstance(call_id, str) or not re.fullmatch(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}', call_id)
                or not isinstance(task_id, str) or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,160}', task_id)
                or task_id.startswith('practice:') or not callable(self.verify_business_call)):
            raise PhoneCalendarError('서버에 연결한 업무 통화 검증기와 실제 통화 식별자가 필요합니다.')
        try:
            trusted = self.verify_business_call(call_id, task_id)
        except Exception:
            raise PhoneCalendarError('업무 전화 제공자의 서명 확정 원장을 검증하지 못했습니다.') from None
        supplied = call.get('proof')
        if (not isinstance(trusted, dict) or not isinstance(supplied, dict) or supplied != trusted
                or trusted.get('provider') != 'vonage' or trusted.get('call_id') != call_id or trusted.get('task_id') != task_id
                or trusted.get('signature_verified') is not True or trusted.get('live_dispatch') is not True
                or trusted.get('source') != 'signed_vonage_input_webhook'):
            raise PhoneCalendarError('실제 업무 전화의 서명·업무·통화 증거가 일치하지 않습니다.')
        digest = trusted.get('proof_sha256', '')
        if not isinstance(digest, str) or not re.fullmatch(r'[0-9a-f]{64}', digest):
            raise PhoneCalendarError('업무 통화 확정 증거 해시가 필요합니다.')
        expected = {'provider': 'vonage', 'call_id': call_id, 'task_id': task_id, 'proof_sha256': digest}
        attached = proposal.get('business_call')
        if not isinstance(attached, dict) or any(attached.get(key) != value for key, value in expected.items()):
            raise PhoneCalendarError('승인 변경안에 연결된 업무 통화 증거가 일치하지 않습니다.')
        proof_time = instant(trusted.get('proposed_at'))
        expected_text = proof_time.strftime('%Y-%m-%d %H:%M') + ' KST'
        if (instant(call.get('proposed_at')) != proof_time or instant(proposal.get('proposed_at')) != proof_time
                or call.get('confirmed_text') != expected_text
                or ('confirmed_text' in trusted and trusted['confirmed_text'] != expected_text)
                or ('business_call' in trusted and trusted['business_call'] is not True)
                or ('parsed_text' in proposal and proposal['parsed_text'] != expected_text)):
            raise PhoneCalendarError('서명된 업무 통화의 확인 문구·시각과 승인 원본이 다릅니다.')
        for key in ('task_id', 'proof_sha256'):
            if key in proposal and proposal[key] != expected[key]:
                raise PhoneCalendarError('승인 원본의 업무 통화 식별자가 일치하지 않습니다.')
        # Only a digest reaches the calendar outbox. No UUID, destination,
        # transcript, JWT, JTI or raw provider proof is copied there.
        return call_id, hashlib.sha256(('vonage:' + call_id + ':' + task_id + ':' + digest).encode()).hexdigest()

    def _save(self, operation, status):
        self.data.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.db_path)) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS phone_calendar_operations(operation_id TEXT PRIMARY KEY,fingerprint TEXT NOT NULL,status TEXT NOT NULL,payload TEXT NOT NULL,updated_at REAL NOT NULL)')
            db.execute('BEGIN IMMEDIATE')
            fingerprint = operation['fingerprint']
            row = db.execute('SELECT fingerprint,status,payload FROM phone_calendar_operations WHERE operation_id=?', (operation['operation_id'],)).fetchone()
            if row and row[0] != fingerprint:
                raise PhoneCalendarError('동일 승인에 다른 일정 반영 내용을 재사용할 수 없습니다.')
            if row and row[1] in ('verified', 'connector_dispatched') and status != 'verified':
                if status == 'awaiting_connector':
                    return json.loads(row[2])
                raise PhoneCalendarError('이 승인은 이미 Google 반영 단계에 있습니다. 기존 요청을 재조회하세요.')
            operation = {**operation, 'status': status}
            db.execute('INSERT OR REPLACE INTO phone_calendar_operations VALUES(?,?,?,?,?)', (operation['operation_id'], fingerprint, status, json.dumps(operation, ensure_ascii=False), time.time()))
        self._export_operations()
        return operation

    def _export_operations(self):
        # This readable outbox contains no phone number, SID, transcript, OAuth
        # credential or account email. The SQLite ledger remains authoritative.
        exported = {'format': 1, 'operations': [json.loads(r['payload']) for r in self._rows()]}
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=self.data, delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(exported, stream, ensure_ascii=False, indent=2)
        try:
            os.replace(temporary, self.outbox_path)
        finally:
            temporary.unlink(missing_ok=True)

    @staticmethod
    def _connector_event(event):
        event = dict(event)
        event['id'] = event.get('id') or event.get('event_id') or ''
        event['summary'] = event.get('summary') or event.get('title', '')
        for field in ('start', 'end'):
            value = event.get(field) or event.get(field+'_time')
            if isinstance(value, str):
                event[field] = {'dateTime': value}
        return event

    def claim_connector(self, operation_id, before=None):
        """Reserve one connector write for a signed, approved outbox operation.

        Returned arguments are consumed only by the connected Codex tool. It
        has no client-selected event ID or If-Match argument. After a lost
        response callers recover using the unique marker or the bound event ID.
        """
        if not self.db_path.is_file() or not self._bind():
            raise PhoneCalendarError('승인된 실제 통화의 캘린더 반영 요청이 없습니다.')
        with closing(sqlite3.connect(self.db_path,timeout=10)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT status,payload FROM phone_calendar_operations WHERE operation_id=?',(operation_id,)).fetchone()
            if not row:
                raise PhoneCalendarError('승인 원장에서 이 통화의 캘린더 요청을 찾을 수 없습니다.')
            status, op = row[0], json.loads(row[1])
            if status == 'verified':
                return {'action':'verified', 'event_id':op['event_id']}
            if status not in ('awaiting_connector','connector_dispatched') or op['mode'] != 'codex_connector_after_approval':
                raise PhoneCalendarError('콘솔에 표시된 Google 연결 방식과 승인 상태를 확인하세요.')
            bind = self._bind()
            event_id = op.get('event_id') or bind.get('event_id')
            marker = 'AXR'+op['fingerprint']
            recovery = {'action':'read_existing' if event_id else 'search_existing', 'calendar_id':'primary',
                'event_id':event_id, 'query':marker, 'start':op['start']['dateTime'], 'end':op['end']['dateTime']}
            if status == 'connector_dispatched':
                return recovery
            in_process = db.execute("SELECT 1 FROM phone_calendar_operations WHERE status='connector_dispatched' AND operation_id<>?",(operation_id,)).fetchone()
            if in_process:
                raise PhoneCalendarError('앞서 접수된 캘린더 요청을 재조회한 뒤 이 변경안을 반영하세요.')
            dates = {'calendar_id':'primary','start_time':op['start']['dateTime'],
                'end_time':op['end']['dateTime'],'timezone_str':'Asia/Seoul','notify':False}
            if event_id:
                if before is None:
                    return {'action':'read_before_update','calendar_id':'primary','event_id':event_id}
                event = self._connector_event(before)
                self._verify_marker(event)
                if event['id'] != event_id or bind.get('event_id') != event_id:
                    raise PhoneCalendarError('확인한 일정과 앱에 연결된 일정 ID가 다릅니다.')
                if self._matches(event,op):
                    return {**recovery,'action':'read_existing'}
                if (not self._matches(event,bind) or (event.get('etag') and bind.get('etag') and event['etag'] != bind['etag'])):
                    raise PhoneCalendarError('연결 후 Google 일정이 변경되었습니다. 최신 원본을 검토하세요.')
                action, args = 'update_once', {**dates,'event_id':event_id}
            else:
                if before is not None:
                    raise PhoneCalendarError('새 승인에 다른 일정의 원본을 연결할 수 없습니다.')
                action, args = 'create_once', {**dates,'title':op['title'],'description':MARKER+'\n'+marker,
                    'attendees':[],'reminders':{'use_default':False,'overrides':[]},
                    'visibility':'private','transparency':'transparent','guests_can_modify':False}
            op.update(status='connector_dispatched', event_id=event_id, connector_marker=marker)
            db.execute('UPDATE phone_calendar_operations SET status=?,payload=?,updated_at=? WHERE operation_id=?',
                (op['status'],json.dumps(op,ensure_ascii=False),time.time(),operation_id))
        self._export_operations()
        return {'action':action,'args':args,'recovery':recovery}

    @staticmethod
    def _result(operation):
        return {'status': operation['status'], 'operation_id': operation['operation_id'],
                'mode': operation.get('mode', 'codex_connector_after_approval'),
                'external_calendar_verified': operation['status'] == 'verified'}

    def apply(self, approved, call):
        with self.lock:
            bind = self._bind()
            if not bind:
                raise PhoneCalendarError('Google 전화 연동용 가상 일정 연결 설정을 확인하세요.')
            command_id, proposal, call_proof = self._validate(approved, call)
            runtime_settings = self._runtime_settings()
            start = instant(proposal['proposed_at'])
            duration = instant(bind['end']['dateTime']) - instant(bind['start']['dateTime']) if bind.get('start') and bind.get('end') else timedelta(hours=1)
            if not timedelta(minutes=1) <= duration <= timedelta(hours=8):
                raise PhoneCalendarError('가상 일정의 원본 길이를 확인하세요.')
            operation = {'operation_id': command_id, 'kind': 'approved_signed_phone_calendar', 'calendar_id': 'primary', 'marker': MARKER,
                'event_id': bind.get('event_id'), 'original_etag': bind.get('etag'), 'title': TITLE,
                'start': {'dateTime': start.isoformat(), 'timeZone': 'Asia/Seoul'},
                'end': {'dateTime': (start + duration).isoformat(), 'timeZone': 'Asia/Seoul'}, 'call_proof_sha256': call_proof,
                'attendees': [], 'notify': False, 'reminders': {'use_default': False, 'overrides': []}, 'mode': 'codex_connector_after_approval'}
            # Binding an event later must not change this command's fingerprint.
            fingerprint = hashlib.sha256(json.dumps([command_id, call_proof, operation['start'], operation['end']], sort_keys=True).encode()).hexdigest()
            operation['fingerprint'] = fingerprint
            old = next((json.loads(r['payload']) for r in self._rows() if r['operation_id'] == command_id), None)
            if old:
                if old['fingerprint'] != fingerprint:
                    raise PhoneCalendarError('동일 승인에 다른 반영 내용을 재사용할 수 없습니다.')
                can_run = self.google is not None or runtime_settings.get('enabled')
                if old['status'] in ('verified','connector_dispatched') or (old['status'] == 'awaiting_connector' and not can_run):
                    return self._result(old)
                operation.update(old)
            runtime = self.google
            runtime_enabled = runtime is not None or runtime_settings.get('enabled')
            creating = not bind.get('event_id')
            if runtime_enabled and creating:
                # Google event IDs use base32hex digits 0-9/a-v. Hex is a
                # permitted subset; the fixed a0 prefix is valid too.
                operation['event_id'] = 'a0' + fingerprint
                bind = {**bind, 'event_id': operation['event_id']}
            if runtime is None and runtime_enabled:
                runtime = _BoundCalendarGoogle(self.data.parent, bind, runtime_settings)
            if runtime is None:
                return self._result(self._save(operation, 'awaiting_connector'))
            operation['mode'] = 'desktop_oauth_bound_event'
            self._save(operation, 'applying')
            try:
                if creating:
                    try:
                        original = runtime.get_event(bind['event_id'])
                    except HTTPFailure as error:
                        if error.status != 404:
                            raise
                        made = None
                        try:
                            made = runtime.create_event(bind['event_id'], start=operation['start'], end=operation['end'])
                        except Exception:
                            # A 409 or lost POST response can still mean the
                            # deterministic event exists. GET exactly that ID.
                            pass
                        if made is not None and made.get('id') != bind['event_id']:
                            raise PhoneCalendarError('생성한 가상 일정 ID가 일치하지 않습니다.')
                        original = runtime.get_event(bind['event_id'])
                    self._verify_marker(original)
                    if not self._matches(original, operation):
                        raise PhoneCalendarError('동일 ID의 기존 일정이 승인 시각과 다릅니다. 덮어쓰지 않습니다.')
                    # A fresh GET is required even after POST returned a body.
                    verified = runtime.get_event(bind['event_id'])
                    return self.record_connector_result(command_id, verified, source='desktop_oauth_readback')
                original = runtime.get_event(bind['event_id'])
                self._verify_marker(original)
                already = self._matches(original, operation)
                if not already:
                    if bind.get('etag') and original.get('etag') != bind['etag']:
                        raise PhoneCalendarError('원본 가상 일정이 변경되었습니다. 재조회 후 검토하세요.')
                    runtime.patch_event(bind['event_id'], etag=original['etag'], start=operation['start'], end=operation['end'])
                verified = runtime.get_event(bind['event_id'])
                return self.record_connector_result(command_id, verified, source='desktop_oauth_readback')
            except Exception:
                self._save(operation, 'verification_required')
                raise PhoneCalendarError('일정 반영 결과를 재조회해야 합니다. 같은 승인을 보존하고 새 일정을 만들지 마세요.') from None

    @staticmethod
    def _verify_marker(event):
        if (event.get('status') in ('cancelled','canceled','deleted') or event.get('deleted') is True
                or MARKER not in str(event.get('summary', '')) + ' ' + str(event.get('description', ''))
                or event.get('attendees') or event.get('recurrence') or event.get('recurringEventId') or event.get('recurring_event_id')):
            raise PhoneCalendarError('앱 전용 가상 일정이며 참석자와 반복 규칙이 없는지 확인하세요.')
        reminders = event.get('reminders', {})
        if reminders.get('useDefault', reminders.get('use_default', True)) or reminders.get('overrides'):
            raise PhoneCalendarError('가상 일정 알림이 꺼져 있는지 확인하세요.')
        if event.get('visibility', 'private') != 'private' or event.get('transparency', 'transparent') != 'transparent':
            raise PhoneCalendarError('비공개 투명 가상 일정인지 확인하세요.')

    @staticmethod
    def _matches(event, operation):
        try:
            return instant(event['start']['dateTime']) == instant(operation['start']['dateTime']) and instant(event['end']['dateTime']) == instant(operation['end']['dateTime'])
        except (KeyError, PhoneCalendarError):
            return False

    def record_connector_result(self, operation_id, event, *, source='codex_google_calendar_readback'):
        """Trusted operator only: record a connector GET AFTER applying the outbox.

        No browser/API route exposes this method. A write result alone is not a
        readback. Supply the fresh event resource, retaining the original ID.
        """
        with self.lock:
            # Connector events can use normalized names and omit ETags. Never
            # fabricate an ETag; direct REST readback still requires the real one.
            event = self._connector_event(event)
            operation = next((json.loads(r['payload']) for r in self._rows() if r['operation_id'] == operation_id), None)
            if not operation:
                raise PhoneCalendarError('승인된 실제 통화 반영 요청이 없습니다.')
            self._verify_marker(event)
            if operation.get('connector_marker') and not operation.get('event_id') and operation['connector_marker'] not in event.get('description',''):
                raise PhoneCalendarError('실제 Google 일정의 승인별 식별 문구를 확인하세요.')
            if not re.fullmatch(r'[A-Za-z0-9_-]{1,256}', event.get('id', '')) or (operation.get('event_id') and event['id'] != operation['event_id']) or (source == 'desktop_oauth_readback' and not event.get('etag')) or not self._matches(event, operation):
                raise PhoneCalendarError('캘린더 원본 ID·시각·ETag 재조회가 일치하지 않습니다.')
            reminders = event.get('reminders', {})
            if reminders.get('useDefault', reminders.get('use_default', True)) or reminders.get('overrides'):
                raise PhoneCalendarError('가상 일정 알림이 꺼져 있는지 확인하세요.')
            minimal = {'calendar_id': 'primary', 'marker': MARKER, 'connector_enabled': True, 'event_id': event['id'], 'start': event['start'], 'end': event['end']}
            if event.get('etag'):
                minimal['etag'] = event['etag']
            temporary = self.bind_path.with_suffix('.tmp')
            temporary.write_text(json.dumps(minimal, ensure_ascii=False, indent=2), encoding='utf-8')
            os.replace(temporary, self.bind_path)
            operation.update(event_id=event['id'], verified_at=time.time(), evidence_source=source,
                etag_verified=bool(event.get('etag')), verification_scope='direct_rest_readback' if source == 'desktop_oauth_readback' else 'connector_id_marker_times_safety_readback',
                readback_sha256=hashlib.sha256(json.dumps(minimal, sort_keys=True).encode()).hexdigest())
            return self._result(self._save(operation, 'verified'))
