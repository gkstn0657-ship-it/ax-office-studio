"""Save the operating line for this Windows account, without making a call."""
import argparse
import hashlib
import hmac
import os
import re
import secrets
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import uuid
import call_intake
from business_desk import configured_line, international_number, profile_path, saved_settings, save_settings
from vonage_voice import E164, VoiceError


def _owner_number(draft):
    if not draft:
        return ''
    number = draft.get('destination')
    if (draft.get('release') or draft.get('dispatch_status') or draft.get('owner_calendar_test') is not True
            or draft.get('contact_authorized') is not True or not isinstance(number, str) or not E164.fullmatch(number)):
        raise ValueError('기존 테스트 통화의 접수 상태를 먼저 확인하세요.')
    return number


def reserved_owner_number():
    return _owner_number(call_intake._load())


def _trial_context(env):
    profile = profile_path()
    if profile.exists():
        raise ValueError('이미 저장된 회선 설정이 있습니다. 변경하려면 전화 연결.cmd를 이용하세요.')
    try:
        uuid.UUID(env.get('VONAGE_APPLICATION_ID', ''))
    except ValueError:
        raise ValueError('확인된 Vonage Voice Application ID로 설정창을 다시 여세요.') from None
    key_file = profile.parent/'vonage-voice-app'/'private.pem'
    if not env.get('VONAGE_API_KEY', '').strip() or not key_file.is_file():
        raise ValueError('Vonage Voice Application의 API Key와 개인키 파일을 확인하세요.')
    nonce = env.get('AX_TRIAL_NUMBER_NONCE', '')
    expected = env.get('AX_TRIAL_NUMBER_SHA256', '')
    if not re.fullmatch('[0-9a-fA-F]{32,128}', nonce) or not re.fullmatch('[0-9a-fA-F]{64}', expected):
        raise ValueError('Vonage 대시보드에서 확인한 가입번호 정보로 설정창을 다시 여세요.')
    return key_file, nonce, expected.lower()


def _verify_registered(destination, nonce, expected):
    if not E164.fullmatch(destination) or not destination.startswith('+82') or destination.startswith('+820'):
        raise ValueError('가입 때 등록한 본인 한국 번호를 입력하세요.')
    actual = hashlib.sha256((nonce + ':' + destination).encode('ascii')).hexdigest()
    if not hmac.compare_digest(actual, expected):
        raise ValueError('Vonage 가입 때 등록한 본인 수신번호와 일치하는지 확인하세요.')


def save_owner_trial(signature_secret, number, consent, env):
    if consent is not True:
        raise ValueError('본인이 받을 테스트 전화 한 통에 동의해 주세요.')
    if not isinstance(signature_secret, str) or len(signature_secret.strip()) < 16 or set(signature_secret.strip()) <= {'*','•','●'}:
        raise ValueError('Vonage 대시보드의 Signature Secret을 입력하세요.')
    key_file, nonce, expected = _trial_context(env)
    original = call_intake._load()
    designated = _owner_number(original)
    destination = international_number(number) if number else designated
    if designated and destination != designated:
        raise ValueError('기존에 본인이 지정한 수신번호를 확인하세요.')
    _verify_registered(destination, nonce, expected)
    values = {'VONAGE_APPLICATION_ID':env.get('VONAGE_APPLICATION_ID',''), 'VONAGE_API_KEY':env.get('VONAGE_API_KEY',''),
              'VONAGE_PRIVATE_KEY_FILE':str(key_file),
              'VONAGE_SIGNATURE_SECRET':signature_secret.strip(), 'VONAGE_PUBLIC_BASE_URL':'auto',
              'VONAGE_ACCOUNT_MODE':'trial', 'VONAGE_TRIAL_REGISTERED_NUMBER':destination,
              'VONAGE_ALLOWED_COUNTRY_CODES':'82', 'VONAGE_VOICE_ENABLED':'1',
              'AX_VOICE_OPERATOR_TOKEN':secrets.token_urlsafe(32)}
    configured_line(values).validate(outbound=True)
    published = None

    def save_reserved(current):
        nonlocal published
        if current != original:
            raise ValueError('저장 중 통화 요청이 바뀌었습니다. 설정창을 다시 여세요.')
        draft = current or call_intake._designated_draft({}, destination, call_intake.CONTACT, call_intake.AGENDA)
        try:
            published = save_settings(values, create_only=True)
        except FileExistsError:
            raise ValueError('이미 저장된 회선 설정이 있습니다. 전화 연결.cmd에서 확인하세요.') from None
        return draft

    try:
        call_intake._update(save_reserved)
    except BaseException:
        # Roll back our new profile if storing/committing the encrypted draft fails.
        profile = profile_path()
        if published is not None and profile.exists() and os.path.samestat(published, profile.stat()):
            profile.unlink()
        raise


def owner_trial_form():
    window = tk.Tk()
    window.title('AX Office · 본인 검증 통화 설정')
    try:
        _, nonce, expected = _trial_context(os.environ)
        existing = reserved_owner_number()
        if existing:
            _verify_registered(existing, nonce, expected)
    except (OSError, ValueError, RuntimeError) as exc:
        messagebox.showerror('기존 설정 확인',str(exc) if type(exc) is ValueError else 'Windows의 기존 회선과 통화 상태를 확인하세요.',parent=window)
        window.destroy()
        return
    frame = ttk.Frame(window, padding=22)
    frame.grid()
    ttk.Label(frame,text='본인 검증 통화 설정',font=('Malgun Gothic',16,'bold')).grid(row=0,columnspan=2,sticky='w')
    ttk.Label(frame,text='Vonage 체험 회선으로 한국어 일정 승인 통화를 준비합니다.').grid(row=1,columnspan=2,sticky='w',pady=(6,16))
    ttk.Label(frame,text='Signature Secret').grid(row=2,column=0,sticky='w')
    secret = ttk.Entry(frame,show='*',width=35)
    secret.grid(row=2,column=1,sticky='ew',pady=4)
    secret.focus_set()
    ttk.Label(frame,text='가입 때 등록한 본인 번호').grid(row=3,column=0,sticky='w',padx=(0,10))
    recipient = ttk.Entry(frame,width=35)
    recipient.grid(row=3,column=1,sticky='ew',pady=4)
    if existing:
        recipient.insert(0,'이미 지정한 본인 번호 · 끝자리 ' + existing[-4:])
        recipient.configure(state='readonly')
    consent = tk.BooleanVar(value=False)
    ttk.Checkbutton(frame,text='위 번호에서 제가 직접 받을 테스트 전화 한 통에 동의합니다.',
                    variable=consent).grid(row=4,columnspan=2,sticky='w',pady=12)
    def submit():
        try:
            save_owner_trial(secret.get(), existing or recipient.get().strip(), consent.get(), os.environ)
        except (ValueError, VoiceError) as exc:
            return messagebox.showerror('입력 확인',str(exc),parent=window)
        except Exception:
            return messagebox.showerror('저장 확인','현재 Windows 사용자 계정의 저장 위치와 접근 권한을 확인하세요.',parent=window)
        secret.delete(0,'end')
        messagebox.showinfo('설정 완료','회선과 이번 통화 요청을 현재 Windows 사용자 전용으로 저장했습니다.',parent=window)
        window.destroy()
    ttk.Button(frame,text='이번 테스트 설정 저장',command=submit).grid(row=5,columnspan=2,sticky='e')
    window.mainloop()


def main():
    window = tk.Tk()
    window.title('AX Office · Vonage 업무 회선')
    frame = ttk.Frame(window, padding=22)
    frame.grid(sticky='nsew')
    ttk.Label(frame, text='업무 전화 연결', font=('Malgun Gothic', 16, 'bold')).grid(row=0, columnspan=3, sticky='w')
    ttk.Label(frame, text='Vonage 대시보드의 Voice Application 정보를 입력하세요.').grid(row=1, columnspan=3, pady=10)
    try:
        saved = saved_settings()
    except Exception:
        saved = {}
    fields = {}
    labels = [('VONAGE_APPLICATION_ID','Application ID'),('VONAGE_API_KEY','API Key'),
              ('VONAGE_SIGNATURE_SECRET','Signature Secret'),('VONAGE_PRIVATE_KEY_FILE','개인키 파일'),
              ('VONAGE_PUBLIC_BASE_URL','콜백 주소 (임시 연결은 auto)'),('AX_VOICE_OPERATOR_TOKEN','운영자 암호 (자동 생성 또는 지정)'),
              ('VONAGE_ALLOWED_COUNTRY_CODES','발신 대상 국가번호 (쉼표 구분)')]
    for i, (key, label) in enumerate(labels, 2):
        ttk.Label(frame,text=label).grid(row=i,column=0,sticky='w',pady=4)
        defaults = {'VONAGE_ALLOWED_COUNTRY_CODES':'82', 'VONAGE_PUBLIC_BASE_URL':'auto'}
        value = saved.get(key,os.getenv(key, defaults.get(key,'')))
        if key=='AX_VOICE_OPERATOR_TOKEN' and not value:
            value=secrets.token_urlsafe(32)
        fields[key] = tk.StringVar(value=value)
        ttk.Entry(frame,textvariable=fields[key],width=42,
            show='*' if key in ('VONAGE_API_KEY','VONAGE_SIGNATURE_SECRET','AX_VOICE_OPERATOR_TOKEN') else '').grid(row=i,column=1)
        if key == 'VONAGE_PRIVATE_KEY_FILE':
            def choose():
                path = filedialog.askopenfilename(parent=window,title='Vonage 애플리케이션 개인키 선택')
                if path:
                    fields['VONAGE_PRIVATE_KEY_FILE'].set(path)
            ttk.Button(frame,text='선택',command=choose).grid(row=i,column=2)
    mode = saved.get('VONAGE_ACCOUNT_MODE', os.getenv('VONAGE_ACCOUNT_MODE', 'application'))
    trial = tk.BooleanVar(value=mode=='trial')
    trial_number = tk.StringVar(value=saved.get('VONAGE_TRIAL_REGISTERED_NUMBER',
                                                 os.getenv('VONAGE_TRIAL_REGISTERED_NUMBER', '')))
    row = len(labels) + 2
    ttk.Label(frame,text='가입 때 등록한 본인 번호').grid(row=row+1,column=0,sticky='w')
    entry = ttk.Entry(frame,textvariable=trial_number,width=42,show='*')
    entry.grid(row=row+1,column=1)
    def select_mode():
        entry.configure(state='normal' if trial.get() else 'disabled')
    ttk.Checkbutton(frame,text='충전 전 Vonage 체험 계정임을 확인했습니다. 가입 때 등록한 본인 번호로만 시험합니다.',
                    variable=trial,command=select_mode).grid(row=row,columnspan=3,sticky='w',pady=8)
    select_mode()
    def save():
        values = {key:value.get().strip() for key,value in fields.items()}
        try:
            values['VONAGE_ACCOUNT_MODE'] = 'trial' if trial.get() else 'application'
            values['VONAGE_TRIAL_REGISTERED_NUMBER'] = international_number(trial_number.get().strip()) if trial.get() else ''
            save_settings({**values,'VONAGE_VOICE_ENABLED':'1'})
        except Exception as exc:
            messagebox.showerror('입력 확인',str(exc) if type(exc).__name__ in ('VoiceError','ValueError') else '설정 저장 위치와 Windows 계정을 확인하세요.',parent=window)
            return
        messagebox.showinfo('저장 완료','현재 Windows 사용자 전용으로 저장했습니다. 콘솔에서 연결 상태를 다시 확인하세요.',parent=window)
        window.destroy()
    ttk.Button(frame,text='이 Windows 계정에 저장',command=save).grid(row=row+2,columnspan=3,sticky='e',pady=12)
    window.mainloop()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--owner-trial',action='store_true',help='Open native one-time setup for the verified signup number.')
    if parser.parse_args().owner_trial:
        owner_trial_form()
    else:
        main()
