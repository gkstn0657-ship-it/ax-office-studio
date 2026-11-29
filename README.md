# AX Office · 한국어 일정 비서

루멘 미니 출시가 연기된 상황에서 AI 비서가 촬영팀과 일정을 조율합니다. 한국어로 비용과 날짜를 확인하고 담당자가 승인한 시간에 일정을 반영합니다. [공개 사이트](https://ax-studio-office-lab.dewy-squid-3972.chatgpt.site) · [73초 시연](https://ax-studio-office-lab.dewy-squid-3972.chatgpt.site/#film) · [가상 통화 체험](https://ax-studio-office-lab.dewy-squid-3972.chatgpt.site/#experience)

**다른 PC에서 이어서 작업하려면 [Codex 인계 문서](docs/CODEX-HANDOFF.md)를 먼저 여세요.** 새 대화에 붙여 넣을 첫 메시지, 마지막 검증 결과, 남은 실통화 한 건의 실행·판정 절차가 들어 있습니다.

| 실행할 작업 | 위치 | 확인할 결과 |
|---|---|---|
| 공개 웹 시뮬레이션 | `studio/` | 업체와 발주서를 고르고 대화·승인·거절한 뒤 가상 촬영 일정을 다시 읽습니다. |
| 로컬 운영 콘솔 | `office/` | 한국어 통화 연습과 발주서별 업무대장을 사용합니다. Vonage를 연결하면 지정한 상대에게 발신할 수 있습니다. |
| 시연 영상과 한국어 자막 | `studio/media/` | H.264 영상과 한국어 WebVTT가 웹사이트와 함께 재생됩니다. |
| 시연 영상 다시 만들기 | [film](film/README.md) | 실제로 촬영한 화면과 한국어 음성으로 영상을 다시 편집하거나 체험을 재촬영합니다. |
| 브라우저 검증 | [qa](qa/README.md) | PC와 모바일 화면에서 영상 재생과 가상 일정 승인·거절을 확인합니다. |
| 이전 작업환경 복구 | [recovery](recovery/README.md) | 10개 프로젝트 원본과 검증 커밋을 조회하고, 보존된 검색 평가 패치와 노트북 전원 설정을 새 PC에서 적용할 수 있습니다. |
| 배포 설계와 공개 검증 | `docs/` | 공개 URL에서 재생한 영상, 일정 변경 결과, 디자인·배포 기록을 확인합니다. |

## 홈페이지 디자인 레퍼런스

- **크몽**에서 서비스의 목적과 다음 행동을 한 화면에 보여주는 구성을 참고했습니다. AX 첫 화면에는 대표 사례인 ‘루멘 미니 출시 연기’와 **가상 통화 체험하기** 버튼을 함께 배치했습니다. [크몽 웹사이트 개발](https://kmong.com/category/601)
- **위시켓**에서 프로젝트의 배경을 설명하고 결과를 보여주는 사례 구성을 참고했습니다. 방문자는 영업 시연은 유지하고 외주 촬영만 미루는 이유를 읽은 뒤, 직접 통화에 답하고 변경 일정을 승인하거나 거절할 수 있습니다. [위시켓 파트너 포트폴리오](https://www.wishket.com/partners/wishket-portfolio/264803/)

코발트색 수화기 이미지는 AX용으로 제작했습니다. 옅은 회색 배경에 남색 본문을 쓰고, 체험 버튼과 선택한 항목에는 수화기와 같은 코발트색을 적용했습니다. [디자인 결정과 화면 구성](docs/설계와-배포.md#디자인-결정)

## 새 Windows PC에서 시작하기

GitHub에서 이 비공개 저장소를 복제할 권한이 있는 계정으로 로그인한 뒤 원하는 폴더에 복제하세요. 다음 명령은 저장소 루트의 PowerShell에서 실행합니다. 운영 콘솔은 Python 3.12 64비트의 기본 구성(Tk와 pip 포함), 웹사이트는 Node.js 22 이상을 사용합니다. [Python for Windows](https://www.python.org/downloads/windows/) · [Node.js](https://nodejs.org/en/download)

```powershell
git clone https://github.com/gkstn0657-ship-it/ax-office-studio.git
cd ax-office-studio
```

```powershell
.\setup.cmd
.\office.cmd
```

`setup.cmd`는 저장소 안의 `.venv`에 지정한 패키지 버전을 설치합니다. `py`와 `python`이 PATH에 없으면 실행 전에 `$env:AX_PYTHON`에 사용할 `python.exe`의 전체 경로를 지정하세요. 운영 콘솔은 [로컬 업무 화면](http://127.0.0.1:8765)에서 열리고 [운영 현황](http://127.0.0.1:8765/status)에서 통화·승인·Google 원본 재조회 단계를 확인할 수 있습니다.

다른 PowerShell에서 `.\studio.cmd`를 실행하면 공개 사이트와 같은 소스를 빌드합니다. [로컬 스튜디오](http://127.0.0.1:8788)에서 직접 체험하거나 영상을 재생하세요. 웹 체험에는 Vonage·Google 계정이 필요하지 않습니다. 영상과 첫 안내 음성은 저장소에 포함되어 있습니다. 운영 콘솔에서 한국어 음성 합성을 쓰려면 Windows 설정의 언어·음성에서 한국어 음성 팩을 설치하세요.

기본 로컬 포트는 운영 콘솔 8765, 전화 콜백 8766, 웹 체험 8788입니다. 사용 중인 포트가 있다면 운영 콘솔과 전화 명령을 실행할 때마다 동일한 `AX_CONSOLE_PORT`, `AX_CALLBACK_PORT`를 지정하세요. 웹 체험 포트는 `AX_PREVIEW_PORT`로 지정합니다. 프로그램은 `127.0.0.1`에 바인딩합니다.

## 실제 전화와 Google Calendar

1. **전화 회선.** Vonage 대시보드에서 이 PC에 사용할 Voice Application과 해당 개인키를 준비하고 Voice의 **Use signed webhooks**를 켭니다. 개인키는 저장소 밖에 보관합니다. `office/전화 연결.cmd`를 열고 Application ID, API key, Signed Webhooks의 Signature secret, 해당 개인키 파일을 지정합니다. 체험 계정이면 체크박스를 선택하고 Vonage 가입 때 인증한 본인 번호를 저장하세요. 일반 업무 회선은 Voice Application에 배정된 발신번호가 필요합니다. [Vonage 회선 설정](office/Vonage%20전화%20연결.md) · [Vonage 체험 발신 조건](https://developer.vonage.com/en/voice/voice-api/getting-started?lang=using-dashboard)
2. **콜백.** 설정창의 `auto`는 설치된 `cloudflared`를 사용해 전화 콜백 전용 HTTPS 주소를 준비합니다. Windows에서 `winget install --id Cloudflare.cloudflared --exact`로 설치할 수 있습니다. 장기 운영에서는 해당 콜백 리스너에 연결한 고정 HTTPS 주소를 지정하세요. [Cloudflare 설치 안내](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/downloads/)
3. **Google 연결.** 독립 실행 시 `office/Google 일정 연결.cmd`를 열어 Google Calendar API를 활성화한 데스크톱 OAuth 클라이언트 JSON 파일을 선택하고 본인 계정에서 일정 권한을 승인합니다. Codex의 Google Calendar 연결을 사용할 때는 새 PC에서 계정과 쓰기 가능한 기본 캘린더를 확인한 다음 `.\office\run.cmd calendar_handoff.py bind`로 이 작업 폴더의 캘린더 대상을 지정하세요. 이 명령은 로컬 바인딩 파일만 만듭니다. [Google 데스크톱 OAuth](https://developers.google.com/identity/protocols/oauth2/native-app)
4. **테스트 한 통.** `office/테스트 수신번호 입력.cmd`에서 직접 받을 번호를 지정하고 한 통에 동의합니다. `.\office\run.cmd call_intake.py status`로 확인한 후 `.\office\run.cmd call_intake.py dispatch`를 실행합니다. 실제 발신에는 Vonage 계정의 요금과 목적지 제한이 적용됩니다.
5. **음성 승인과 원본 확인.** 전화를 받아 가능한 날짜와 시간을 말하고, 비서가 읽어 주는 시간을 확인하세요. Google 등록까지 원하면 별도로 “일정 등록을 승인합니다”라고 답합니다. 통화가 끝나면 `.\office\run.cmd call_intake.py collect`로 서명된 결과를 가져옵니다. 데스크톱 OAuth 경로는 Google 원본을 읽어 결과를 표시합니다. Codex 경로에서는 연결한 에이전트가 `calendar_handoff.py pending`과 `claim`의 지시에 따라 승인 건을 처리하고, Google에서 **다시 읽은 원본**을 `record`에 전달합니다. 최종 결과는 운영 현황에서 확인하세요.

실제 발신번호·수신번호·서명 비밀·OAuth 토큰은 각 PC에서 구성합니다. Windows DPAPI 설정은 로그인한 사용자와 기기에 귀속됩니다. 새 복제본은 새 업무대장으로 시작합니다. 실제 통화 원장과 승인·재조회 이력은 기존 PC의 `office/data/`에 있고, Vonage 설정과 테스트 수신번호는 해당 Windows 사용자의 `%LOCALAPPDATA%\AXOffice`에 있습니다. 새 PC에서 이미 진행 중인 통화를 그대로 재발신하면 다른 요청이 생길 수 있으므로 원래 통화의 처리 상태를 먼저 확인하세요.

**새 PC용 Vonage 키 발급.** 기존 앱의 개인키에 접근할 수 없다면 대시보드의 **Applications → Create a new application**으로 별도의 Voice 앱을 만드세요. **Generate public and private key**로 받은 개인키 파일을 사용자 전용 폴더에 저장하고 Voice와 서명된 웹훅을 활성화합니다. 기존 앱의 공개키를 교체하면 이전 PC의 서명 인증이 중단됩니다. 일반 설정창은 새 앱의 ID와 키를 직접 지정할 수 있습니다. `전화 연결.cmd --owner-trial`은 이미 해당 PC의 앱 키 파일·가입번호 대조 정보를 준비한 운영자용 단축 경로입니다. 새 복제본에서는 위의 일반 설정창과 수신번호 입력창을 사용하세요.

## 변경 후 검증과 배포

```powershell
.\office\run.cmd -m unittest discover -s tests
Push-Location studio
node --test
node build.mjs
Pop-Location
```

웹 빌드는 `studio/dist/server/index.js`와 `studio/dist/.openai/hosting.json`을 생성합니다. 기존 운영 사이트에 게시할 때는 해당 Sites 프로젝트에 접근할 수 있는 계정으로 `studio/` 소스를 동기화한 뒤 같은 빌드로 새 버전을 저장·배포하세요. GitHub에 소스를 푸시하는 작업과 운영 사이트 게시 작업은 별도로 실행됩니다. [사이트 설계·배포 기록](docs/설계와-배포.md)
