# 브라우저 검증

Node.js와 npm이 있는 PC에서 `qa` 폴더를 열고 다음 명령을 실행한다.

```powershell
npm ci
npx playwright install chromium
npm test -- https://ax-studio-office-lab.dewy-squid-3972.chatgpt.site
```

로컬 검증에서는 마지막 주소를 실행 중인 Studio 주소로 바꾼다. 두 번째 인자로 결과 폴더를 지정할 수 있다. 설치된 Chrome을 사용하려면 환경 변수 `AX_BROWSER_EXECUTABLE`에 해당 브라우저의 실행 파일 경로를 지정한다.

검증기는 새 브라우저 세션에서 데스크톱 승인과 모바일 거절을 각각 진행한다. 공개 시뮬레이션 API의 응답, 새로고침 후 가상 일정, MP4 원본 해시와 구간 요청, 한국어 자막, 여섯 장면 탐색을 검사한다. 브라우저 화면과 JSON 결과는 기본적으로 `qa/results`에 저장한다.
