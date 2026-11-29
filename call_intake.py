"""Private, one-call recipient intake. Opening the form never dials or approves."""
import argparse
import base64
from contextlib import closing
from datetime import date
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import sqlite3
import uuid

from business_desk import international_number, saved_settings
from phone_setup import _dpapi, loopback_port
from vonage_voice import E164


ROOT = Path(__file__).resolve().parent
ORDER = 'AX-PO-1128'
CONTACT = '테스트 수신자'
AGENDA = '루멘 미니 촬영 일정 조율 테스트'


class IntakeError(ValueError):
    pass


def private_path():
    return Path(os.environ['LOCALAPPDATA'])/'AXOffice'/'test-call-recipient.sqlite3'


def _read(db):
    row = db.execute('SELECT capsule FROM intake WHERE id=1').fetchone()
    return json.loads(_dpapi(row[0], decrypt=True)) if row else {}


def _store(db, draft):
    encrypted = _dpapi(json.dumps(draft, ensure_ascii=False).encode())
    db.execute('INSERT OR REPLACE INTO intake(id,capsule) VALUES(1,?)', (encrypted,))


def _update(change):
    path = private_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=10)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('CREATE TABLE IF NOT EXISTS intake(id INTEGER PRIMARY KEY CHECK(id=1),capsule BLOB NOT NULL)')
        original = _read(db)
        draft = change(original)
        if draft != original:
            _store(db, draft)
        return draft


def _load():
    path = private_path()
    if not path.exists():
        return {}
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True, timeout=10)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='intake'").fetchone():
            return {}
        return _read(db)


def _designated_draft(old, destination, contact, agenda):
    if old.get('release'):
        raise IntakeError('이미 발신 접수를 시도한 건입니다. 기존 통화의 결과를 먼저 확인하세요.')
    return {'request_id':old.get('request_id') or str(uuid.uuid4()), 'destination':destination,
            'owner_calendar_test':True,
            'contact':contact.strip(), 'agenda':agenda.strip(), 'contact_authorized':True}


def designate(number, contact, agenda, authorized):
    if authorized is not True:
        raise IntakeError('지정한 수신자에게 테스트 전화 한 통을 걸어도 되는지 확인해 주세요.')
    try:
        destination = international_number(number)
    except ValueError:
        destination = ''
    if not E164.fullmatch(destination) or destination.startswith('+820'):
        raise IntakeError('수신번호를 국내 전화번호 또는 +국가번호 형식으로 입력하세요.')
    for value, limit in ((contact, 100), (agenda, 350)):
        if not isinstance(value, str) or not 1 <= len(value.strip()) <= limit:
            raise IntakeError('호칭과 통화 목적을 확인하세요.')
    _update(lambda old: _designated_draft(old, destination, contact, agenda))
    return {'recipient_saved': True, 'dispatch_attempted':False}


def status():
    draft = _load()
    return {'recipient_saved':draft.get('contact_authorized') is True and draft.get('owner_calendar_test') is True,
            'dispatch_attempted':bool(draft.get('release')),
            'dispatch_status':draft.get('dispatch_status')}


class Console:
    def __init__(self):
        self.port = loopback_port(os.getenv('AX_CONSOLE_PORT', '8765'))

    def _request(self, route, payload=None, headers=None):
        # Direct loopback only. No proxy, redirect handling, URL overrides or
        # forwarding of an operator secret to a provider or browser.
        with closing(http.client.HTTPConnection('127.0.0.1', self.port, timeout=75)) as connection:
            content = json.dumps(payload).encode() if payload is not None else None
            connection.request('GET' if content is None else 'POST', route, body=content, headers=headers or {})
            response = connection.getresponse()
            if response.status != 200:
                raise IntakeError(f'로컬 운영 콘솔 응답 {response.status}. 통화 기록과 연결 상태를 확인하세요.')
            return response.read()

    def state(self):
        about = json.loads(self._request('/api/about'))
        if (about.get('app') != 'AX Office' or
                about.get('instance') != hashlib.sha256(str(ROOT).encode()).hexdigest()):
            raise IntakeError('이 폴더의 AX Office 운영 콘솔을 실행하세요.')
        return json.loads(self._request('/api/state?order='+ORDER))

    def post(self, action, fields):
        match = re.search(rb'<meta name="ax-token" content="([a-zA-Z0-9_-]+)"', self._request('/'))
        secret = saved_settings().get('AX_VOICE_OPERATOR_TOKEN') or os.getenv('AX_VOICE_OPERATOR_TOKEN','')
        if not match or len(secret) < 16:
            raise IntakeError('로컬 운영자의 Vonage 회선 연결을 완료하세요.')
        headers = {'Content-Type':'application/json', 'Origin':f'http://127.0.0.1:{self.port}',
                   'X-AX-Token':match.group(1).decode(), 'X-AX-Operator':base64.b64encode(secret.encode()).decode()}
        return json.loads(self._request('/api/business-'+action, {'order':ORDER,'mode':'local',**fields}, headers))['result']


def dispatch(console):
    # This is the only entry point that can request a phone call. The GUI never
    # invokes it. The request ID and original release survive a lost response.
    if not status()['recipient_saved']:
        raise IntakeError('이번 테스트의 수신번호가 아직 지정되지 않았습니다.')
    state = console.state()
    if not state['integrations'].get('business_voice'):
        raise IntakeError('Vonage 업무 회선 연결을 완료하세요.')
    release = date.fromisoformat(state['state']['project']['release_after']).isoformat()
    trial = state['integrations'].get('business_voice_mode') == 'trial'
    if trial:
        registered = saved_settings().get('VONAGE_TRIAL_REGISTERED_NUMBER',
                                          os.getenv('VONAGE_TRIAL_REGISTERED_NUMBER', '')).strip()
    def reserve(draft):
        if (draft.get('contact_authorized') is not True or draft.get('owner_calendar_test') is not True
                or draft.get('release', release) != release):
            raise IntakeError('원래 의뢰한 통화 건과 현재 출시일이 일치하는지 확인하세요.')
        if trial and not draft.get('release') and (not registered or draft.get('destination') != registered):
            raise IntakeError('테스트 수신번호 입력 창에서 Vonage 가입 때 등록한 본인 번호를 지정하세요.')
        return {**draft, 'release':release}
    draft = _update(reserve)
    if draft.get('dispatch_status'):
        return {'dispatch_status':draft['dispatch_status'], 'reused':True}
    fields = {k:draft[k] for k in ('request_id','destination','contact','agenda','contact_authorized','owner_calendar_test')}
    receipt = console.post('dial', fields)
    expected = ORDER+'-'+release+'.'+draft['request_id']
    if receipt.get('task_id') != expected or receipt.get('provider') != 'vonage':
        raise IntakeError('발신 접수 원본을 확인할 수 없습니다. 현재 통화의 기록을 조회하세요.')
    stage = receipt.get('status')
    if stage not in {'submitted','dispatching','uncertain'}:
        raise IntakeError('통신사 접수 결과를 확인하세요.')
    _update(lambda current:{**current, 'dispatch_status':stage})
    return {'dispatch_status':stage, 'reused':bool(receipt.get('reused'))}


def collect(console):
    draft = _load()
    if not draft.get('release'):
        raise IntakeError('아직 접수한 테스트 전화가 없습니다.')
    packet = console.state()
    if packet['state']['project']['release_after'] != draft['release']:
        raise IntakeError('발신 후 출시일이 바뀌었습니다. 현재 통화의 원본 기록을 확인하세요.')
    task = ORDER+'-'+draft['release']+'.'+draft['request_id']
    result = console.post('result', {'task_id':task})
    proposal = result.get('proposal') or {}
    calendar = result.get('phone_calendar') or {}
    return {'status':result.get('status'), 'command_id':result.get('command_id'),
            'proposed_at':proposal.get('proposed_at'), 'cost':proposal.get('cost'),
            'order':ORDER, 'calendar_status':calendar.get('status'),
            'operation_id':calendar.get('operation_id'),
            'calendar_verified':bool(calendar.get('external_calendar_verified') is True
                                     and calendar.get('status')=='verified'
                                     and result.get('command_id') and calendar.get('operation_id')==result['command_id'])}


def form():
    import tkinter as tk
    from tkinter import messagebox, ttk
    window = tk.Tk()
    window.title('AX Office · 테스트 수신번호')
    frame = ttk.Frame(window, padding=18)
    frame.grid()
    ttk.Label(frame,text='첫 업무 전화의 수신번호',font=('Malgun Gothic',15,'bold')).grid(row=0,columnspan=2,sticky='w')
    ttk.Label(frame,wraplength=470,justify='left',text='AI가 가능한 일시를 묻고, 등록 시각을 다시 읽은 뒤 Google 캘린더의 비공개 테스트 일정 등록 승인을 별도로 묻습니다. 실제 촬영비 결제나 초대 발송은 없습니다.').grid(row=1,columnspan=2,sticky='w',pady=8)
    fields = []
    for i,(label,value) in enumerate((('본인이 전화를 받아 승인할 테스트 수신번호',''),('상대방 호칭',CONTACT),('통화 목적',AGENDA)),2):
        ttk.Label(frame,text=label).grid(row=i,column=0,sticky='w',pady=4,padx=(0,12))
        var=tk.StringVar(value=value)
        entry=ttk.Entry(frame,textvariable=var,width=36)
        entry.grid(row=i,column=1,sticky='ew')
        if i==2:entry.focus_set()
        fields.append(var)
    confirm=tk.BooleanVar(value=False)
    ttk.Checkbutton(frame,text='제가 직접 받을 위 번호로 테스트 전화 한 통을 걸도록 지정합니다.',
                    variable=confirm).grid(row=5,columnspan=2,sticky='w',pady=10)
    def submit():
        try:
            designate(*(value.get() for value in fields),confirm.get())
        except IntakeError as err:
            return messagebox.showerror('입력 확인',str(err),parent=window)
        except Exception:
            return messagebox.showerror('저장 확인','현재 Windows 사용자 계정에서 수신번호를 저장할 수 없습니다.',parent=window)
        messagebox.showinfo('저장 완료','테스트 수신번호를 저장했습니다. 회선이 준비되면 이 건으로 진행합니다.',parent=window)
        window.destroy()
    ttk.Button(frame,text='이번 통화 수신번호 저장',command=submit).grid(row=6,columnspan=2,sticky='e')
    window.mainloop()


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('action', choices=('form','status','dispatch','collect'), default='form',nargs='?')
    parser.add_argument('--json',action='store_true',help='Status and action results are always JSON.')
    args=parser.parse_args()
    try:
        if args.action=='form':form()
        else:
            result=status() if args.action=='status' else dispatch(Console()) if args.action=='dispatch' else collect(Console())
            print(json.dumps(result, ensure_ascii=False))
    except Exception as err:
        message = str(err) if isinstance(err,IntakeError) else '현재 Windows 계정의 로컬 콘솔과 저장 상태를 확인하세요.'
        print(json.dumps({'error':message}, ensure_ascii=False))
        raise SystemExit(1)
