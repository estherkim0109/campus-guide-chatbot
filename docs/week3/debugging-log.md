# 캠퍼스 길잡이 MVP 디버깅 이력서

| 항목 | 내용 |
| --- | --- |
| 작성자 | 김에스더 |
| GitHub 저장소 | https://github.com/estherkim0109/campus-guide-chatbot |
| 서비스 접속 주소 | https://db42d44ecese.cloudfront.net |
| 환경 | AWS 서울 리전(ap-northeast-2), Lambda Python 3.13, Bedrock Knowledge Bases + OpenSearch Serverless |
| 작성 기간 | 2026-11-30 ~ 2026-11-30 |

> 작성 요령: 오류가 날 때마다 바로 한 건씩 적어요. 오류 메시지는 **원문 그대로** 붙여 넣고, 캡처 파일 이름도 적어 두면 보고서 만들 때 편해요. 계정 ID, API 실제 주소, 키는 `<ACCOUNT_ID>`처럼 가려서 적어요.

## 요약

| 번호 | 단계 | 오류 현상 (한 줄) | 원인 (한 줄) | 해결 여부 |
| --- | --- | --- | --- | --- |
| 1 | 3. Bedrock 모델 확인 | Claude Haiku 5.5 호출 시 `AccessDeniedException`, Haiku 4.5 `apac.` 프로필은 `ValidationException` | Haiku 5.5는 이 계정에 열리지 않은 모델, Haiku 4.5는 서울 리전에 `global.` 프로필만 있음 | ✅ |
| 2 | 4. Knowledge Base 만들기 (CLI) | OpenSearch Serverless 데이터 접근 정책 생성 시 `Principal ... does not match the regex pattern` | zsh에서 `$ACCOUNT_ID:role`의 `:r`이 변수 수식어로 해석돼 ARN이 `...<ACCOUNT_ID>ole/...`로 깨짐 | ✅ |
| 3 | 4. Knowledge Base 만들기 (CLI) | 벡터 인덱스 생성 요청이 계속 `403 Forbidden` | 서명된 요청에 AOSS 필수 헤더 `x-amz-content-sha256`이 없었음 | ✅ |
| 4 | 4. Knowledge Base 만들기 (CLI) | KB 생성 시 `no such index [bedrock-knowledge-base-default-index]` | 인덱스를 만든 직후라 Bedrock 쪽에서 아직 보이지 않음 | ✅ |
| 5 | 4. Sync | Sync가 "8개 성공, 0개 실패"인데 큰 문서 4개는 일부 쪽만 검색됨 | 계정의 Titan Embeddings V2 호출 한도가 분당 60회라 임베딩이 429로 실패, 실패한 조각만 빠진 채 `INDEXED` 처리 | ✅ (3000토큰 청킹 + 문서별 순차 수집) |
| 6 | 8-4. CORS 허용 | CORS 설정 직후 사전 요청(OPTIONS)이 `404` | 설정이 `$default` 스테이지에 자동 배포되기 전에 확인함 | ✅ |

---

## 오류 1. Claude Haiku 5.5 호출 시 AccessDeniedException

| 항목 | 내용 |
| --- | --- |
| 발생 일시 | 2026-11-30 20:00 무렵 |
| 단계 | 3. Bedrock 모델 확인 |
| 관련 리소스 | 추론 프로필 `global.anthropic.claude-haiku-5-5`, `apac.anthropic.claude-haiku-4-5-20251001-v1:0` |

**오류 현상**

- 무엇을 했을 때: 답변 생성 모델로 가장 최신 Haiku(5.5)를 고르고 호출해 봄
- 어떤 결과가 나왔는지: 추론 프로필 목록에는 보이지만 호출하면 권한 오류. 대신 고른 Haiku 4.5를 가이드 예시대로 `apac.` 프로필로 호출하니 모델 ID 오류
- 오류 메시지 원문:

```
$ aws bedrock-runtime converse --model-id global.anthropic.claude-haiku-5-5 ...
An error occurred (AccessDeniedException) when calling the Converse operation:
anthropic.claude-haiku-5-5 is not available for this account. You can explore other
available models on Amazon Bedrock. For additional access options, contact AWS Sales at
https://aws.amazon.com/contact-us/sales-support/

$ aws bedrock-runtime converse --model-id apac.anthropic.claude-haiku-4-5-20251001-v1:0 ...
An error occurred (ValidationException) when calling the Converse operation:
The provided model identifier is invalid.
```

- 캡처: `debug-01-before.png` (콘솔 또는 터미널 오류 화면)

**원인**

- Haiku 5.5: IAM 권한 문제가 아니라 **계정 단위로 모델이 열려 있지 않은 것**. 같은 IAM 사용자로 Haiku 4.5는 정상 호출되므로 IAM 정책은 원인이 아님. 메시지도 "not available for this account"로 계정 접근 문제를 가리킴
- Haiku 4.5 `apac.`: 서울 리전에 해당 추론 프로필이 **존재하지 않음**. Haiku 4.5는 `global.` 프로필만 있음
- 확인 방법: 아래 명령으로 서울 리전의 Haiku 프로필 목록 확인

```
$ aws bedrock list-inference-profiles \
    --query "inferenceProfileSummaries[?contains(inferenceProfileId,'haiku')].inferenceProfileId"
apac.anthropic.claude-3-haiku-20240307-v1:0
global.anthropic.claude-haiku-4-5-20251001-v1:0
global.anthropic.claude-haiku-5-5
```

**수정 내용**

- 답변 생성 모델을 Haiku 4.5의 `global.` 추론 프로필로 결정 (Lambda 코드는 `global.` 접두사를 이미 추론 프로필로 처리하므로 코드 수정 없음)
- 배포 가이드 3단계 예시 값을 `global.`로 고치고, 고른 모델을 한 번 호출해 확인하는 명령을 추가

```
MODEL_ID=global.anthropic.claude-haiku-4-5-20251001-v1:0
```

**수정 후 확인 결과**

- 같은 `converse` 명령을 Haiku 4.5 `global.` 프로필로 실행하니 `안녕하세요! 👋 무엇을 도와…` 응답이 정상으로 나옴
- 캡처: `debug-01-after.png`

**배운 점**

- 모델 카탈로그나 추론 프로필 목록에 보인다고 바로 쓸 수 있는 것은 아님. 실제로 한 번 호출해 봐야 함
- `global.` 프로필은 요청을 전 세계 리전으로 보낼 수 있음. 데이터가 아시아 밖에서 처리될 수 있다는 점을 보고서에 적어 둠

---

## 오류 2. OpenSearch Serverless 데이터 접근 정책 생성 실패 (zsh 변수 수식어)

| 항목 | 내용 |
| --- | --- |
| 발생 일시 | 2026-11-30 20:08 |
| 단계 | 4. Knowledge Base 만들기 (콘솔 대신 CLI로 진행) |
| 관련 리소스 | 데이터 접근 정책 `campus-guide-kb-access`, IAM 역할 `campus-guide-kb-role` |

**오류 현상**

- 무엇을 했을 때: KB 역할 ARN을 `KB_ROLE_ARN=arn:aws:iam::$ACCOUNT_ID:role/campus-guide-kb-role`로 만든 뒤 데이터 접근 정책의 `Principal`에 넣음
- 어떤 결과가 나왔는지: 정책 생성 실패 (역할, 암호화·네트워크 정책, 컬렉션은 정상 생성)
- 오류 메시지 원문 (정규식 목록 일부 생략):

```
An error occurred (ValidationException) when calling the CreateAccessPolicy operation:
Policy json is invalid, error: [$[0].Principal[0]: does not match the regex pattern
^arn:(?:aws|...):iam::\d{12}:(user|role)(/[\w+=,.@-]+)*/[\w+=,.@-]{1,64}$, ...]
```

**원인**

- macOS 기본 셸 **zsh**에서는 `$변수:r`이 "확장자 제거" 수식어로 해석됨. 그래서 `$ACCOUNT_ID:role`의 `:r`이 사라져 ARN이 `arn:aws:iam::<ACCOUNT_ID>ole/campus-guide-kb-role`로 깨짐
- 확인 방법: 만든 변수 값을 출력해 보니 `:r`이 빠져 있었음. `aws iam get-role`로 본 실제 역할 ARN은 `arn:aws:iam::<ACCOUNT_ID>:role/campus-guide-kb-role`로 정상
- 배포 가이드 6단계(`--role arn:aws:iam::$ACCOUNT_ID:role/...`)와 7단계(`$ACCOUNT_ID:function:...`)도 같은 문제가 있어 zsh에서 그대로 실행하면 실패함

**수정 내용**

- 변수를 중괄호로 감싸 수식어로 해석되지 않게 함
- 배포 가이드 6·7단계의 해당 줄을 같은 방식으로 고치고, 1단계에 zsh 주의 문구 추가

```
KB_ROLE_ARN="arn:aws:iam::${ACCOUNT_ID}:role/campus-guide-kb-role"
```

**수정 후 확인 결과**

- 같은 `create-access-policy` 명령이 성공해 `campus-guide-kb-access` 정책이 생성됨

**배운 점**

- 셸마다 변수 확장 규칙이 다름. ARN처럼 `:`가 들어가는 문자열에서는 `${변수}`처럼 중괄호를 쓰는 습관을 들이기

---

## 오류 3. OpenSearch Serverless 벡터 인덱스 생성 시 403 Forbidden

| 항목 | 내용 |
| --- | --- |
| 발생 일시 | 2026-11-30 20:13 ~ 20:17 |
| 단계 | 4. Knowledge Base 만들기 (CLI) |
| 관련 리소스 | 컬렉션 `campus-guide-kb`, 인덱스 `bedrock-knowledge-base-default-index` |

**오류 현상**

- 무엇을 했을 때: 콘솔 Quick create는 인덱스를 자동으로 만들어 주지만 CLI에는 그런 기능이 없음. 그래서 Python(boto3/botocore)으로 SigV4 서명한 `PUT <컬렉션 엔드포인트>/bedrock-knowledge-base-default-index` 요청을 직접 보냄
- 어떤 결과가 나왔는지: 몇 분 간격으로 다시 보내도 같은 403
- 오류 메시지 원문:

```
403 {"status":403,"request-id":"2d30c920-efce-90dd-8ad8-f92c812bb5d2","error":{"reason":"403 Forbidden","type":"Forbidden"}}
```

- 참고: 그 전에 `aws login` 자격 증명을 Python에서 읽으려다 `MissingDependencyException: ... requires an additional dependency ... pip install "botocore[crt]"`가 나와서 `aws configure export-credentials --format env`로 임시 자격 증명을 넘겨 해결함

**원인**

- 처음에는 데이터 접근 정책이 아직 반영되지 않은 것으로 보고 1분 간격으로 다시 시도했지만 6분이 지나도 같은 오류가 남. 반영 지연이 아니었음
- IAM 쪽 확인: `aws iam simulate-principal-policy`로 보니 `aoss:APIAccessAll`은 `allowed`라서 IAM도 원인이 아님
- 진짜 원인: OpenSearch Serverless는 서명된 요청에 **본문 SHA-256 해시 헤더 `x-amz-content-sha256`** 이 반드시 있어야 함. botocore의 `SigV4Auth`는 이 헤더를 S3에만 자동으로 넣고, `aoss`에는 넣지 않음

**수정 내용**

```python
req = AWSRequest(method=method, url=url, data=data,
                 headers={"Content-Type": "application/json",
                          "x-amz-content-sha256": hashlib.sha256(data or b"").hexdigest()})
SigV4Auth(credentials, "aoss", "ap-northeast-2").add_auth(req)
```

**수정 후 확인 결과**

- `200 {"acknowledged":true,"shards_acknowledged":true,"index":"bedrock-knowledge-base-default-index"}`
- `GET`으로 매핑을 확인하니 1024차원 `knn_vector`(faiss, hnsw)와 `AMAZON_BEDROCK_TEXT_CHUNK`, `AMAZON_BEDROCK_METADATA` 필드가 정상

**배운 점**

- 403이 나면 바로 권한이나 반영 지연을 의심하기 쉬움. 하지만 IAM(정책 시뮬레이터)과 리소스 정책을 확인해 둘 다 문제없으면 요청 서명 방식 자체를 의심해야 함
- 콘솔 Quick create가 대신 해 주는 일(역할, 정책 3개, 컬렉션, 인덱스)이 생각보다 많음

---

## 오류 4. Knowledge Base 생성 시 인덱스를 찾지 못함 (404)

| 항목 | 내용 |
| --- | --- |
| 발생 일시 | 2026-11-30 20:16 |
| 단계 | 4. Knowledge Base 만들기 (CLI) |
| 관련 리소스 | KB `campus-guide-kb`, 인덱스 `bedrock-knowledge-base-default-index` |

**오류 현상**

- 무엇을 했을 때: 인덱스 생성이 성공(200)한 바로 뒤에 `aws bedrock-agent create-knowledge-base` 실행
- 오류 메시지 원문:

```
An error occurred (ValidationException) when calling the CreateKnowledgeBase operation:
The knowledge base storage configuration provided is invalid... Dependency error document
status code: 404, error message: no such index [bedrock-knowledge-base-default-index]
```

**원인**

- 설정 오류가 아니라 시간 문제. 같은 이름의 인덱스가 방금 `GET`으로 확인됐으므로 이름·필드 설정은 맞음. OpenSearch Serverless는 새 인덱스가 다른 클라이언트(여기서는 Bedrock)에서 보이기까지 잠깐 걸림

**수정 내용**

- 설정은 그대로 두고 1분 기다린 뒤 같은 명령을 다시 실행 (1분 간격, 최대 4번 재시도하는 반복문으로 실행)

**수정 후 확인 결과**

- 첫 재시도(20:17)에 성공. KB ID `E85CCO34NU`, 상태 `ACTIVE`

---

## 오류 5. Sync는 성공인데 큰 문서 일부가 검색되지 않음 (Titan 임베딩 429)

| 항목 | 내용 |
| --- | --- |
| 발생 일시 | 2026-11-30 20:20 ~ 20:40 |
| 단계 | 4. Knowledge Base Sync |
| 관련 리소스 | KB `campus-guide-kb`, 데이터 소스 `campus-guide-docs`, 모델 `amazon.titan-embed-text-v2:0` |

**오류 현상**

- 무엇을 했을 때: 문서 8개를 Sync
- 어떤 결과가 나왔는지: 상태 `COMPLETE`, 통계는 `numberOfNewDocumentsIndexed: 8`, `numberOfDocumentsFailed: 0`. 그런데 `failureReasons`에는 내부 오류 메시지가 있었음
- 오류 메시지 원문:

```
"failureReasons": ["[\"The server encountered an internal error while processing the request.\"]"]
```

- 검색 테스트(`retrieve`)는 분야별로 정상이라 겉보기엔 문제없어 보였음. 하지만 인덱스에 들어간 조각 수를 문서별로 세어 보니 큰 문서가 크게 모자랐음 (학사운영규정 50,138자 → 143조각을 기준으로 비교)

| 문서 | 쪽수 / 글자 수 | 예상 조각 | 실제 조각 (들어간 쪽) |
| --- | --- | --- | --- |
| 학칙 제2298호 | 120쪽 / 126,111자 | 약 360 | 26 (10개 쪽) |
| 교육과정해설 졸업이수학점기준 | 70쪽 / 96,145자 | 약 275 | 50 (13개 쪽) |
| 교양교육과정 편성·이수 운영지침 | 22쪽 / 24,332자 | 약 70 | 20 (5개 쪽) |
| 장학생 선발 및 운영 지침 | 14쪽 / 13,688자 | 약 39 | 26 (10개 쪽) |

**원인 찾기**

1. Sync를 다시 실행 → `8개 스캔, 0개 새로 색인, 0개 수정`. 파일이 바뀌지 않아서 건너뜀
2. S3 객체를 제자리 복사해 수정 시각만 바꾸고 Sync → 역시 0개 수정. Bedrock은 수정 시각이 아니라 내용으로 변경 여부를 판단함
3. `list-knowledge-base-documents` → 8개 모두 `INDEXED`, `statusReason` 없음. API만으로는 원인이 안 보임
4. **KB 애플리케이션 로그를 CloudWatch로 켜고**(로그 그룹 `/aws/vendedlogs/bedrock/knowledge-base/campus-guide-kb`) 4개 문서를 KB에서 지운 뒤 다시 Sync → 로그에서 원인 확인

```
"status": "EMBEDDING_FAILED", "status_reasons": ["Too many requests, please wait before trying again.
(Service: BedrockRuntime, Status Code: 429, Request ID: f60d78e8-...) (SDK Attempt Count: 4)"]
...
"status": "INDEXED", "chunk_statistics": {"created": 33, "failed_to_create": 0, ...}
```

5. 서비스 한도 확인

```
$ aws service-quotas list-service-quotas --service-code bedrock ...
On-demand model inference requests per minute for Amazon Titan Text Embeddings V2   60.0   (Adjustable: False)
$ aws service-quotas list-aws-default-service-quotas ...   → 기본값 6000.0
```

**원인**

- 이 계정의 Titan Embeddings V2 호출 한도가 **분당 60회**(AWS 기본값 6,000회의 1/100)로 낮게 걸려 있음. Sync는 조각마다 임베딩을 한 번씩 병렬로 호출해서, 조각이 수백 개인 문서는 바로 429(요청 과다)가 남
- 4번 재시도해도 실패한 조각은 버리고, 성공한 조각만으로 문서를 `INDEXED` 처리함. 그래서 Sync 통계에는 실패가 0개로 나옴
- 한도가 `Adjustable: False`라서 Service Quotas 콘솔에서는 올릴 수 없음 (AWS Support 문의 필요)

**수정 내용**

- 선택지: ① AWS Support에 한도 증액 요청(며칠 걸릴 수 있음) ② 조각을 크게 만들어 호출 횟수 줄이기 → **②를 선택**
- 조각 크기 정하기: Titan에 학칙 6,000자를 넣어 보니 `inputTextTokenCount: 5858`로 **한국어는 글자당 약 1토큰**. 가장 큰 학칙(약 12만 6천 토큰)이 분당 60회 안에 들어가려면 조각당 약 2,300토큰 이상이어야 함 → **3,000토큰, 겹침 10%** 로 결정 (학칙 예상 약 47조각)
- 청킹 설정은 데이터 소스를 만들 때만 정할 수 있어서 기존 데이터 소스를 지우고(삭제 정책 `DELETE`라 기존 벡터도 함께 삭제) 새로 만듦
- Sync는 모든 문서를 동시에 처리하므로, 대신 **문서를 하나씩 직접 수집**(`ingest-knowledge-base-documents`)하고 문서마다 끝난 뒤 70초 쉬어 분당 한도가 다시 차게 함

```bash
aws bedrock-agent delete-data-source --knowledge-base-id $KB_ID --data-source-id CFWNXA98TI
aws bedrock-agent create-data-source --knowledge-base-id $KB_ID --name campus-guide-docs-large \
  --data-source-configuration '{"type":"S3","s3Configuration":{"bucketArn":"arn:aws:s3:::campus-guide-docs-esther","inclusionPrefixes":["raw/"]}}' \
  --vector-ingestion-configuration '{"chunkingConfiguration":{"chunkingStrategy":"FIXED_SIZE","fixedSizeChunkingConfiguration":{"maxTokens":3000,"overlapPercentage":10}}}'

# 문서마다 (작은 문서부터)
aws bedrock-agent ingest-knowledge-base-documents --knowledge-base-id $KB_ID --data-source-id $DS_ID \
  --cli-input-json '{"documents":[{"content":{"dataSourceType":"S3","s3":{"s3Location":{"uri":"s3://campus-guide-docs-esther/raw/..."}}}}]}'
# → 상태가 INDEXED가 될 때까지 기다린 뒤 70초 쉬고 다음 문서
```

**수정 후 확인 결과**

- KB 로그: 8개 문서 모두 `INDEXED`, `EMBEDDING_FAILED` 0건, `failed_to_create` 0
- 인덱스 조각 수 = 로그의 생성 조각 수 합계 = **126개** (빠진 조각 없음)

| 문서 | 생성 조각 | 들어간 쪽 범위 |
| --- | --- | --- |
| 학칙 제2298호 | 51 | 4~110쪽 |
| 교육과정해설 졸업이수학점기준 | 35 | 1~68쪽 |
| 학사운영규정 | 19 | 1~40쪽 |
| 교양교육과정 운영지침 | 9 | 1~17쪽 |
| 장학생 선발 및 운영 지침 | 6 | 1~12쪽 |
| 안내문-4 / 학사일정 / 장학금 규정 | 3 / 2 / 1 | 전체 |

- 검색 테스트: 이전에는 안 나오던 학칙 13~19쪽(휴학·졸업), 53쪽이 검색 결과에 나옴
- 남은 영향 (보고서의 한계·개선점):
  - 조각이 커서(약 3천 자) 검색 정밀도가 300토큰보다 떨어질 수 있음
  - 출처 쪽수는 조각이 시작하는 쪽 하나만 표시됨
  - 답변 생성에 들어가는 글자 수가 늘어 질문당 비용이 커짐
- 한도가 올라가면 기본 청킹(300토큰)으로 되돌리는 것이 좋음

| 캡처 | 내용 |
| --- | --- |
| `debug-05-before.png` | CloudWatch 로그의 `EMBEDDING_FAILED ... 429` |
| `debug-05-after.png` | 다시 넣은 뒤 `INDEXED created=51 failed=0` |

**배운 점**

- Sync 통계의 "실패 0개"만 믿으면 안 됨. 문서별 조각 수나 KB 로그로 실제로 다 들어갔는지 확인해야 함
- KB 로그(CloudWatch)는 처음부터 켜 두는 것이 좋음. API 상태만으로는 문서 안에서 일부 조각이 실패한 것을 알 수 없음

---

## 오류 6. CORS 설정 직후 사전 요청(OPTIONS) 404

| 항목 | 내용 |
| --- | --- |
| 발생 일시 | 2026-11-30 21:10 |
| 단계 | 8-4. CORS 허용 |
| 관련 리소스 | `campus-guide-api` (`$default` 스테이지) |

**오류 현상**

- 무엇을 했을 때: `update-api --cors-configuration`으로 CloudFront 주소를 허용한 바로 뒤, 브라우저와 같은 사전 요청을 `curl`로 보냄

```
$ curl -X OPTIONS https://<api-id>.execute-api.ap-northeast-2.amazonaws.com/chat \
    -H "Origin: https://db42d44ecese.cloudfront.net" -H "Access-Control-Request-Method: POST" ...
HTTP/2 404
```

**원인**

- HTTP API는 CORS를 설정하면 OPTIONS 요청에 API Gateway가 직접 답함. 그런데 바뀐 설정은 `$default` 스테이지에 **자동 배포된 뒤에** 적용됨. 확인을 너무 빨리 해서 아직 예전 설정(CORS 없음, OPTIONS 라우트 없음 → 404)이 응답함
- 확인 방법: `aws apigatewayv2 get-stages` → `LastDeploymentStatusMessage: Successfully deployed stage with deployment ID 'p9z1uc'` (12:10:37 UTC)

**수정 내용**

- 설정은 바꾸지 않고, 10초 뒤 같은 요청을 다시 보냄

**수정 후 확인 결과**

```
HTTP/2 204
access-control-allow-origin: https://db42d44ecese.cloudfront.net
access-control-allow-methods: OPTIONS,POST
access-control-allow-headers: content-type
access-control-max-age: 300
```

- 다른 출처(`https://evil.example.com`)로 보낸 요청에는 허용 헤더가 붙지 않음 → 브라우저는 CloudFront 주소에서 온 요청만 허용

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
