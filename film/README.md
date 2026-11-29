# AX 일정 비서 시연 영상 제작

완성된 73.4초 영상, 포스터, 한국어 자막은 [사이트의 미디어 폴더](../studio/media/)에 있다. 아래 과정은 영상 편집이나 재촬영에 사용한다.

## 준비

Windows 10/11에서 Python 3.12, Node.js 22 이상, Chrome 또는 Edge, FFmpeg를 준비한다. FFmpeg는 H.264와 AAC 인코더가 포함된 Windows 빌드를 사용한다. 편집기는 Windows의 맑은 고딕, Segoe UI와 Consolas 글꼴을 사용한다. 아래 명령은 저장소의 `film` 폴더에서 PowerShell로 실행한다. [FFmpeg 공식 다운로드](https://ffmpeg.org/download.html) · [Node.js 다운로드](https://nodejs.org/en/download)

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
npm install
ffmpeg -version
```

원본 인코딩에는 FFmpeg 9.0.2 Windows essentials 빌드를 사용했다. FFmpeg를 PATH에 추가하거나 `AX_FILM_FFMPEG`에 실행 파일 경로를 지정한다. 기본 브라우저는 Chrome이다. Edge로 촬영하려면 `$env:AX_FILM_BROWSER_CHANNEL='msedge'`를 설정한다.

## 원래 녹화본으로 편집

`original-capture.tar.xz`에 시연에서 실제 사용한 224개 브라우저 프레임, 장면별 위치·시각, 첫 화면 캡처와 가상 승인 재조회 기록을 담았다. `audio/`에는 원래 녹음한 한국어 음성 8개와 내레이션 원고가 있다. 시간표, 확대 화면, 자막, 배경음은 `render.py`에서 편집한다. 원래 음성을 쓰면 Windows 한국어 음성 설치는 생략할 수 있다.

```powershell
.\.venv\Scripts\python.exe render.py
node verify.cjs .build/media
```

`.build/media/`에 MP4, WebP 포스터, WebVTT 자막을 만들고 `.build/film-browser-verification.json`에 재생·탐색·자막 검사 결과를 남긴다. `render.py --stills`는 인코딩 전에 포스터와 편집용 샘플 프레임을 확인할 때 사용한다. 배포용 미디어를 교체할 때는 검토한 세 파일을 `../studio/media/`에 복사한 뒤 사이트를 빌드한다.

## 현재 페이지 재촬영

```powershell
node cover-shot.cjs
node capture.cjs
.\.venv\Scripts\python.exe render.py --capture .build/capture
node verify.cjs .build/media
```

각 단계는 현재 저장소의 `studio/` 소스를 빈 브라우저 프로필과 로컬 임시 포트에서 연다. 촬영에서는 업체 선택, 조건 문의, 후보 시각 확인, 담당자 승인과 가상 일정 재조회를 실제로 조작한다. 출시일과 후보일은 촬영 당일을 기준으로 계산된다. 이전 촬영 날짜를 그대로 쓰려면 위의 원래 녹화본으로 편집한다.

원고를 바꿔 재녹음하려면 Windows 설정에서 한국어 언어와 음성 기능을 설치한다. `audio/narration.json`의 `text`를 편집한 뒤 아래 명령을 실행한다. 각 클립이 장면 시간에 들어오는지 편집기가 확인한다.

```powershell
.\.venv\Scripts\python.exe narrate.py
.\.venv\Scripts\python.exe render.py --audio .build/audio
```
