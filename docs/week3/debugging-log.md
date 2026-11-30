# 캠퍼스 길잡이 MVP 디버깅 이력서

| 항목 | 내용 |
| --- | --- |
| 작성자 | 김에스더 |
| GitHub 저장소 | https://github.com/estherkim0109/campus-guide-chatbot |
| 서비스 접속 주소 | `https://<배포 후 CloudFront 주소>.cloudfront.net` |
| 환경 | AWS 서울 리전(ap-northeast-2), Lambda Python 3.13, Bedrock Knowledge Bases + OpenSearch Serverless |
| 작성 기간 | 2026-  -   ~ 2026-  -   |

> 작성 요령: 오류가 날 때마다 바로 한 건씩 적어요. 오류 메시지는 **원문 그대로** 붙여 넣고, 캡처 파일 이름도 적어 두면 보고서 만들 때 편해요. 계정 ID, API 실제 주소, 키는 `<ACCOUNT_ID>`처럼 가려서 적어요.

## 요약

| 번호 | 단계 | 오류 현상 (한 줄) | 원인 (한 줄) | 해결 여부 |
| --- | --- | --- | --- | --- |
| 1 | | | | ✅ / ⏳ |
| 2 | | | | |
| 3 | | | | |

---

## 오류 1. (제목: 예) Lambda 호출 시 AccessDeniedException)

| 항목 | 내용 |
| --- | --- |
| 발생 일시 | 2026-  -     :   |
| 단계 | (예: 6. Lambda 테스트 / 7. API 호출 / 8. 웹 화면) |
| 관련 리소스 | (예: `campus-guide-chat`, `campus-guide-chat-role`) |

**오류 현상**

- 무엇을 했을 때: 
- 어떤 결과가 나왔는지: 
- 오류 메시지 원문:

```
(여기에 붙여 넣기)
```

- 캡처: `debug-01-before.png`

**원인**

- (로그, 문서, 설정을 확인해서 알아낸 원인)
- 확인 방법: (예: CloudWatch Logs의 `chat_error` 이벤트, IAM 정책 시뮬레이터)

**수정 내용**

- (무엇을 어떻게 바꿨는지. 명령어나 코드 변경이면 그대로 적기)

```
(수정에 쓴 명령어 또는 코드)
```

**수정 후 확인 결과**

- (같은 동작을 다시 했을 때 결과)
- 캡처: `debug-01-after.png`

**배운 점** (선택)

- 

---

## 오류 2. (제목)

| 항목 | 내용 |
| --- | --- |
| 발생 일시 | |
| 단계 | |
| 관련 리소스 | |

**오류 현상**

**원인**

**수정 내용**

**수정 후 확인 결과**

---

## 참고: 이번 구성에서 자주 나오는 오류

실제로 겪은 오류만 위에 적고, 이 표는 원인을 찾을 때 참고용으로 쓰세요.

| 오류 현상 | 흔한 원인 | 해결 방법 |
| --- | --- | --- |
| Lambda 응답 `code: AccessDeniedException` | 역할 정책의 `<KB_ID>`·`<ACCOUNT_ID>`가 안 바뀜, 또는 모델/추론 프로필 ARN이 정책 범위 밖 | `aws iam get-role-policy --role-name campus-guide-chat-role --policy-name campus-guide-chat-bedrock` 로 실제 값 확인 후 5단계 다시 실행 |
| `AccessDeniedException ... model access` 또는 `use case` 관련 메시지 | Anthropic 모델 사용 목적 양식 미제출 | 3단계: Bedrock Model catalog에서 양식 제출 |
| `ValidationException ... on-demand throughput isn't supported` | 서울 리전에서 추론 프로필이 필요한 모델을 기반 모델 ID로 호출 | `MODEL_ID`를 `apac.`/`global.`로 시작하는 추론 프로필 ID로 변경 |
| `ResourceNotFoundException` | `KB_ID` 오타, 다른 리전에 KB 생성, KB 삭제 후 재생성 | `aws bedrock-agent list-knowledge-bases` 로 ID 확인 후 Lambda 환경 변수 수정 |
| Lambda `Task timed out after 3.00 seconds` | 기본 제한 시간 3초 | `aws lambda update-function-configuration --function-name campus-guide-chat --timeout 30` |
| API 호출 결과 `{"message":"Service Unavailable"}` (503) | 답변 생성이 30초를 넘음 (HTTP API 최대 30초) | `NUM_RESULTS` 줄이기, 더 빠른 모델(Haiku) 사용 |
| API 호출 결과 `{"message":"Internal Server Error"}` | API Gateway가 Lambda를 호출할 권한 없음 (`add-permission` 누락) | 7단계 `aws lambda add-permission` 실행 |
| `{"message":"Not Found"}` | 라우트 누락 또는 `GET`으로 호출 | `POST /chat` 라우트 확인, `curl -X POST` 사용 |
| 웹 화면 "서버에 연결하지 못했어요", 브라우저 콘솔에 `CORS policy` | API의 CORS 허용 주소에 웹 주소가 없음 | 8-4단계, 주소 끝에 `/` 없이 정확히 입력 |
| 웹 화면 "config.js에 API 주소가 설정되지 않았어요" | `config.js` 미업로드 | 8-1, 8-3단계 다시 실행 |
| CloudFront 주소에서 `AccessDenied` XML | Default root object 미설정, 또는 버킷 정책에 OAC 미적용 | 8-2단계 4번, 버킷 정책 확인 |
| 고친 웹 화면이 반영 안 됨 | CloudFront 캐시 | `aws cloudfront create-invalidation --distribution-id $DIST_ID --paths "/*"` |
| 답변이 "찾지 못했습니다"만 나옴 | Sync 안 함, 스캔 PDF라 텍스트 없음, 문서에 실제로 내용 없음 | KB 데이터 소스 Sync 기록의 실패 문서 수 확인, 콘솔 Test에서 검색 결과(Retrieval only) 확인 |
| 출처 목록이 비어 있음 | 모델이 근거 없이 답함 | 질문을 문서 표현에 가깝게 바꿔 보기, 프롬프트 규칙 확인 |
