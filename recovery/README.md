# 다른 PC에서 이전 프로젝트 복구

## 2026년 11월 30일 GitHub 확인 결과

계정 소유 저장소 10개의 기본 브랜치와 전체 커밋 해시를 확인했다. 새 PC에서 복제할 저장소와 기준 커밋은 [프로젝트 목록](projects.json)에 있다. 이전에 받지 못했던 `taskpilot`, `teacher-scheduler`, `multimodal-rag`, `manufacturing-erp-vb`도 이번에 복제했다.

`hybrid-search-eval`의 원격 `master`는 백업 커밋 `48161fdf`의 두 커밋 뒤인 `d1a65397`이었다. 원격 최신본은 별도 폴더에 복제했다. 원격의 `RESULTS.md`에는 백업에서 발견한 미커밋 변경이 들어 있지 않아 기존 작업 폴더와 아래 패치를 그대로 보존했다.

## 2026년 11월 28일 백업 확인 결과

2026년 11월 28일 Windows 복구 과정에서 아래 다섯 프로젝트는 GitHub 원격 HEAD와 로컬 HEAD가 일치했고 작업 트리가 깨끗했다. `hybrid-search-eval`은 8월 21일 백업에서 복원했으며 한 파일의 미커밋 변경을 확인했다. 이 저장소에는 당시 검증 기록과 해당 변경 패치가 들어 있다.

| 프로젝트 | 확인한 브랜치와 커밋 | 추가로 필요한 원본 |
|---|---|---|
| creamresellMultiagent | `main 3f3276d7`. `docs/작업방식.md` 확인. 보존했던 CSV 두 개의 최근 스캔은 2026-07-05 | 이전 PC의 미커밋 코드, 11월 날짜별 상품탐색결과, `kream-runs/agent-teams`, 네이버 수집 원장, `runs/team-board/board.sqlite3` |
| taskpilot | 당시 원격 사본 미확보 | 접근 가능한 원격 또는 백업 |
| customizednote | `main 9f917b62` | 이전 PC에만 있던 변경 |
| eval | `main 60c2f163` | 이전 PC에만 있던 변경 |
| teacher-scheduler | 당시 원격 사본 미확보 | 접근 가능한 원격 또는 백업 |
| dino-diet-coach | `main 5cfee1e0` | 이전 PC에만 있던 변경 |
| multimodal-rag | 당시 원격 사본 미확보 | 접근 가능한 원격 또는 백업 |
| hybrid-search-eval | `master 48161fdf`, 미커밋 `RESULTS.md` | 해당 커밋이 있는 Git 사본 또는 8월 이후의 원본 |
| chat_rag | `main 7d13fd14` | 이전 PC에만 있던 변경 |
| manufacturing-erp-vb | 당시 원격 사본 미확보 | 접근 가능한 원격 또는 백업 |

당시 지정된 전체 백업과 이전 PC의 Codex 세션 원본을 확보하지 못했다. 대화 병합·복원된 대화 열기는 미검증이다. 대용량 묶음은 내부 미검사 상태였다. Cream의 11월 운영 DB가 없어 그 DB의 무결성도 확인하지 못했다. 자동 수집은 중지 상태였다. AX 인계본과 발주서는 구현 전 인계 자료였다. 이 저장소의 `office/`와 `studio/`는 새 PC에서 이어 만든 AX 구현이다.

## GitHub에서 접근 가능한 사본 받기

저장소 루트의 PowerShell에서 다음 명령을 실행한다. `py -3` 대신 사용 중인 Python 실행 파일을 지정해도 된다. 첫 번째 명령은 날짜별 기준 정보만 출력한다.

```powershell
py -3 recovery/clone_projects.py
py -3 recovery/clone_projects.py --clone ../Recovered-Projects
```

두 번째 명령은 아직 존재하지 않는 `Recovered-Projects` 폴더를 만든다. 현재 Git 로그인으로 `gkstn0657-ship-it` 아래 열 수 있는 저장소를 정상 Git 이력과 함께 복제하고 `git fsck --full` 및 현재 HEAD를 출력한다. 비공개 접근이 필요하면 사용 중인 Git 자격 증명 관리자를 통해 GitHub에 로그인한다. GitHub CLI를 사용한다면 `gh auth login --hostname github.com --web`과 `gh auth setup-git --hostname github.com`으로 설정할 수 있다. 일부 저장소를 받지 못하면 완료한 사본을 보존하고 종료 코드 1을 반환한다.

기존 설치나 미커밋 작업은 원래 위치에 보존한다. 두 번째 작업공간이 필요하면 새로운 폴더 이름을 지정한다. 특정 프로젝트만 다시 받으려면 `--only taskpilot teacher-scheduler`처럼 이름을 붙인다. [검증했던 전체 커밋 해시](projects.json)

## hybrid-search-eval 미커밋 변경

패치의 SHA-256은 `28797fecca1a742613a2a0391ffa254db4facdaa4738092383dbde76c0e945eb`이다. 기준 커밋 `48161fdf2c3a9ebc6a1fc6dafb0f76ec023d6641`에 적용하면 검색 성능 평가 보고서 `RESULTS.md` 한 파일이 바뀐다. 적용 결과의 Git blob은 `ea41c5272f9a65b8c02f0e4eed7d749b3758e910`이었다.

기준 커밋을 가진 원격 복제본이나 별도 보관한 전체 Git 백업이 필요하다. 과거 복구 시 분리 커밋 `e13522044f425c71169fdcdff192943b4acabb9a`을 별도 Git 번들에서도 확인했다. 다음 예시는 첫 단계에서 받은 사본과 별도로 새 검토용 폴더를 만든다.

```powershell
$base = '48161fdf2c3a9ebc6a1fc6dafb0f76ec023d6641'
$patch = (Resolve-Path -LiteralPath 'recovery/hybrid-RESULTS-uncommitted.patch').Path
$source = '../Recovered-Projects/hybrid-search-eval'
$review = '../Hybrid-Review'
if ((Get-FileHash -LiteralPath $patch).Hash.ToLowerInvariant() -ne '28797fecca1a742613a2a0391ffa254db4facdaa4738092383dbde76c0e945eb') { throw 'Patch hash mismatch' }
if (Test-Path -LiteralPath $review) { throw 'Choose an unused review path' }
git clone --no-checkout --no-local -- $source $review
if ($LASTEXITCODE -ne 0) { throw 'Clone failed' }
git -C $review switch --detach $base
if ($LASTEXITCODE -ne 0) { throw 'Required commit is unavailable' }
git -C $review apply --check -- $patch
if ($LASTEXITCODE -ne 0) { throw 'Patch validation failed' }
git -C $review apply -- $patch
if ($LASTEXITCODE -ne 0) { throw 'Patch application failed' }
git -C $review status --short
git -C $review hash-object --path=RESULTS.md RESULTS.md
```

## Windows 화면과 덮개

2026년 11월 29일 원래 노트북에서 충전 중·배터리 사용 중 모두 덮개 동작, 자동 절전 및 자동 최대 절전 값은 0이었다. 화면은 전원 연결 시 300초, 배터리 사용 시 180초에 꺼지도록 설정했다. 활성 전원 계획에서 읽은 값이며 덮개를 물리적으로 닫는 시험은 수행하지 않았다.

```powershell
py -3 recovery/windows_power.py show
```

다른 PC에 같은 값을 적용하려면 그 PC 전용 백업을 먼저 만들 수 있는 경로를 선택한다. 아래 `apply`는 현재 활성 계획과 네 설정의 AC/DC 값을 새 파일에 저장한 뒤 변경·재조회한다. `restore`는 같은 PC와 같은 활성 계획에서 그 파일에 저장한 직전 값을 복원·검증한다. 기존 백업 파일이 있으면 `apply`는 중단된다.

```powershell
$backup = Join-Path $env:LOCALAPPDATA 'AX-power-before.json'
py -3 recovery/windows_power.py apply --backup $backup
py -3 recovery/windows_power.py show
# 이전 값이 필요할 때만 실행
py -3 recovery/windows_power.py restore --backup $backup
```
