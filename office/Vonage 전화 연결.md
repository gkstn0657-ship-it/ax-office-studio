# Vonage 실제 업무 전화 연결

`vonage_voice.py`는 기존 Twilio 전화 모듈을 가져오지 않는 별도 공급자입니다. 업무마다 운영자가 직접 지정한 사업체 연락처 하나에 한국어 음성으로 날짜·시각을 묻고, 읽어 준 후보에 상대가 다시 동의해야 결과를 남깁니다. 전화 결과는 별도 운영자 승인 대기이며 이 모듈은 일정 변경이나 결제를 실행하지 않습니다.

## 현재 확인 범위

합성 계정·임시 RSA 키·가짜 HTTP 응답을 사용한 자동 테스트만 수행했습니다. 실제 Vonage 계정 권한, 발신 번호, 한국 PSTN 접속, 전화기에서의 한국어 음질·인식, 과금은 아직 확인하지 않았습니다. `configured: true`는 로컬 설정 형식이 갖춰졌다는 뜻입니다. 실제 통화 성공을 뜻하지 않습니다.

## 설정

`AX Office 실행.cmd`로 이 폴더의 로컬 콘솔을 열고, `전화 연결.cmd`로 **AX Office · Vonage 업무 회선** 설정창을 엽니다. 설정창은 현재 Windows 계정의 DPAPI로 `%LOCALAPPDATA%\AXOffice\vonage-settings.dpapi`에 암호화해 저장합니다. 개인키는 파일 선택으로 지정하며 인증값을 채팅에 입력할 필요가 없습니다. 저장 후 콘솔을 새로고침하면 설정 파일 변경을 읽습니다. 인증값과 개인키를 Git이나 공개 사이트에 넣지 않습니다.

필수 입력은 Voice Application ID, API Key, **Signature Secret**, 해당 Application 개인키 파일, 운영자 암호(16자 이상)입니다. 콜백 주소의 기본값은 **`auto`**, 발신 대상 국가번호의 기본값은 **`82`**입니다. 사업체에 전화하는 운영 회선에는 발신 번호를 Voice Application에 배정하고 계정에서 한국 발신 가능 여부와 요금을 확인하세요.

Vonage 대시보드에서 아직 충전하지 않은 체험 계정임을 확인했다면 **전화 연결.cmd**에서 체험 계정 확인란을 선택하고 **Vonage 가입 때 등록한 본인 번호**를 저장하세요. 공식 체험 통화는 Voice API의 발신번호 `123456789`를 사용합니다. 한국 수신 가능 여부, 잔여 체험 크레딧과 적용 요금은 해당 계정에서 확인해야 합니다. [Vonage 공식 체험 통화 안내](https://developer.vonage.com/en/voice/voice-api/getting-started?lang=using-dashboard)

첫 설정에서 대시보드의 Voice Application과 가입번호를 이미 확인했다면 `전화 연결.cmd --owner-trial`로 **본인 검증 통화 설정**을 엽니다. Signature Secret과 본인 번호를 입력하고 한 통에 동의하면 회선과 테스트 요청이 함께 저장됩니다. 기존 테스트 요청이 있으면 번호 끝자리를 보여 줍니다. 저장 후 발신은 기존 개인 콘솔에서 별도로 진행합니다.

이 단축 모드는 현재 프로세스에서 `VONAGE_APPLICATION_ID`, `VONAGE_API_KEY`, `AX_TRIAL_NUMBER_NONCE`, `AX_TRIAL_NUMBER_SHA256`을 받습니다. nonce는 32~128자리 16진수 문자열입니다. SHA-256은 그 문자열과 콜론, 가입번호의 국제 형식(`+82…`)을 차례로 붙인 ASCII 바이트에서 계산한 64자리 16진수입니다. 개인키 위치는 `%LOCALAPPDATA%\AXOffice\vonage-voice-app\private.pem`입니다. Signature Secret은 Windows 설정창의 마스킹 입력란에 직접 입력합니다.

**테스트 수신번호 입력.cmd**에서 같은 번호로 이번 검증 건을 신청하세요. 한국어 통화에서 제안 시각을 확인한 뒤 별도로 “일정 등록을 승인합니다”라고 답하면 해당 건의 비공개 Google 테스트 일정에 승인을 적용할 수 있습니다. 용도가 다른 업무 요청이나 다른 수신번호는 로컬에서 거절됩니다.

`auto`는 이미 설치한 공식 cloudflared로 **콜백 전용 127.0.0.1:8766**에 연결하는 임시 HTTPS 주소를 첫 발신 시 준비합니다. 별도 도메인·Cloudflare 로그인은 필요하지 않습니다. 운영 화면 8765와 실발신 API는 이 터널에 연결하지 않습니다. 임시 주소는 시험용이며 앱 종료 시 이 앱이 시작한 릴레이만 종료합니다. 주소가 바뀌고 가동 시간 보장이 없으므로 장기간 운영에는 소유한 안정적인 HTTPS 콜백 origin을 지정해야 합니다. cloudflared가 없거나 현재 사용자에게 실행 권한이 없으면 자동 연결은 준비되지 않습니다. [공식 Quick Tunnel 안내](https://developers.cloudflare.com/tunnel/get-started/quick-tunnels/)

운영 회선이 준비되면 콘솔의 **업체에 업무 전화**에서 이번 업무의 업체·담당자, 실제 수신번호 한 개, 통화 안건을 입력합니다. 설정창에서 정한 운영자 암호를 입력하고 해당 상대·번호를 직접 확인한 뒤 **지정한 담당자에게 전화**를 누릅니다. 계정 설정 저장만으로는 발신하지 않습니다. 상대가 확인한 일정은 통화 기록에서 가져오며, 일정·비용 실행은 변경 승인 화면에서 다시 승인합니다.

환경변수로 실행하는 경우에는 다음을 지정합니다.

| 환경변수 | 설정 |
|---|---|
| `VONAGE_VOICE_ENABLED` | 실제 발신을 켤 때만 `1` |
| `VONAGE_APPLICATION_ID` | 본인 Vonage Voice 애플리케이션 UUID |
| `VONAGE_API_KEY` | 해당 계정의 API key |
| `VONAGE_SIGNATURE_SECRET` | **API secret과 구별되는** signed-webhook signature secret |
| `VONAGE_PRIVATE_KEY_FILE` | 프로젝트 밖에 보관한 해당 애플리케이션 RSA PEM 경로, 2048비트 이상 |
| `VONAGE_PUBLIC_BASE_URL` | 기본 `auto`, 또는 전용 콜백을 받을 공개 HTTPS origin(경로·query 제외, 443) |
| `VONAGE_ALLOWED_COUNTRY_CODES` | 쉼표 구분 국가번호, 기본 `82` |
| `VONAGE_ACCOUNT_MODE` | `application`은 운영 회선(기존 설정의 기본값), `trial`은 충전 전 가입자 본인 검증 전용 |
| `VONAGE_TRIAL_REGISTERED_NUMBER` | 체험 회선에서만 필수. 가입 때 등록한 번호 한 개를 `+국가번호` 국제 형식으로 지정 |
| `AX_VOICE_OPERATOR_TOKEN` | 로컬 서버가 `X-AX-Operator`와 상수 시간 비교할 운영자 인증값 |

RSA 서명에는 `cryptography`가 필요합니다. 운영 회선의 API 요청은 `random_from_number: true`로 그 애플리케이션에 배정된 발신 번호를 선택합니다. 두 회선 유형 모두 애플리케이션에서 **Use signed webhooks**를 켭니다. 신규 Voice 애플리케이션은 기본으로 활성화되지만 기존 설정은 콘솔에서 확인하세요. [공식 인증 안내](https://developer.vonage.com/en/getting-started/concepts/authentication), [공식 서명 콜백 안내](https://developer.vonage.com/en/getting-started/concepts/webhooks)

공개 HTTPS에는 `/voice/vonage/input`, `/voice/vonage/event`의 POST만 전달합니다. 운영 화면과 발신 API는 공개하지 않습니다. 콜백은 JSON을 다시 직렬화하기 전 **수신한 원시 bytes**, Authorization 헤더, query를 `webhook()`에 전달해야 합니다.

## 서버 연결 계약

```python
config = VonageConfig.from_env()
config.status()                 # 비밀 없는 설정 상태
config.validate()               # 설정 점검; 실제 통화/과금 없음
service = VonageVoice(config, private_db_path, parser, dialogue_info=None)

service.start(task_id, destination_e164,
              operator_id=authenticated_operator_id, request_id=request_id,
              explicit_request=True, contact_authorized=True, agenda=agenda)
service.webhook('input', raw_body, authorization, query)  # NCCO list
service.webhook('event', raw_body, authorization, query)  # {}
service.result(task_id)         # None 또는 운영자 승인 대기 후보
service.verify_result(call_id, task_id)  # Google 승인 경로에서 직접 재검증
service.recent(authenticated_operator_id, limit=15)
```

`query`는 원래 query 문자열 또는 `dict[str,str]`입니다. `parser(text)`는 `{status:'ready', proposed_at:'시간대 포함 ISO 날짜'}` 또는 `{status:'clarify', reason:...}`를 반환합니다. 모호하거나 지난 후보는 재질문합니다. `dialogue_info(task_id,text)`는 읽기 전용 안건 답변 또는 `None`을 반환합니다. `operator_id`는 인증된 서버 세션에서 정하며 요청 JSON의 식별자를 신뢰하면 안 됩니다. `explicit_request`와 `contact_authorized`는 모두 기본 False입니다.

수신자 예시는 한국 휴대폰 `+8210…`, 서울 유선 `+822…`입니다. 국내 앞자리 0을 국제번호에 함께 넣지 않습니다. 다른 국가번호는 운영자가 허용 목록을 설정해야 사용할 수 있습니다. 타인의 임의 연락처를 찾아 자동 발신하는 기능은 없습니다.

업무 ID/요청 ID를 SQLite에 먼저 예약하므로 중복 클릭은 다시 발신하지 않습니다. HTTP 결과가 불확실할 때도 자동 재발신하지 않고 `uncertain`으로 남깁니다. 기존 업무의 수신자·안건을 바꾸는 요청은 거부합니다. 기본 한 운영자당 시간당 10건, 동시 1건, 통화 최대 180초, 대화 최대 20차례입니다. 녹음과 음성 파일 저장은 사용하지 않습니다. 상대 발화에서 전화번호·인증값은 제거합니다. 실제 전체 수신번호는 콜백 대조를 위해 로컬 DB에 보관하므로 DB를 비공개로 보호하고 Git에 포함하지 않습니다.

## 서명과 승인 증거

콜백은 HS256 알고리즘, 계정·애플리케이션, 5분 이내 발급시각, 고유 jti, 원시 본문 SHA-256을 검증합니다. 업무별 난수 콜백 토큰, 제공자 통화 UUID, 수신자, 대화 차례도 대조합니다. 재전송은 저장된 응답을 반환하며 다른 요청의 jti 재사용은 거부합니다. [공식 서명 콜백 안내](https://developer.vonage.com/en/getting-started/concepts/webhooks)

`vonage_calls`와 `vonage_webhooks`가 통화 및 서명검증 원장입니다. 확인 후보는 상대의 최종 동의 입력 콜백에 연결됩니다. 제공자의 `completed` 이벤트만으로 후보가 확정되지 않습니다. `verify_result(call_id,task_id)`는 원장·통화·후보·해시를 다시 대조하며 테스트 transport 결과를 실제 승인 근거로 허용하지 않습니다. 반환 proof는 `result()['proof']`와 같습니다.

주요 proof 필드는 `provider='vonage'`, `call_id`, `task_id`, `proposed_at`, `confirmed_text`, `business_call=True`, `signature_verified=True`, `live_dispatch=True`, `source='signed_vonage_input_webhook'`, `webhook_record_id`, `provider_jti`, 발급·수신·확인 시각, 본문·토큰·대화·수신자 SHA-256, `proof_sha256`입니다. 마지막 해시는 내부 원장 proof의 canonical JSON SHA-256이며, 파생 `confirmed_text`/`business_call` 및 자기 자신은 제외합니다. 토큰 원문은 저장하지 않습니다. 로컬 PC와 DB를 모두 통제할 수 있는 관리자의 변조를 방지하는 외부 공증은 아닙니다.

## 한국 번호·한국어·비용의 제약

Vonage 공식 문서는 한국 발신·수신의 경로와 발신번호 표시 제약을 별도로 안내합니다. 국제번호를 통한 한국 발신은 지원하지만, 국내 비Vonage 번호를 발신번호로 쓰는 것은 지원하지 않습니다. 국내 Vonage 번호는 Voice API 경로가 필요하며 한국 번호는 셀프서비스 즉시 구매 대상이 아닙니다. 계정의 요청·심사가 필요할 수 있습니다. 국제망에서 한국으로 연결되면 통신사 국제접속 식별자가 표시될 수 있어 **서울 02나 개인 010 표시를 보장하지 않습니다**. 수신자에 서울 유선·휴대폰 번호를 지정하는 것과 발신번호 표시 보장은 다릅니다. [공식 한국 Voice 제한](https://api.support.vonage.com/hc/en-us/articles/360015260932-South-Korea-Voice-Features-and-Restrictions)

한국어 `ko-KR` TTS와 음성인식이 공식 지원 언어에 포함됩니다. 이 구현은 표준 TTS style 0, premium false와 `input`의 한국어 speech/DTMF를 사용합니다. 전화망과 실제 상대 발음에서의 품질은 실통화로 확인해야 합니다. [공식 TTS 언어](https://developer.vonage.com/en/voice/voice-api/concepts/text-to-speech), [공식 ASR 언어](https://developer.vonage.com/en/voice/voice-api/concepts/asr), [공식 NCCO 사양](https://developer.vonage.com/en/voice/voice-api/ncco-reference)

한국 유선/휴대폰의 실제 단가, 계정별 발신 허용·한도, 번호 임대 및 부가 기능 비용은 계정에서 확인해야 합니다. 공개 미국 예시 요금을 한국 요금으로 적용하지 않았습니다. ASR·통신·번호 비용이 발생할 수 있으며 무료나 정액 무제한으로 표시하지 않습니다. [공식 Voice 요금](https://www.vonage.com/communications-apis/voice/pricing/), [계정별 국가·망 요금 확인](https://developer.vonage.com/en/dashboard/control/pricing), [공식 발신 API](https://developer.vonage.com/en/api/voice)
