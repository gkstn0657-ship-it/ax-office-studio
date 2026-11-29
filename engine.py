"""Local AX scheduling ledger. No network calls or application secrets."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone, date
from pathlib import Path
from contextlib import contextmanager

KST = timezone(timedelta(hours=9))
ORDERS = [
    {'ref': 'AX-PO-1128', 'change_fee': 120000, 'currency': 'KRW', 'product': '루멘 미니', 'source': 'AX-PO-1128 발주서'},
    {'ref': 'AX-LUMENFILM01', 'change_fee': 150000, 'currency': 'KRW', 'product': '루멘 미니', 'source': 'AX-LUMENFILM01 발주서'},
]
DATE_RE = re.compile(r'(?P<iso>20\d{2}-\d{1,2}-\d{1,2})|(?:(?P<year>20\d{2})년\s*)?(?P<month>\d{1,2})\s*(?:월\s*|/)(?P<day>\d{1,2})일?|(?P<relative>글피|모레|내일|오늘)|(?P<week>이번\s*주|다음\s*주|다다음\s*주)?\s*(?P<weekday>[월화수목금토일])요일')
TIME_RE = re.compile(r'(?P<period>오전|오후|아침|저녁|밤|낮|새벽)?\s*(?P<hour>\d{1,2})\s*(?P<separator>시|:)\s*(?:(?P<minute>\d{1,2})\s*분?|(?P<half>반))?|(?P<special>정오|자정)')
NEG_RE = re.compile(r'어렵|불가|불가능|안\s*(?:돼|되|됩|될)|못\s*(?:해|합|하|갑)|거절|취소|말고|제외|아니')
UNCERTAIN_RE = re.compile(r'아마|아직|가능할\s*(?:수|지도)|(?:쯤|정도|어떨까요|가능할까요)|확인\s*(?:중|후)|다면|라면|일\s*경우|\?\s*$')


def _now(value=None):
    if value is None:
        return datetime.now(KST)
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if value.tzinfo is None:
        value = value.replace(tzinfo=KST)
    return value.astimezone(KST)


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def _spoken_numbers(text):
    hours = {'한': 1, '두': 2, '세': 3, '네': 4, '다섯': 5, '여섯': 6, '일곱': 7, '여덟': 8, '아홉': 9, '열': 10, '열한': 11, '열두': 12}
    text = re.sub(r'(열한|열두|다섯|여섯|일곱|여덟|아홉|열|한|두|세|네)\s*(?=시)', lambda m: str(hours[m.group(1)]), text)
    digits = {'일': 1, '이': 2, '삼': 3, '사': 4, '오': 5, '육': 6, '칠': 7, '팔': 8, '구': 9}
    def minute(match):
        token = match.group(1)
        if '십' in token:
            left, right = token.split('십')
            return str(digits.get(left, 1) * 10 + digits.get(right, 0))
        return str(digits[token])
    return re.sub(r'([일이삼사오육칠팔구]?십[일이삼사오육칠팔구]?|[일이삼사오육칠팔구])\s*(?=분)', minute, text)


class Engine:
    def __init__(self, db_path):
        self.db_path = str(db_path)
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        with self._db() as con:
            con.executescript('''
            CREATE TABLE IF NOT EXISTS project (id INTEGER PRIMARY KEY CHECK(id=1), payload TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS events (id TEXT PRIMARY KEY, payload TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS commands (id TEXT PRIMARY KEY, fingerprint TEXT UNIQUE NOT NULL, status TEXT NOT NULL, revision INTEGER NOT NULL, payload TEXT NOT NULL, created_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS audit (id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, action TEXT NOT NULL, target TEXT NOT NULL, payload TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS effects (id INTEGER PRIMARY KEY AUTOINCREMENT, command_id TEXT NOT NULL, kind TEXT NOT NULL, payload TEXT NOT NULL, UNIQUE(command_id,kind));
            CREATE TABLE IF NOT EXISTS requests (id TEXT PRIMARY KEY, action TEXT NOT NULL, fingerprint TEXT NOT NULL, result TEXT NOT NULL);
            ''')

    @contextmanager
    def _db(self):
        con = sqlite3.connect(self.db_path, timeout=15, isolation_level=None)
        con.row_factory = sqlite3.Row
        con.execute('PRAGMA foreign_keys=ON')
        con.execute('PRAGMA busy_timeout=15000')
        try:
            yield con
        finally:
            con.close()

    def _record(self, con, action, target, payload):
        con.execute('INSERT INTO audit(at,action,target,payload) VALUES(?,?,?,?)', (_now().isoformat(), action, target, _json(payload)))

    def _project(self, con):
        row = con.execute('SELECT payload FROM project WHERE id=1').fetchone()
        if row is None:
            raise ValueError('Call bootstrap() first.')
        return json.loads(row['payload'])

    def _save_project(self, con, project):
        con.execute('UPDATE project SET payload=? WHERE id=1', (_json(project),))

    def _replay(self, con, request_id, action, payload):
        fingerprint = hashlib.sha256(_json(payload).encode()).hexdigest()
        if request_id:
            row = con.execute('SELECT * FROM requests WHERE id=?', (request_id,)).fetchone()
            if row:
                if row['action'] != action or row['fingerprint'] != fingerprint:
                    raise ValueError('request_id was already used for different input.')
                result = json.loads(row['result'])
                result['repeated'] = True
                return fingerprint, result
        return fingerprint, None

    def _remember(self, con, request_id, action, fingerprint, result):
        if request_id:
            con.execute('INSERT INTO requests VALUES(?,?,?,?)', (request_id, action, fingerprint, _json(result)))

    def bootstrap(self, order_ref='AX-PO-1128'):
        if order_ref not in {x['ref'] for x in ORDERS}:
            raise ValueError('Unknown purchase order reference.')
        with self._db() as con:
            con.execute('BEGIN IMMEDIATE')
            row = con.execute('SELECT payload FROM project WHERE id=1').fetchone()
            if row is None:
                baseline = (_now() + timedelta(days=14)).replace(hour=10, minute=0, second=0, microsecond=0)
                project = {'product': '루멘 미니', 'release_before': baseline.date().isoformat(), 'release_after': baseline.date().isoformat(), 'revision': 0, 'active_order_ref': order_ref, 'mode': 'local', 'incident': None}
                con.execute('INSERT INTO project VALUES(1,?)', (_json(project),))
                for kind, days, title, requirement in [('sales_demo', -3, '루멘 미니 고객사 영업 시연', '기존 시제품 사용 가능'), ('shooting', 1, '루멘 미니 외주 촬영', '최종 양산품 필요')]:
                    start = baseline + timedelta(days=days)
                    event_id = 'local-' + uuid.uuid4().hex
                    payload = {'id': event_id, 'event_id': event_id, 'title': title, 'kind': kind, 'start': start.isoformat(), 'end': (start + timedelta(hours=1)).isoformat(), 'requires_final_unit': kind == 'shooting', 'reason': requirement, 'status': 'scheduled', 'calendar_mode': 'local'}
                    con.execute('INSERT INTO events VALUES(?,?)', (event_id, _json(payload)))
                self._record(con, 'bootstrap', '루멘 미니', {'order_ref': order_ref, 'mode': 'local'})
            else:
                project = json.loads(row['payload'])
                if project['active_order_ref'] != order_ref:
                    project['active_order_ref'] = order_ref
                    project['revision'] += 1
                    self._save_project(con, project)
                    self._record(con, 'select_order', order_ref, {'revision': project['revision']})
            con.commit()
        return self.state()

    def state(self):
        with self._db() as con:
            con.execute('BEGIN')
            project = self._project(con)
            events = [json.loads(r['payload']) for r in con.execute('SELECT * FROM events ORDER BY id')]
            commands = [self._command(r) for r in con.execute('SELECT * FROM commands ORDER BY created_at DESC,id DESC')]
            effects = [{'id': r['id'], 'command_id': r['command_id'], 'kind': r['kind'], **json.loads(r['payload'])} for r in con.execute('SELECT * FROM effects ORDER BY id')]
        return {'project': project, 'calendar_events': events, 'purchase_orders': ORDERS, 'commands': commands, 'effects': effects, 'mode': 'local', 'external_calendar_verified': False}

    @staticmethod
    def _command(row):
        return {'id': row['id'], 'command_id': row['id'], 'status': row['status'], 'revision': row['revision'], 'created_at': row['created_at'], **json.loads(row['payload'])}

    def delay(self, new_release_date, request_id=None, original_text=''):
        try:
            target = date.fromisoformat(str(new_release_date))
        except ValueError:
            raise ValueError('new_release_date must be an ISO calendar date (YYYY-MM-DD).')
        payload = {'new_release_date': target.isoformat(), 'original_text': original_text}
        with self._db() as con:
            con.execute('BEGIN IMMEDIATE')
            fp, replay = self._replay(con, request_id, 'delay', payload)
            if replay:
                con.commit()
                replay['state'] = self.state()
                return replay
            project = self._project(con)
            current = date.fromisoformat(project['release_after'])
            if target <= current:
                raise ValueError('A delayed release must be later than the current release date.')
            project.update(release_after=target.isoformat(), revision=project['revision'] + 1, incident='release_delayed')
            self._save_project(con, project)
            impacts = []
            for row in con.execute('SELECT * FROM events').fetchall():
                event = json.loads(row['payload'])
                conflict = event['requires_final_unit'] and _now(event['start']).date() < target
                event['status'] = 'needs_coordination' if conflict else 'maintained'
                con.execute('UPDATE events SET payload=? WHERE id=?', (_json(event), event['event_id']))
                impacts.append({'event_id': event['event_id'], 'kind': event['kind'], 'action': 'ask_alternative' if conflict else 'maintain', 'original_evidence': event['reason']})
            self._record(con, 'release_delayed', project['product'], {**payload, 'impacts': impacts})
            result = {'status': 'delayed', 'release_before': current.isoformat(), 'release_after': target.isoformat(), 'impacts': impacts, 'repeated': False}
            self._remember(con, request_id, 'delay', fp, result)
            con.commit()
        result['state'] = self.state()
        return result

    def parse(self, text, now=None):
        text = str(text).strip()
        original = text
        text = _spoken_numbers(text)
        current = _now(now)
        if UNCERTAIN_RE.search(text):
            return {'status': 'clarify', 'reason': '조건부이거나 확인되지 않은 시간입니다. 확정 가능한 날짜와 시간을 하나 알려주세요.', 'candidates': [], 'original_text': original, 'timezone': 'Asia/Seoul'}
        mentions = list(DATE_RE.finditer(text))
        candidates, rejected, ambiguous = [], [], []
        if not mentions:
            return {'status': 'noop' if NEG_RE.search(text) else 'clarify', 'reason': '날짜와 오전·오후가 포함된 시간을 알려주세요.', 'candidates': [], 'original_text': text, 'timezone': 'Asia/Seoul'}
        for index, match in enumerate(mentions):
            end = mentions[index + 1].start() if index + 1 < len(mentions) else len(text)
            segment = text[match.end():end]
            try:
                if match.group('iso'):
                    year, month, day = map(int, match.group('iso').split('-'))
                    day_value = date(year, month, day)
                elif match.group('month'):
                    day_value = date(int(match.group('year') or current.year), int(match.group('month')), int(match.group('day')))
                elif match.group('relative'):
                    day_value = current.date() + timedelta(days={'오늘': 0, '내일': 1, '모레': 2, '글피': 3}[match.group('relative')])
                else:
                    weekday = '월화수목금토일'.index(match.group('weekday'))
                    week = re.sub(r'\s', '', match.group('week') or '')
                    if week:
                        day_value = current.date() - timedelta(days=current.weekday()) + timedelta(days=weekday + {'이번주': 0, '다음주': 7, '다다음주': 14}[week])
                    else:
                        day_value = current.date() + timedelta(days=(weekday - current.weekday()) % 7)
            except ValueError:
                ambiguous.append('존재하지 않는 날짜입니다.')
                continue
            times = list(TIME_RE.finditer(segment))
            if not times:
                if NEG_RE.search(segment):
                    rejected.append(match.group(0))
                else:
                    ambiguous.append(f'{match.group(0)}의 시간이 필요합니다.')
                continue
            for time_index, time_match in enumerate(times):
                time_end = times[time_index + 1].start() if time_index + 1 < len(times) else len(segment)
                scope = segment[time_match.end():time_end]
                if NEG_RE.search(scope):
                    rejected.append(match.group(0) + ' ' + time_match.group(0))
                    continue
                special = time_match.group('special')
                if special:
                    hour, minute = (12 if special == '정오' else 0), 0
                else:
                    hour, minute = int(time_match.group('hour')), 30 if time_match.group('half') else int(time_match.group('minute') or 0)
                    period = time_match.group('period')
                    if period:
                        if not 1 <= hour <= 12:
                            ambiguous.append('오전·오후 시간은 1시부터 12시로 입력해 주세요.')
                            continue
                        hour %= 12
                        if period in ('오후', '저녁', '밤', '낮'):
                            hour += 12
                    elif time_match.group('separator') != ':' and 1 <= hour <= 12:
                        ambiguous.append('오전인지 오후인지 알려주세요.')
                        continue
                if not 0 <= hour <= 23 or not 0 <= minute <= 59:
                    ambiguous.append('시간 범위를 확인해 주세요.')
                    continue
                proposed = datetime.combine(day_value, datetime.min.time(), tzinfo=KST).replace(hour=hour, minute=minute)
                if proposed <= current:
                    ambiguous.append('지나간 시간입니다. 다음 주 또는 정확한 날짜를 알려주세요.')
                    continue
                candidates.append(proposed.isoformat())
        candidates = sorted(set(candidates))
        if ambiguous or len(candidates) > 1:
            return {'status': 'clarify', 'reason': ' / '.join(ambiguous) if ambiguous else '가능한 일시가 둘 이상입니다. 확정할 일시 하나를 선택해 주세요.', 'candidates': candidates, 'rejected': rejected, 'original_text': text, 'timezone': 'Asia/Seoul'}
        if not candidates:
            return {'status': 'noop' if rejected else 'clarify', 'reason': '거절한 시간은 일정에 반영하지 않았습니다. 가능한 새 일시를 알려주세요.', 'candidates': [], 'rejected': rejected, 'original_text': text, 'timezone': 'Asia/Seoul'}
        return {'status': 'ready', 'proposed_at': candidates[0], 'candidates': candidates, 'rejected': rejected, 'original_text': original, 'timezone': 'Asia/Seoul'}

    def propose(self, text, request_id=None, now=None, order_ref=None, event_id=None, original_text=None,
                business_call=None, expected_release=None, preserve_pending=False):
        parsed = self.parse(text, now)
        if parsed['status'] != 'ready':
            return {**parsed, 'command_id': None, 'state': self.state()}
        with self._db() as con:
            con.execute('BEGIN IMMEDIATE')
            project = self._project(con)
            selected_order = order_ref or project['active_order_ref']
            if expected_release is not None and expected_release != project['release_after']:
                raise ValueError('통화 시작 후 출시일이 바뀌었습니다. 현재 일정을 확인하세요.')
            order = next((o for o in ORDERS if o['ref'] == selected_order), None)
            if not order:
                raise ValueError('Unknown purchase order reference.')
            events = [json.loads(r['payload']) for r in con.execute('SELECT * FROM events')]
            target = next((e for e in events if e['kind'] == 'shooting' and (not event_id or event_id == e['event_id'])), None)
            if target is None:
                raise ValueError('No matching shooting event.')
            if _now(parsed['proposed_at']).date() < date.fromisoformat(project['release_after']):
                con.commit()
                return {'status': 'clarify', 'reason': '최종 양산품이 필요한 촬영입니다. 변경된 출시일 이후 시간을 알려주세요.', 'command_id': None, 'state': self.state()}
            proposal = {'proposed_at': parsed['proposed_at'], 'order_ref': selected_order, 'cost': order['change_fee'], 'currency': 'KRW', 'event_id': target['event_id'], 'original_text': str(text) if original_text is None else str(original_text), 'parsed_text': str(text), 'target': '외주 촬영팀', 'evidence': target['reason'], 'rejected_times': parsed.get('rejected', []), 'mode': 'local'}
            if business_call:
                proposal['business_call'] = business_call
            fp, replay = self._replay(con, request_id, 'propose', proposal)
            if replay:
                current_command = con.execute('SELECT status FROM commands WHERE id=?', (replay['command_id'],)).fetchone()
                if current_command:
                    replay['status'] = current_command['status']
                con.commit()
                replay['state'] = self.state()
                return replay
            # A transport retry shares request_id. A new reply after a state change
            # is a fresh proposal, even when its words happen to be identical.
            row = next((r for r in con.execute("SELECT * FROM commands WHERE status='pending' AND revision=?", (project['revision'],)).fetchall() if json.loads(r['payload'])['proposal'] == proposal), None)
            if row:
                command = self._command(row)
                result = {'status': command['status'], 'command_id': command['id'], 'proposal': command['proposal'], 'repeated': True}
            else:
                superseded = [r['id'] for r in con.execute("SELECT id FROM commands WHERE status='pending'")]
                if preserve_pending and superseded:
                    con.commit()
                    return {'status':'pending_conflict','reason':'현재 승인 대기 중인 기존 변경안을 먼저 검토하세요.',
                            'command_id':None,'state':self.state()}
                con.execute("UPDATE commands SET status='stale' WHERE status='pending'")
                project['revision'] += 1
                self._save_project(con, project)
                command_id = uuid.uuid4().hex
                command_fp = hashlib.sha256(_json({'proposal': proposal, 'revision': project['revision']}).encode()).hexdigest()
                con.execute('INSERT INTO commands VALUES(?,?,?,?,?,?)', (command_id, command_fp, 'pending', project['revision'], _json({'proposal': proposal}), _now().isoformat()))
                if superseded:
                    self._record(con, 'proposals_superseded', command_id, {'superseded_command_ids': superseded})
                self._record(con, 'proposal_created', command_id, proposal)
                result = {'status': 'pending', 'command_id': command_id, 'proposal': proposal, 'repeated': False}
            self._remember(con, request_id, 'propose', fp, result)
            con.commit()
        result['state'] = self.state()
        return result

    def decide(self, command_id, decision='approve', request_id=None):
        if decision not in ('approve', 'reject'):
            raise ValueError('decision must be approve or reject.')
        with self._db() as con:
            con.execute('BEGIN IMMEDIATE')
            fp, replay = self._replay(con, request_id, 'decide', {'command_id': command_id, 'decision': decision})
            if replay:
                con.commit()
                replay['state'] = self.state()
                return replay
            row = con.execute('SELECT * FROM commands WHERE id=?', (command_id,)).fetchone()
            if row is None:
                raise ValueError('Unknown command_id.')
            command = self._command(row)
            wanted = 'approved' if decision == 'approve' else 'rejected'
            project = self._project(con)
            repeated = command['status'] == wanted
            if command['status'] != 'pending':
                status = command['status'] if repeated or command['status'] == 'stale' else 'conflict'
            elif command['revision'] != project['revision']:
                status = 'stale'
                con.execute('UPDATE commands SET status=? WHERE id=?', (status, command_id))
                self._record(con, 'proposal_stale', command_id, {'expected_revision': command['revision'], 'actual_revision': project['revision']})
            else:
                status = wanted
                con.execute('UPDATE commands SET status=? WHERE id=?', (status, command_id))
                if decision == 'approve':
                    proposal = command['proposal']
                    event = json.loads(con.execute('SELECT payload FROM events WHERE id=?', (proposal['event_id'],)).fetchone()['payload'])
                    start = _now(proposal['proposed_at'])
                    duration = _now(event['end']) - _now(event['start'])
                    event.update(start=start.isoformat(), end=(start + duration).isoformat(), status='confirmed')
                    con.execute('UPDATE events SET payload=? WHERE id=?', (_json(event), proposal['event_id']))
                    for kind in ('calendar_update', 'confirmation'):
                        con.execute('INSERT INTO effects(command_id,kind,payload) VALUES(?,?,?)', (command_id, kind, _json({**proposal, 'delivery': 'local_simulation', 'external_sent': False})))
                    project['revision'] += 1
                    self._save_project(con, project)
                self._record(con, 'proposal_' + status, command_id, {'decision': decision, 'proposal': command['proposal']})
            result = {'status': status, 'command_id': command_id, 'repeated': repeated, 'proposal': command['proposal'], 'mode': 'local'}
            self._remember(con, request_id, 'decide', fp, result)
            con.commit()
        result['state'] = self.state()
        return result

    def command_from_call(self, call_sid):
        """Find the proposal created when Office imported this provider call."""
        with self._db() as con:
            saved=con.execute("SELECT result FROM requests WHERE id=? AND action='propose'",('call-'+call_sid,)).fetchone()
            if not saved:
                return None
            row=con.execute('SELECT * FROM commands WHERE id=?',(json.loads(saved['result'])['command_id'],)).fetchone()
            return self._command(row) if row else None

    def audit(self, limit=100):
        with self._db() as con:
            return [{'id': r['id'], 'at': r['at'], 'action': r['action'], 'target': r['target'], 'payload': json.loads(r['payload'])} for r in con.execute('SELECT * FROM audit ORDER BY id DESC LIMIT ?', (max(1, min(int(limit), 1000)),))]
