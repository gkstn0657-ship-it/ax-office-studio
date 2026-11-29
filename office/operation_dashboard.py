"""Read-only view of the most recent live Vonage call and its calendar proof."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
from html import escape
import json
from pathlib import Path
import re
import sqlite3
from string import Template

from phone_calendar import PhoneCalendarError
from vonage_voice import VoiceError

ROOT = Path(__file__).resolve().parent
DOCS = ROOT.parent / 'docs'
EVIDENCE = DOCS / 'evidence'
KST = timezone(timedelta(hours=9))
TERMINAL = {'completed', 'busy', 'cancelled', 'failed', 'rejected', 'timeout', 'unanswered'}
PUBLIC_URL = 'https://ax-studio-office-lab.dewy-squid-3972.chatgpt.site'
FILES = {
    '/status/style.css': (ROOT/'static'/'status.css', 'text/css; charset=utf-8'),
    '/status/phone.webp': (ROOT.parent/'studio'/'hero.webp', 'image/webp'),
    '/status/design': (DOCS/'설계와-배포.md', 'text/plain; charset=utf-8'),
    '/status/phone-guide': (ROOT/'Vonage 전화 연결.md', 'text/plain; charset=utf-8'),
    '/status/verification': (EVIDENCE/'public.json', 'application/json; charset=utf-8'),
    '/status/desktop': (EVIDENCE/'public-desktop-review.png', 'image/png'),
    '/status/mobile': (EVIDENCE/'public-mobile-review.png', 'image/png'),
}


def read_json(path):
    try:
        value = json.loads(path.read_text(encoding='utf-8-sig'))
        return value if isinstance(value, dict) else {}
    except (OSError, UnicodeError, ValueError):
        return {}


def one_row(path, sql, args):
    if not path.is_file():
        return None
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True, timeout=2)) as conn:
        conn.row_factory = sqlite3.Row
        return conn.execute(sql, args).fetchone()


def live_state(office):
    office.refresh_business()
    service = office.business.service
    calendar = office.phone_calendar
    result = {'line': bool(service), 'call': 'none', 'approval': 'none', 'google': 'none',
              'approved_time': '', 'calendar_mode': calendar.status()['mode'] if calendar else ''}
    db = office.data/'business-calls.sqlite3'
    row = one_row(db, '''SELECT task_id, call_id, dispatch_status, stage, provider_status
                         FROM vonage_calls WHERE live_dispatch=1 AND operator_id=?
                         ORDER BY created_at DESC, rowid DESC LIMIT 1''', (office.business.operator,))
    if not row:
        return result
    if row['stage'] != 'confirmed':
        if row['stage'] == 'calendar_review' and row['provider_status'] not in TERMINAL:
            result.update(call='in_progress',approval='voice_request')
        elif row['stage'] == 'declined':
            result['call'] = 'declined'
        elif row['provider_status'] in TERMINAL or row['stage'] == 'incomplete':
            result['call'] = 'ended'
        elif row['dispatch_status'] == 'uncertain':
            result['call'] = 'uncertain'
        else:
            result['call'] = 'in_progress'
        return result
    result['call'] = 'unverified'
    if not service:
        return result
    proof = service.verify_result(row['call_id'], row['task_id'])
    result['call'] = 'confirmed'
    owner_test = service.is_owner_calendar_test(row['task_id'])
    if owner_test and not service.owner_calendar_approved(row['call_id'], row['task_id']):
        result['approval'] = 'unverified'
        return result
    result['approval'] = 'voice_received' if owner_test else 'import'
    for engine in office.engines.values():
        command = engine.command_from_call(row['call_id'])
        if not command:
            continue
        origin = command['proposal'].get('business_call', {})
        if (origin.get('task_id') != row['task_id'] or origin.get('provider') != 'vonage'
                or origin.get('call_id') != row['call_id'] or origin.get('proof_sha256') != proof['proof_sha256']
                or command['proposal']['proposed_at'] != proof['proposed_at']):
            continue
        result['approval'] = command['status']
        if result['approval'] != 'approved' or calendar is None:
            return result
        result['google'] = 'waiting'
        operation = one_row(calendar.db_path, 'SELECT status,payload FROM phone_calendar_operations WHERE operation_id=?', (command['id'],))
        if not operation:
            return result
        payload = json.loads(operation['payload'])
        _, _, expected_proof = calendar._validate(command, service.result(row['task_id']))
        if payload.get('call_proof_sha256') != expected_proof:
            return result
        if operation['status'] in ('applying','connector_dispatched'):
            result['google'] = 'applying'
        if operation['status'] == 'verification_required':
            result['google'] = 'check'
        if (operation['status'] == 'verified' and payload.get('status') == 'verified'
                and payload.get('evidence_source') in ('codex_google_calendar_readback','desktop_oauth_readback')
                and re.fullmatch('[0-9a-f]{64}', payload.get('readback_sha256','')) and payload.get('event_id')
                and payload.get('start',{}).get('dateTime') == proof['proposed_at']):
            result['google'] = 'verified'
            result['approved_time'] = datetime.fromisoformat(proof['proposed_at']).astimezone(KST).strftime('%Y.%m.%d %H:%M')
        return result
    return result


def phase_rows(snapshot):
    line, call, decision, google = (snapshot.get(k) for k in ('line','call','approval','google'))
    call_labels = {'none':'발신 대기','in_progress':'통화 진행 확인 중','confirmed':'상대 재확인 완료',
                   'unverified':'서명 재조회 대기','ended':'후보 확인 없이 종료','declined':'상대가 통화 종료','uncertain':'접수 재확인 필요'}
    review_labels = {'none':'대기','import':'변경안 가져오기 대기','pending':'담당자 승인 대기',
                     'voice_request':'통화 중 승인 대기','voice_received':'음성 승인 확인','unverified':'원장 확인 필요',
                     'approved':'담당자 승인 완료','rejected':'거절됨','stale':'이전 변경안'}
    return [
        ('Vonage 업무 회선','설정 확인' if line else '계정 연결 대기','발신 가능한 번호를 연결하고 업무 건마다 다른 수신처를 지정합니다.', 'done' if line else 'active'),
        ('한국어 전화 대화',call_labels.get(call,'원장 확인 필요'),'전화 상대가 대체 일시를 재확인한 서명 기록을 조회합니다.',
            'done' if call=='confirmed' else 'active' if call!='none' or line else 'idle'),
        ('일정 변경 승인',review_labels.get(decision,'검토 필요'),'본인 검증 통화에서는 날짜·시각을 듣고 일정 등록을 음성으로 승인합니다.',
            'done' if decision=='approved' else 'active' if decision not in ('none','rejected') else 'idle'),
        ('Google 캘린더 원본','원본 재조회 완료' if google=='verified' else '재조회 필요' if google=='check' else '반영 대기',
            '확정 일시 '+snapshot['approved_time']+' KST' if google=='verified' else '승인한 일정 ID와 시간을 Google에서 다시 읽어 대조합니다.',
            'done' if google=='verified' else 'active' if decision=='approved' else 'idle'),
    ]


def next_action(s, connector, draft):
    if s['google']=='verified':
        return '승인한 일정을 Google에서 확인했습니다.', '전화 상대가 확인한 시간과 승인 원장, Google 원본이 일치합니다.'
    if s['google']=='check':
        return 'Google 원본을 다시 확인할 차례입니다.', '이 승인으로 이미 처리한 일정 ID와 시간을 대조한 뒤 결과를 확인합니다.'
    if s['approval']=='approved':
        return '승인한 일정을 반영하고 있습니다.' if s['google']=='applying' else '승인한 일정의 반영을 기다립니다.', '같은 승인 건의 캘린더 원본 재조회까지 마치면 여기에 확정 시각이 표시됩니다.'
    if s['approval']=='pending':
        return '변경할 시간과 비용을 확인해 주세요.', '업무 콘솔에서 상대가 재확인한 일시를 검토하고 승인 또는 거절을 선택하세요.'
    if s['approval']=='import':
        return '전화 상대가 일시를 확인했습니다.', '업무 콘솔에서 이 통화의 변경안을 가져온 뒤 시간과 비용을 검토하세요.'
    if s['approval'] in ('rejected','stale'):
        return '이번 변경안은 확정하지 않았습니다.', '기존 일정을 유지합니다. 다시 조율할 때는 새 통화 건을 시작하세요.'
    if s['call'] in ('declined','ended'):
        return '통화가 종료됐습니다.', '확인된 일정 후보가 없습니다. 수신 상태와 통화 기록을 확인하세요.'
    if s['call']=='uncertain':
        return '통신사 접수를 확인해 주세요.', '중복 발신을 방지하기 위해 기존 통화 기록을 먼저 조회합니다.'
    if s['call']=='unverified':
        return '실제 통화의 서명 원장을 확인하고 있습니다.', '운영 회선과 콜백 연결 상태를 확인해 주세요.'
    if s['approval']=='voice_request':
        return '전화에서 등록할 일시를 확인해 주세요.', '안내한 시간이 맞고 Google 일정 등록을 원하면 “일정 등록을 승인합니다”라고 말씀해 주세요.'
    if s['approval']=='voice_received':
        return '통화에서 일정 등록을 승인했습니다.', '서명된 음성 결정을 운영 원장으로 가져온 뒤 승인 시각을 Google에서 확인합니다.'
    if s['call']=='in_progress':
        return '업무 전화의 결과를 기다립니다.', '통화에서 가능한 날짜와 시간을 한국어로 말하고, 비서가 읽는 후보를 확인해 주세요.'
    if not s['line']:
        pending = '회선 인증을 완료하세요.' if draft else '회선을 인증하고 전화를 받을 번호를 입력하세요.'
        return '첫 업무 전화 연결을 준비 중입니다.', pending + (' 일정 승인 후 Codex에서 연결한 Google 계정으로 반영하세요.' if connector else '')
    if draft:
        return '첫 업무 전화를 시작할 수 있습니다.', '수신번호가 입력되었습니다. 전화에서 비서와 일시를 조율한 뒤 일정 등록을 승인할 수 있습니다.'
    return '전화를 받을 번호를 입력해 주세요.', '번호를 입력하면 업무용 회선으로 첫 통화를 진행할 수 있습니다.'


def labels_for_release(record, qa, sound):
    published = record.get('publication_status')=='succeeded' and record.get('audience')=='public'
    devices = {item.get('device'):item.get('outcome') for item in qa.get('results', []) if isinstance(item,dict)}
    tests = record.get('public_worker_tests_passed')
    facts = [
        ('공개 배포', ('버전 '+str(record['published_version'])+' 공개') if published and 'published_version' in record else '배포 기록 대기'),
        ('브라우저 체험 검증','PC 승인 · 모바일 거절' if devices.get('desktop')=='approved' and devices.get('mobile')=='rejected' else '기록 확인 필요'),
        ('한국어 안내 음성', f"{sound['duration_seconds']:.1f}초 재생 확인" if isinstance(sound.get('duration_seconds'), (int,float)) and sound.get('played_seconds',0)>0 else '재생 기록 대기'),
        ('공개 시연 엔진',f'테스트 {tests}개 통과' if isinstance(tests,int) else '기록 확인 필요'),
    ]
    return facts


def dashboard(office):
    release = read_json(EVIDENCE/'배포와-연동상태.json')
    try:
        snapshot = live_state(office)
        calendar = office.phone_calendar.status() if office.phone_calendar else {}
        connector = calendar.get('ready') is True and calendar.get('mode') == 'codex_connector_after_approval'
        rows = phase_rows(snapshot)
        draft = False
        if office.use_saved_phone:
            from call_intake import status
            from phone_setup import SetupError
            try:
                draft = status()['recipient_saved']
            except (OSError, sqlite3.Error, ValueError, RuntimeError, SetupError):
                pass
        headline, note = next_action(snapshot, connector, draft)
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError, VoiceError, PhoneCalendarError):
        headline, note = '운영 기록을 다시 확인해 주세요.', '원장을 읽지 못했습니다. 잠시 뒤 상태를 새로 조회하세요.'
        rows = [(name,'조회 보류',description,'idle') for name,_,description,_ in phase_rows({})]
    facts = labels_for_release(release, read_json(EVIDENCE/'public.json'), read_json(EVIDENCE/'public-audio.json'))
    cards = ''.join('<li class="stage '+style+'"><div class="symbol" aria-hidden="true">'+sign+'</div>'
        '<div class="stage-body"><div class="stage-head"><h3>'+escape(title)+'</h3><span class="badge">'+escape(status)+'</span></div>'
        '<p>'+escape(desc)+'</p></div></li>' for (title,status,desc,style),sign in zip(rows,('☎','♪','✓','▦')))
    fact_rows = ''.join('<div><dt>'+escape(title)+'</dt><dd>'+escape(detail)+'</dd></div>' for title,detail in facts)
    template = Template((ROOT/'static'/'status.html').read_text(encoding='utf-8'))
    return template.substitute(headline=escape(headline), note=escape(note), cards=cards, facts=fact_rows, public=PUBLIC_URL,
        checked=datetime.now(KST).strftime('%Y.%m.%d %H:%M:%S'), released=escape(str(release.get('checked_at_kst','확인 대기'))))


def response_for(path, office):
    if path in ('/status','/status/'):
        return 200,dashboard(office),'text/html; charset=utf-8'
    if path in FILES:
        file, mime = FILES[path]
        try:
            return 200,file.read_bytes(),mime
        except OSError:
            pass
    return 404,'','text/plain; charset=utf-8'
