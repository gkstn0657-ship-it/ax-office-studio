"""Bridge a per-contact, signed Vonage call to its original scheduling case."""
import base64
import atexit
from dataclasses import replace
import getpass
import hmac
import json
import os
import re
import secrets
import threading
import uuid
from pathlib import Path

from vonage_voice import VonageConfig, VonageVoice, VoiceError


def configured_line(values):
    if values.get('VONAGE_PUBLIC_BASE_URL', '').strip().lower() == 'auto':
        # Reserved placeholder, only for validating other settings. Before a dial
        # the callback relay must supply the actual HTTPS origin.
        return VonageConfig.from_env({**values, 'VONAGE_PUBLIC_BASE_URL':'https://callback.example.com'})
    return VonageConfig.from_env(values)


def profile_path():
    return Path(os.environ['LOCALAPPDATA']) / 'AXOffice' / 'vonage-settings.dpapi'


def saved_settings():
    from phone_setup import SetupError, _dpapi
    path = profile_path()
    if not path.exists():
        return {}
    if path.stat().st_size > 65536:
        raise ValueError('운영 회선 설정 파일을 확인하세요.')
    try:
        values = json.loads(_dpapi(path.read_bytes(), decrypt=True))
        if not isinstance(values, dict) or any(not isinstance(v, str) for v in values.values()):
            raise ValueError
        return values
    except (SetupError, ValueError) as err:
        raise ValueError('이 Windows 계정에서 회선 설정 파일을 다시 저장하세요.') from err


def save_settings(values, *, create_only=False):
    from phone_setup import _dpapi
    configured_line(values).validate(outbound=True)
    if len(values.get('AX_VOICE_OPERATOR_TOKEN', '')) < 16:
        raise ValueError('운영자 암호를 16자 이상 입력하세요.')
    path = profile_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix('.' + secrets.token_hex(8) + '.tmp')
    try:
        temp.write_bytes(_dpapi(json.dumps(values).encode()))
        if create_only:
            identity = temp.stat()
            if os.name == 'nt':
                os.rename(temp, path)  # Windows rename fails atomically when the destination exists.
            else:
                os.link(temp, path)
            return identity
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def international_number(value):
    if not isinstance(value, str) or not re.fullmatch(r'[+0-9() -]{4,32}', value):
        raise ValueError('수신번호 한 개를 입력하세요.')
    number = re.sub(r'[() -]', '', value)
    return '+82' + number[1:] if number.startswith('0') and not number.startswith('00') else number


class BusinessDesk:
    def __init__(self, office, use_saved):
        self.office = office
        self.service = None
        self.account_mode = None
        self.operator = getpass.getuser()
        self.secret = ''
        self.tunnel = None
        self.tunnel_lock = threading.Lock()
        env = dict(os.environ)
        try:
            if use_saved and os.name == 'nt':
                env.update(saved_settings())
            config = configured_line(env)
            self.secret = env.get('AX_VOICE_OPERATOR_TOKEN', '')
            if config.enabled and len(self.secret) >= 16:
                config.validate(outbound=True)
                self.account_mode = config.account_mode
                self.service = VonageVoice(config, str(office.data/'business-calls.sqlite3'),
                    office.dialogues[next(iter(office.dialogues))].interpret, dialogue_info=self.information)
                if env.get('VONAGE_PUBLIC_BASE_URL','').strip().lower() == 'auto':
                    from phone_setup import PhoneTunnel
                    self.tunnel = PhoneTunnel()
                    atexit.register(self.tunnel.stop)
        except (ValueError, VoiceError, OSError, RuntimeError):
            pass

    def authenticated(self, supplied):
        expected = base64.b64encode(self.secret.encode())
        return len(self.secret) >= 16 and hmac.compare_digest(expected, supplied.encode())

    @staticmethod
    def context(task):
        return task.rsplit('.', 1)[0] if isinstance(task, str) and '.' in task else ''

    def information(self, task, text):
        return self.office.phone_information(self.context(task), text)

    def run(self, action, body, order, mode):
        if not self.service:
            raise ValueError('운영용 Vonage 회선과 공개 콜백 연결을 설정하세요.')
        context = self.office.ctx(order, mode)
        if action == 'business-list':
            rows = self.service.recent(self.operator, limit=50)
            return {'calls': [r for r in rows if self.context(r['task_id']) == context]}
        if action == 'business-dial':
            request = str(uuid.UUID(str(body.get('request_id'))))
            destination = international_number(body.get('destination'))
            contact, agenda = body.get('contact'), body.get('agenda')
            if not all(isinstance(s, str) and s.strip() and len(s) <= limit
                       for s, limit in ((contact, 100), (agenda, 350))):
                raise ValueError('연락할 업체·담당자와 통화 목적을 입력하세요.')
            if body.get('contact_authorized') is not True:
                raise ValueError('이번 업무에 연락할 상대와 번호를 확인하세요.')
            options = {}
            if body.get('owner_calendar_test') is True:
                from call_intake import ORDER, _load
                if mode != 'local' or order != ORDER:
                    raise ValueError('본인 검증 통화의 발주서와 작업 모드를 확인하세요.')
                release = context[len(order)+1:]
                draft = _load()
                if (draft.get('owner_calendar_test') is not True or draft.get('contact_authorized') is not True
                        or draft.get('release') != release or draft.get('request_id') != request
                        or draft.get('destination') != destination or draft.get('contact') != contact.strip()
                        or draft.get('agenda') != agenda.strip()):
                    raise ValueError('Windows에 직접 지정한 본인 테스트 수신번호와 요청 원본을 확인하세요.')
                options['calendar_test_from'] = release
            if self.tunnel:
                self.service.config.caller_for(destination, owner_calendar_test='calendar_test_from' in options)
                with self.tunnel_lock:
                    origin = self.tunnel.start_callback_only()
                    self.service.config = replace(self.service.config, public_base_url=origin)
            return self.service.start(context+'.'+request, destination, operator_id=self.operator,
                request_id=request, contact_authorized=body.get('contact_authorized') is True,
                explicit_request=True, agenda=contact.strip()+' 담당자께 '+agenda.strip()+' 건으로 연락드렸습니다.', **options)
        task = body.get('task_id')
        if self.context(task) != context:
            raise ValueError('현재 발주서와 출시일에 속한 통화 건을 선택하세요.')
        owner_test = self.service.is_owner_calendar_test(task)
        if owner_test and (mode != 'local' or order != 'AX-PO-1128'):
            raise ValueError('본인 검증 통화 원본의 발주서와 모드를 확인하세요.')
        call = self.service.result(task)
        if not call:
            if owner_test:
                recent = next((r for r in self.service.recent(self.operator,limit=50) if r['task_id']==task), {})
                stage = recent.get('stage')
                if stage in ('declined','incomplete'):
                    return {'status':stage}
                if recent.get('provider_status') in ('failed','rejected','busy','unanswered','cancelled','timeout','completed'):
                    return {'status':'incomplete'}
            return {'status': 'waiting'}
        proof = self.service.verify_result(call['call_id'], task)
        if proof['proof_sha256'] != call['proof']['proof_sha256'] or proof['proposed_at'] != call['proposed_at']:
            raise ValueError('통화 원장의 확인 시각을 다시 검증하세요.')
        if mode == 'live':
            return self.office.live.propose(call['confirmed_text'], 'vonage:'+call['call_id'], context[5:],
                                            transcript=call['transcript'])
        source = {'provider': 'vonage', 'task_id': task, 'call_id': call['call_id'],
                  'proof_sha256': proof['proof_sha256']}
        if owner_test:
            if self.service.owner_calendar_approved(call['call_id'],task) is not True:
                return {'status':'awaiting_owner_approval'}
            source['approval_scope'] = 'owner_calendar_test'
        result = self.office.engines[order].propose(call['confirmed_text'], request_id='call-'+call['call_id'],
            original_text=call['transcript'], business_call=source, expected_release=context[len(order)+1:],
            preserve_pending=owner_test)
        if owner_test and result['status'] in ('pending','approved'):
            # Only the signed owner test may carry an affirmative decision.
            # The regular calendar bridge independently rechecks its real-call
            # proof, approved command, marker, and exact proposed instant.
            return self.office.action('decide', {'order':order,'mode':'local','verdict':'approve',
                'command_id':result['command_id'],'request_id':'owner-calendar-'+call['call_id'],
                'phone_calendar':True})['result']
        return result

    def proven_command(self, order, command_id):
        if not self.service:
            return None, None
        engine = self.office.engines[order]
        context = self.office.ctx(order, 'local')
        for command in engine.state()['commands']:
            if command['status'] not in ('approved', 'pending') or (command_id and command_id != command['id']):
                continue
            source = command['proposal'].get('business_call', {})
            task = source.get('task_id')
            if self.context(task) != context:
                continue
            try:
                call = self.service.result(task)
                proof = self.service.verify_result(source['call_id'], task)
                owner_test = self.service.is_owner_calendar_test(task)
                if ((source.get('approval_scope') == 'owner_calendar_test') != owner_test
                        or owner_test and self.service.owner_calendar_approved(source['call_id'],task) is not True):
                    continue
            except VoiceError:
                continue
            if (call and call['call_id'] == source['call_id'] and proof['proof_sha256'] == source['proof_sha256']
                    and command['proposal']['proposed_at'] == call['proposed_at']
                    and engine.command_from_call(call['call_id']) == command):
                return call, command
        return None, None
