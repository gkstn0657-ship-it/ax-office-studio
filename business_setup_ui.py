"""Save the operating line for this Windows account, without making a call."""
import os
import secrets
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from business_desk import international_number, saved_settings, save_settings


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
    main()
