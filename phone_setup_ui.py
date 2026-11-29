"""One local window for provider inputs; no actual phone call button."""
import threading
import tkinter as tk
from tkinter import messagebox, ttk

from phone_setup import (FIELDS, PhoneTunnel, SetupError, owned_voice_numbers,
                         read_saved_settings, save_settings)


def main():
    root = tk.Tk()
    root.title("AX Office · 전화 연결")
    root.geometry("760x600")
    root.minsize(700, 560)
    root.option_add("*Font", "{맑은 고딕} 10")
    frame = ttk.Frame(root, padding=22)
    frame.pack(fill="both", expand=True)
    ttk.Label(frame, text="전화 연결", font=("맑은 고딕", 18, "bold")).grid(row=0, column=0, columnspan=3, sticky="w")
    ttk.Label(frame, text="값은 이 PC에서만 입력하세요. 저장하거나 연결해도 전화는 걸리지 않습니다.", wraplength=680).grid(row=1, column=0, columnspan=3, sticky="w", pady=(8, 18))
    fields = {name: tk.StringVar() for name in FIELDS}
    consent = tk.BooleanVar(value=False)
    status = tk.StringVar(value="계정 정보와 동의한 테스트 수신 번호를 입력하세요.")
    tunnel = PhoneTunnel()
    labels = [("TWILIO_ACCOUNT_SID", "Twilio Account SID"), ("TWILIO_AUTH_TOKEN", "Twilio Auth Token"),
              ("TWILIO_TEST_TO_NUMBER", "테스트 수신 번호"), ("TWILIO_FROM_NUMBER", "기존 발신 번호"),
              ("PUBLIC_HTTPS_BASE_URL", "공개 HTTPS 주소")]
    for row, (key, label) in enumerate(labels, 2):
        ttk.Label(frame, text=label).grid(row=row, column=0, sticky="w", pady=7)
        entry = ttk.Entry(frame, textvariable=fields[key], width=46,
                          show="●" if key == "TWILIO_AUTH_TOKEN" else "")
        entry.grid(row=row, column=1, sticky="ew", padx=(16, 8), pady=7)
    frame.columnconfigure(1, weight=1)
    ttk.Label(frame, text="번호는 +국가번호 형식입니다. 예: +82…  ·  주소가 없으면 아래 임시 연결을 선택하세요.", wraplength=680).grid(row=7, column=0, columnspan=3, sticky="w", pady=(2, 12))
    ttk.Checkbutton(frame, text="수신자가 테스트 전화에 동의한 단일 번호임을 확인했습니다.", variable=consent).grid(row=8, column=0, columnspan=3, sticky="w", pady=5)

    def values():
        return {key: value.get() for key, value in fields.items()}

    def failure(exc):
        status.set(str(exc) if isinstance(exc, SetupError) else "연결 작업을 완료하지 못했습니다. 인증값은 표시하지 않았습니다.")

    def busy(work, done):
        status.set("확인하고 있습니다…")
        def run():
            try:
                result = work()
                root.after(0, lambda: done(result))
            except Exception as exc:
                root.after(0, lambda error=exc: failure(error))
        threading.Thread(target=run, daemon=True).start()

    def choose_number(numbers):
        if not numbers:
            status.set("이 계정에서 음성 발신 가능한 기존 번호를 찾지 못했습니다. 번호 구매나 계정 생성은 하지 않았습니다.")
        elif len(numbers) == 1:
            fields["TWILIO_FROM_NUMBER"].set(numbers[0])
            status.set("기존 음성 번호 하나를 선택했습니다. 수신 번호와 주소를 확인한 뒤 저장하세요.")
        else:
            dialog = tk.Toplevel(root)
            dialog.title("기존 발신 번호 선택")
            selection = tk.StringVar()
            ttk.Label(dialog, text="계정의 기존 음성 번호 중 하나를 선택하세요.").pack(padx=20, pady=12)
            menu = ttk.Combobox(dialog, textvariable=selection, values=numbers, state="readonly", width=28)
            menu.pack(padx=20, pady=8)
            menu.current(0)
            def select():
                fields["TWILIO_FROM_NUMBER"].set(selection.get())
                dialog.destroy()
                status.set("기존 발신 번호를 선택했습니다.")
            ttk.Button(dialog, text="선택", command=select).pack(padx=20, pady=12)
            dialog.transient(root)
            dialog.grab_set()

    def lookup():
        sid, token = fields["TWILIO_ACCOUNT_SID"].get().strip(), fields["TWILIO_AUTH_TOKEN"].get().strip()
        busy(lambda: owned_voice_numbers(sid, token), choose_number)

    ttk.Button(frame, text="발신 번호 확인", command=lookup).grid(row=5, column=2, sticky="e")

    def save():
        try:
            result = save_settings(values(), consent_confirmed=consent.get())
            if result["missing_fields"]:
                status.set("PC에 저장했습니다. 발신 번호 또는 공개 HTTPS 연결이 아직 필요합니다. 전화는 걸리지 않았습니다.")
            elif not consent.get():
                status.set("PC에 저장했습니다. 수신자 동의 확인 전에는 실제 발신이 비활성화됩니다.")
            else:
                status.set("PC에 저장했습니다. AX Office가 설정을 불러오면 테스트 전화 버튼으로 직접 발신할 수 있습니다.")
        except Exception as exc:
            failure(exc)

    def started(url):
        fields["PUBLIC_HTTPS_BASE_URL"].set(url)
        save()
        status.set("8766 전화 콜백만 임시 연결했습니다. 통화 중에는 이 창을 유지하세요. 이 연결로는 운영 화면을 열 수 없습니다.")

    def start_tunnel():
        snapshot, approved = values(), consent.get()
        try:
            # Seal credentials first; do not start with an empty/unvalidated profile.
            save_settings(snapshot, consent_confirmed=approved)
        except Exception as exc:
            failure(exc)
            return
        busy(lambda: tunnel.start(snapshot, consent_confirmed=approved), started)

    def stop_tunnel():
        active_url = tunnel.url
        tunnel.stop()
        if active_url and fields["PUBLIC_HTTPS_BASE_URL"].get() == active_url:
            fields["PUBLIC_HTTPS_BASE_URL"].set("")
            try:
                save_settings(values(), consent_confirmed=consent.get())
            except Exception:
                pass
        status.set("임시 콜백 연결을 중지했습니다. 실제 발신을 다시 사용하려면 공개 주소가 필요합니다.")

    controls = ttk.Frame(frame)
    controls.grid(row=9, column=0, columnspan=3, sticky="w", pady=(18, 10))
    start_button = ttk.Button(controls, text="임시 HTTPS 연결", command=start_tunnel)
    start_button.pack(side="left", padx=(0, 8))
    if not tunnel.executable:
        start_button.state(["disabled"])
    ttk.Button(controls, text="임시 연결 중지", command=stop_tunnel).pack(side="left", padx=(0, 8))
    ttk.Button(controls, text="PC에 저장", command=save).pack(side="left")
    relay_note = ("기존 cloudflared로 계정·도메인 없이 테스트 주소를 만듭니다. 새 소프트웨어를 설치하지 않습니다."
                  if tunnel.executable else "설치된 cloudflared가 없어 임시 연결은 꺼져 있습니다. 이미 가진 공개 HTTPS 주소를 입력할 수 있습니다.")
    ttk.Label(frame, text=relay_note, wraplength=680).grid(row=10, column=0, columnspan=3, sticky="w", pady=8)
    ttk.Label(frame, textvariable=status, wraplength=680, foreground="#145444").grid(row=11, column=0, columnspan=3, sticky="w", pady=12)
    ttk.Label(frame, text="통화·번호 구매·계정 생성·결제는 이 창에서 실행하지 않습니다. 설정은 현재 Windows 사용자만 여는 암호화 파일에 보관합니다.", wraplength=680).grid(row=12, column=0, columnspan=3, sticky="w", pady=10)

    try:
        existing = read_saved_settings()
        if existing:
            for key, value in existing["values"].items():
                fields[key].set(value)
            consent.set(existing["consent_confirmed"])
            status.set("이 Windows 계정에 저장한 설정을 불러왔습니다. 실제 전화는 걸리지 않았습니다.")
    except SetupError as exc:
        failure(exc)

    def close():
        if tunnel.process:
            stop_tunnel()
        fields["TWILIO_AUTH_TOKEN"].set("")
        root.destroy()
    root.protocol("WM_DELETE_WINDOW", close)
    root.mainloop()


if __name__ == "__main__":
    main()
