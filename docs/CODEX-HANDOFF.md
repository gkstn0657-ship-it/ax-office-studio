# 다른 Windows PC에서 AX 일정 비서 이어가기

다음 작업은 **본인이 받을 전화 한 통에서 한국어로 촬영 일정을 정하고, 음성으로 승인한 시각이 Google Calendar 원본에 반영됐는지 확인하는 것**이다. 웹 시연과 자동 테스트는 통과했다. 2026-11-30 KST 인계 시점까지 실제 발신과 이 경로로 등록·검증한 Google 일정은 각각 **0건**이다.

## 새 Codex 대화의 첫 메시지

> 비공개 저장소 https://github.com/gkstn0657-ship-it/ax-office-studio 의 main에서 AX 일정 비서 작업을 이어가 줘. 현재 작업 폴더와 미커밋 변경을 먼저 확인하고, 로컬 사본이 없으면 새 폴더에 복제해. docs/CODEX-HANDOFF.md를 읽고 설치와 테스트부터 직접 진행해. 이전 PC에서 같은 전화가 이미 접수됐는지 확인한 뒤, 내 테스트 한 통의 한국어 음성 승인과 Google Calendar 원본 재조회까지 검증해. 내가 해야 할 로그인·로컬 비밀값 입력·수신번호 지정은 한 번에 알려줘. 통화 결과가 불확실하면 기존 건을 조회해. 마지막에 확인한 결과와 남은 일을 이 문서에 갱신해 줘.

## 어디까지 확인했나

| 항목 | 2026-11-30에 확인한 상태 | 다시 확인할 곳 |
|---|---|---|
| 코드 | 비공개 GitHub에서 `main`의 `8a785ea`를 새 폴더에 복제했다. Windows 운영 앱 테스트 206개, 웹 테스트 23개와 웹 프로덕션 빌드가 통과했다. 이 해시는 인계 전 코드의 검증 기준이다. | [검증 기준 커밋](https://github.com/gkstn0657-ship-it/ax-office-studio/commit/8a785ea5642203b2f825543c6d74b6694e1ab2b2) |
| 공개 체험 | 1440px에서 승인, 390px에서 거절을 실행하고 새로고침 후 가상 일정을 재조회했다. 73.4초 영상, 여섯 장면, 한국어 자막 14개를 확인했다. | [공개 체험](https://ax-studio-office-lab.dewy-squid-3972.chatgpt.site/#experience) · [시연 영상](https://ax-studio-office-lab.dewy-squid-3972.chatgpt.site/#film) · [영상 검증 기록](evidence/영상-공개검증.json) |
| 실전화 | 이전 PC에서 Vonage Voice API에 서명된 조회가 HTTP 200으로 응답했다. 마지막 점검 때 회선 서명 비밀값과 테스트 수신번호 저장이 남아 있었다. 실제 전화기에서의 한국어 음질·인식은 다음 통화에서 확인한다. | [Vonage 조회 기록](evidence/Vonage-앱-인증.json) · [회선 설정](../office/Vonage%20전화%20연결.md) |
| Google Calendar | 이전 PC의 Codex 연결에서 기본 캘린더 쓰기 권한을 확인했다. 승인된 실제 통화로 생성·변경된 일정의 외부 재조회는 남아 있다. | [통화 결과 수집 코드](../office/call_intake.py) · [캘린더 처리 코드](../office/phone_calendar.py) |

## 1. 새 PC에 설치하고 기준 테스트 실행

Windows에 Git, Python 3.12 64비트(Tk·pip 포함), Node.js 22 이상을 준비한다. PowerShell에서 비공개 저장소 권한이 있는 계정으로 복제한다. GitHub CLI를 사용하는 PC에서는 필요할 때 `gh auth login --hostname github.com --web`, `gh auth setup-git --hostname github.com`을 실행한다. 이미 작업 폴더가 있으면 그곳에서 `git status --short --branch`로 기존 변경부터 확인한다.

```powershell
git clone https://github.com/gkstn0657-ship-it/ax-office-studio.git
cd ax-office-studio
git status --short --branch
git rev-parse HEAD
.\setup.cmd
.\office\run.cmd -m unittest discover -s tests -q
Push-Location studio
node --test
node build.mjs
Pop-Location
```

각 명령의 종료 코드가 0인지 확인한다. 같은 저장소 루트에서 `.\office.cmd`를 실행하면 운영 콘솔이 열린다. 다른 PowerShell에서 `.\studio.cmd`를 실행하면 웹 체험이 열린다.

| 접속 위치 | 용도 |
|---|---|
| [운영 현황](http://127.0.0.1:8765/status) | 실제 전화와 승인 결과를 확인한다. 기본 콜백 포트는 8766이다. 이전 노트북에서 사용한 콘솔 8767·콜백 8768은 그 PC의 설정이다. 포트를 바꿀 때는 콘솔과 전화 명령을 실행하는 모든 창에 같은 `AX_CONSOLE_PORT`, `AX_CALLBACK_PORT`를 지정한다. |
| [로컬 웹 체험](http://127.0.0.1:8788) | 브라우저에서 가상 발주서·통화·승인·거절을 시연한다. 이 화면의 일정은 시뮬레이션 안에 저장된다. |

한국어 음성 문제를 이어서 조사할 때는 증상이 난 경로를 먼저 확인한다. 전화기에서 재생하는 안내와 음성 인식은 Vonage의 `ko-KR` 설정을 사용한다. 로컬 콘솔의 음성 연습에는 Windows 한국어 음성 팩이 필요하다. 공개 시연의 한국어 영상·자막은 `studio/media/`에 들어 있다. [전화 음성 처리](../office/vonage_voice.py) · [Windows 음성 합성](../office/local_tts.py)

## 2. 실제 전화를 걸기 전에 한 번에 준비할 것

Codex가 도구 설치, 콘솔 실행, 캘린더 접근과 처리 상태 조회를 맡는다. **계정 로그인, 로컬 설정창의 비밀값 입력, 수신번호 지정·동의와 전화 응답**은 본인이 한다. 복제할 때마다 새 업무대장이 생기므로 이전 PC의 운영 현황 또는 Vonage 통화 기록에서 이 테스트가 이미 접수됐는지 확인한다. 새 PC의 빈 원장만으로는 이전 발신 여부를 알 수 없다.

1. **Vonage.** [전화 연결 창](../office/전화%20연결.cmd)에서 Voice Application ID, API key, Signed Webhooks의 **Signature secret**, 해당 앱의 개인키 파일, 운영자 암호(16자 이상)를 지정한다. 앱의 **Use signed webhooks**를 켠다. 체험 계정은 가입 때 인증한 본인 번호를 사용하고 남은 크레딧과 목적지 발신 가능 여부를 계정에서 확인한다. 사업체에 전화하는 운영 회선은 앱에 배정한 발신번호와 목적지 권한이 필요하다. 서명 비밀과 개인키는 로컬 창에서만 다룬다.
2. **콜백.** 설정창에서 `auto`를 쓰려면 `winget install --id Cloudflare.cloudflared --exact`로 설치한다. 이미 운영 중인 전용 콜백 HTTPS 주소가 있으면 그것을 지정한다. 통화를 수집할 때까지 콘솔과 콜백을 켜 둔다.
3. **Google.** Codex의 Google Calendar 연결에서 로그인 계정과 기본 캘린더의 쓰기 권한을 확인하고 `.\office\run.cmd calendar_handoff.py bind`를 실행한다. 이 명령은 로컬에 대상만 저장한다. 독립 데스크톱 OAuth를 쓸 경우 [Google 일정 연결 창](../office/Google%20일정%20연결.cmd)에서 Calendar API를 활성화한 데스크톱 OAuth 클라이언트 JSON을 선택하고 본인이 권한을 승인한다. 이번 검증에 사용할 연결 방식 하나를 정한다.
4. **수신번호.** [테스트 수신번호 입력 창](../office/테스트%20수신번호%20입력.cmd)에서 본인이 받을 번호와 한 통 발신 동의를 저장한다. 체험 회선에서는 1번에 등록한 번호와 같아야 한다. [발주서 AX-PO-1128의 테스트 경로](../office/call_intake.py)를 사용한다.

기존 PC의 `office/data/`에는 통화·승인 원장이 있고 `%LOCALAPPDATA%\AXOffice`에는 해당 Windows 사용자로 암호화한 설정이 있다. 새 PC에서는 현지 사용자로 설정한다. Git에 올리는 검증 기록에는 수신번호, 비밀값, 토큰, 일정 원문을 넣지 않는다.

## 3. 한 통의 승인부터 Google 원본 재조회까지

다음 명령은 저장소 루트에서 실행한다. 먼저 `.\office\run.cmd call_intake.py status`를 확인한다. 본인이 한 통에 동의했고 `recipient_saved: true`, `dispatch_attempted: false`이며 이전 PC에서도 같은 건의 접수가 없음을 확인한 시점에만 발신한다.

```powershell
.\office\run.cmd call_intake.py dispatch
```

1. **전화에서** 비서의 한국어 안내를 듣고 변경된 출시일 이후의 촬영 날짜와 시간을 말한다. 비서가 되읽은 시각이 맞는지 답한다. 캘린더 반영에 동의할 때 별도로 **“일정 등록을 승인합니다”**라고 말한다. 날짜를 잘못 알아들으면 통화에서 바로잡는다. 음질·날짜 인식·되읽기 결과를 기록한다.
2. **통화 후** `.\office\run.cmd call_intake.py collect`로 서명된 통화 결과를 가져온다. `dispatch_attempted: true`, `dispatching`, `submitted`, `uncertain` 또는 응답 유실이 보이면 원래 PC의 같은 통화 기록에서 수집·조회한다. 새 복제본에서 다시 거는 경우에는 별도의 전화가 발생할 수 있다. 거절했거나 캘린더 승인이 없으면 그 결과를 기록하고 종료한다.
3. **데스크톱 OAuth** 경로에서는 앱이 Google 반영과 원본 재조회를 수행한다. **Codex 연결** 경로에서는 아래 표대로 처리한 뒤 다시 `collect`한다.

| Codex 연결에서 할 일 | 실행과 판정 |
|---|---|
| 승인 건 찾기 | `.\office\run.cmd calendar_handoff.py pending`에서 이번 통화의 `operation_id`를 찾는다. PowerShell 변수 `$op`에 그 값을 담고 `.\office\run.cmd calendar_handoff.py claim $op`를 실행한다. |
| 쓰기 전 원본이 필요한 경우 | `read_before_update`가 나오면 반환된 ID로 Google 일정을 읽는다. 그 원본 JSON을 UTF-8 표준입력으로 `.\office\run.cmd calendar_handoff.py claim $op --before`에 전달한다. |
| 승인 건 반영 | `create_once` 또는 `update_once`이면 출력의 `args`로 해당 Google Calendar 도구를 한 번 호출한다. `read_existing`이나 `search_existing`이면 출력의 ID나 검색 표식으로 이미 처리한 일정을 찾는다. 응답을 잃은 경우에도 같은 건을 먼저 재조회한다. |
| 결과 확정 | Google의 일정 단건 조회로 **새로 읽은 원본 JSON**을 UTF-8 표준입력으로 `.\office\run.cmd calendar_handoff.py record $op`에 전달한다. `record` 결과에서 `status: verified`와 `external_calendar_verified: true`를 확인한다. 생성 응답이나 손으로 만든 JSON으로 이를 대신할 수 없다. |

PowerShell에서 Google 단건 조회 응답의 일정 JSON 문자열을 `$eventJson`에 담았다면 다음과 같이 전달한다. `--before` 단계에서도 같은 UTF-8 전달 방식을 사용한다.

```powershell
$OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$eventJson | .\office\run.cmd calendar_handoff.py record $op
.\office\run.cmd call_intake.py collect
```

**완료 조건**은 같은 통화의 `collect` 결과에서 `command_id`와 `operation_id`가 같고 `calendar_verified: true`이며, Google에서 다시 읽은 시작 시각이 전화에서 승인한 한국 시각과 일치하는 것이다. 작업 보고에는 검사 시각(KST), 실제 발신 건수, 승인·재조회 결과와 다음 미완료 단계만 남긴다.

## 웹·영상 또는 이전 프로젝트 복구를 이어갈 때

| 작업 | 다음 행동 |
|---|---|
| 웹·영상 수정과 배포 | 웹 소스는 `studio/`, 영상 편집·재촬영은 `film/`에 있다. 변경 후 위 테스트와 빌드를 실행한다. `qa/`에서 `npm.cmd ci`, `npx.cmd playwright install chromium`, `npm.cmd test -- https://ax-studio-office-lab.dewy-squid-3972.chatgpt.site` 순으로 실행하면 공개 웹의 승인·거절·영상·자막을 검증한다. 수정본을 공개하려면 기존 Sites 프로젝트에 새 버전을 배포한 후 같은 공개 주소에서 다시 검사한다. [영상 제작](../film/README.md) · [브라우저 검증](../qa/README.md) · [설계 및 배포 기록](설계와-배포.md) |
| Git 프로젝트 10개 | 11월 30일에 공개 5개·비공개 5개의 기본 브랜치와 커밋을 확인했다. 개별 소스는 각 원본 저장소에서 받는다. 루트에서 `py -3 recovery/clone_projects.py --clone ../Recovered-Projects`를 실행하면 새 폴더에 실행 시점의 기본 브랜치를 복제한다. 당시 커밋과 대조하려면 목록을 사용한다. [10개 프로젝트와 SHA](../recovery/projects.json) · [복구 절차](../recovery/README.md) |
| Hybrid 미커밋 변경 | 예전 `master 48161fdf`의 `RESULTS.md`가 수정된 상태였다. 최신 원격 사본 `d1a65397`과 별도로 보존했다. 복구 절차의 별도 검토용 폴더에서 패치를 적용하고 결과 blob `ea41c527`로 검증한다. [보존한 패치](../recovery/hybrid-RESULTS-uncommitted.patch) |
| 전체 백업·이전 Codex 대화 | 이전 PC의 `.codex/sessions`와 전체 복구 묶음은 아직 확보하지 못했다. Drive의 `all_project.zip`(1,099,912,767바이트)은 커넥터 다운로드가 HTTP 413으로 중단되어 내부 미검사 상태다. 외장 디스크·Downloads·Documents·OneDrive·Windows.old에서 `CODEX-RESTORE-20261128`, `codex-work.zip.gpg`, `SHA256SUMS.txt`를 찾는다. 묶음을 확보하면 `START-HERE.txt`에 따라 SHA-256을 검증하고 빈 폴더에 푼다. 키는 로컬 파일로 지정한다. 현재 대화를 보존한 뒤 묶음의 `Import-CodexSessions.ps1`로 미리보기·병합하고 복원된 대화 하나를 연다. Git 이력에는 묶음의 `restore_project_git.py`를 사용한다. |
| Cream 운영 데이터 | 보존한 CSV 두 개의 최근 스캔은 2026-07-05다. 이전 PC의 `Desktop/Cream` 하위 폴더나 `Cream-private-state-20261122-final.zip`에서 11월 날짜별 상품탐색결과, `kream-runs/agent-teams`, 네이버 수집 원장, `runs/team-board/board.sqlite3`를 찾는다. DB 확보 후 복사본에서 SQLite 무결성과 최근 결과 날짜를 검사한다. 자동 수집 재가동은 별도 작업이다. |
| AX 이전 원본 | ‘루멘 미니’, `AX-PO-1128`, `AX-LUMENFILM01`이 단서다. 확보한 인계본과 발주서 두 개는 구현 전 자료다. 이 저장소의 운영 앱·테스트·영상은 복구 후 제작한 버전이다. 이전 PC에서 구현한 원본 코드나 시연 영상은 아직 찾지 못했다. |

새 결과가 생기면 이 문서에 검증한 날짜·커밋·결과와 다음 할 일을 갱신한다. 공개 시연, 실제 전화, Google 원본 재조회 각각에 대해 그날 직접 확인한 범위를 남긴다.
