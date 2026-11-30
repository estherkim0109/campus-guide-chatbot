# 3주차 RAG 챗봇 MVP 배포 가이드

학생 질문 → Knowledge Base 검색 → Claude 답변 생성 → 웹 화면에 답변과 출처 표시까지 이어지는 MVP를 2주차 AWS 환경 위에 배포하는 순서입니다. 위에서부터 차례대로 따라 하면 됩니다.

> **로컬 Claude Code로 진행해도 돼요.** 저장소 폴더에서 `aws login` 후 Claude Code에 "docs/week3/README.md 순서대로 진행해줘"라고 하면 CLI 단계를 대신 실행할 수 있어요. 콘솔 단계(3, 7)는 직접 해야 해요.

## 0. 이번 주에 만드는 것

| 구분 | 이름 | 역할 |
| --- | --- | --- |
| Knowledge Base | `campus-guide-kb` | 문서 버킷 `raw/`를 읽어 조각내고(청킹) Titan Embeddings V2로 임베딩 |
| 벡터 저장소 | OpenSearch Serverless 컬렉션 (자동 생성) | 임베딩 저장·검색 ⚠️ **켜 두는 동안 계속 과금** |
| IAM 역할 | `campus-guide-chat-role` | 질문 응답 Lambda 전용. 로그 + Bedrock 검색·모델 호출만 허용 |
| Lambda | `campus-guide-chat` | `backend/chat/lambda_function.py`. RetrieveAndGenerate 호출, 답변 + 출처 반환 |
| API Gateway | `campus-guide-api`에 `POST /chat` 추가 | 2주차 HTTP API 재사용 (호출 제한도 그대로 적용) |
| 웹 | `campus-guide-web-esther` + CloudFront | `frontend/` 정적 파일. 버킷은 비공개 유지, CloudFront로만 접근 |

```
학생 브라우저 → CloudFront → S3(campus-guide-web-esther)       : 웹 화면
학생 브라우저 → API Gateway POST /chat → Lambda campus-guide-chat
                 → Bedrock Knowledge Base (OpenSearch Serverless 검색)
                 → Claude 답변 생성 → 답변 + 출처 JSON
```

**캡처 표시:** 📸 가 붙은 단계는 보고서용 캡처를 해 두세요. 캡처 전에 화면에 보이는 **12자리 계정 ID는 가리기**.

## 1. 터미널 준비

```bash
cd ~/campus-guide-chatbot      # 저장소 폴더 (위치가 다르면 바꿔 주세요)
git pull                        # 이 가이드와 코드 받기
aws login                       # 임시 자격 증명 (만료되면 다시 실행)

export AWS_REGION=ap-northeast-2
ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
echo $ACCOUNT_ID                # 12자리 숫자가 나오면 OK (어디에도 붙여넣지 마세요)
```

> macOS 기본 셸(zsh)에서는 `$ACCOUNT_ID:role`처럼 변수 바로 뒤에 `:문자`가 오면 `:r` 같은 수식어로 해석돼 값이 깨져요. 이 가이드는 그런 곳을 `${ACCOUNT_ID}`처럼 중괄호로 감쌌으니 그대로 복사해 쓰세요.
>
> 터미널 창을 새로 열면 변수(`ACCOUNT_ID`, `KB_ID` 등)가 사라져요. 그때는 해당 `export`/대입 줄만 다시 실행하세요.

## 2. 문서 올리기

학사·장학·졸업요건 문서를 각 폴더에 올립니다. 지원 형식은 PDF, DOCX, TXT, MD, HTML, CSV 등이고 파일당 50MB 이하예요.

```bash
aws s3 cp ./학사안내.pdf       s3://campus-guide-docs-esther/raw/academic/
aws s3 cp ./장학금_지급규정.pdf s3://campus-guide-docs-esther/raw/scholarship/
aws s3 cp ./졸업요건.pdf       s3://campus-guide-docs-esther/raw/graduation/

aws s3 ls s3://campus-guide-docs-esther/raw/ --recursive    # 📸 ① 업로드된 문서 목록
```

- 2주차에 넣은 테스트 파일이 의미 없는 내용이면 지워 주세요 (답변 품질이 떨어져요).
- 스캔 이미지로만 된 PDF는 글자를 못 읽을 수 있어요. 텍스트를 드래그할 수 있는 PDF인지 확인하세요.

## 3. Bedrock 모델 확인

1. 콘솔 상단 리전이 **아시아 태평양(서울)** 인지 확인합니다.
2. **Amazon Bedrock → Model catalog**에서 Anthropic Claude 모델을 하나 열어 봅니다. 처음 쓰는 계정이면 **사용 목적 양식(use case details)** 제출 안내가 나와요. 제출하면 보통 바로 쓸 수 있어요.
3. 답변 생성에 쓸 모델 ID를 고릅니다. 서울 리전은 대부분의 Claude 모델을 **교차 리전 추론 프로필**(`apac.` 또는 `global.`로 시작)로 호출해요.

```bash
aws bedrock list-inference-profiles \
  --query "inferenceProfileSummaries[?contains(inferenceProfileId,'anthropic')].inferenceProfileId" \
  --output table
```

- 수업 과제라면 **이름에 `haiku`가 들어간 것 중 버전이 가장 높은 것**을 추천해요. 빠르고 저렴해요.
- 고른 값을 변수에 넣어 둡니다. 아래는 형식 예시라 실제로 목록에 나온 값으로 바꿔 주세요.

```bash
MODEL_ID=global.anthropic.claude-haiku-4-5-20251001-v1:0   # ← 목록에 나온 값으로 교체
```

> 서울 리전에는 Haiku 4.5의 `apac.` 프로필이 없고 `global.`만 있어요. 목록에 보여도 계정에 열리지 않은 모델은 `AccessDeniedException ... is not available for this account`가 나니, 아래처럼 한 번 호출해 보고 고르세요.
>
> ```bash
> aws bedrock-runtime converse --model-id "$MODEL_ID" \
>   --messages '[{"role":"user","content":[{"text":"안녕"}]}]' --inference-config maxTokens=20
> ```

## 4. Knowledge Base 만들기 (콘솔)

**Amazon Bedrock → Knowledge Bases → Create → Knowledge Base with vector store**

| 단계 | 설정 |
| --- | --- |
| 이름 | `campus-guide-kb` |
| IAM 권한 | **Create and use a new service role** (Bedrock이 S3·OpenSearch 접근용 역할을 자동 생성) |
| 데이터 소스 | Amazon S3, 이름 `campus-guide-docs`, S3 URI `s3://campus-guide-docs-esther/raw/` |
| 파싱·청킹 | 기본값 (Default parser, Default chunking 약 300토큰) |
| 임베딩 모델 | **Titan Text Embeddings V2** |
| 벡터 저장소 | **Quick create a new vector store → Amazon OpenSearch Serverless** |

만들기를 누르면 5~10분쯤 걸려요. 끝나면:

1. **Data source → `campus-guide-docs` 선택 → Sync**. 끝나면 동기화 기록에서 성공/실패 문서 수를 확인합니다. 📸 ② 동기화 성공 화면
2. 오른쪽 **Test knowledge base** 패널에서 3단계에서 고른 모델을 선택하고 질문을 해 봅니다. 답변 아래 출처가 나오면 성공. 📸 ③ 콘솔 테스트 화면
3. Knowledge Base 개요의 **Knowledge Base ID**(영문·숫자 10자리)를 복사합니다.

```bash
KB_ID=XXXXXXXXXX    # ← 복사한 값
```

> 문서를 추가·수정하면 다시 **Sync**를 눌러야 검색에 반영돼요.

## 5. Lambda 역할 만들기

질문 응답 Lambda는 S3를 직접 읽지 않고 Bedrock만 호출하므로, 2주차 역할과 따로 **최소 권한 역할**을 만듭니다.

```bash
aws iam create-role --role-name campus-guide-chat-role \
  --assume-role-policy-document file://infra/lambda-trust-policy.json

aws iam attach-role-policy --role-name campus-guide-chat-role \
  --policy-arn arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole

# 정책 파일의 <ACCOUNT_ID>, <KB_ID>를 실제 값으로 바꾼 사본을 /tmp에 만들어 등록 (저장소 파일은 그대로 둠)
sed -e "s/<ACCOUNT_ID>/$ACCOUNT_ID/g" -e "s/<KB_ID>/$KB_ID/g" \
  infra/campus-guide-chat-bedrock.json > /tmp/chat-policy.json

aws iam put-role-policy --role-name campus-guide-chat-role \
  --policy-name campus-guide-chat-bedrock \
  --policy-document file:///tmp/chat-policy.json
```

정책 내용([`infra/campus-guide-chat-bedrock.json`](../../infra/campus-guide-chat-bedrock.json)):

| 권한 | 대상 | 이유 |
| --- | --- | --- |
| `bedrock:RetrieveAndGenerate` | `*` | 이 API는 리소스 단위 제한을 지원하지 않음 |
| `bedrock:Retrieve` | `campus-guide-kb` 하나 | 우리 Knowledge Base만 검색 |
| `bedrock:InvokeModel`, `GetInferenceProfile` | 서울 리전의 Claude 추론 프로필 | 답변 생성 |
| `bedrock:InvokeModel` | Claude 기반 모델 (모든 리전) | 추론 프로필이 요청을 다른 아시아 리전으로 보낼 수 있어서 |

## 6. Lambda 만들기

```bash
zip -j /tmp/chat.zip backend/chat/lambda_function.py

aws lambda create-function --function-name campus-guide-chat \
  --runtime python3.13 --handler lambda_function.lambda_handler \
  --role arn:aws:iam::${ACCOUNT_ID}:role/campus-guide-chat-role \
  --zip-file fileb:///tmp/chat.zip \
  --timeout 30 --memory-size 256 \
  --environment "Variables={KB_ID=$KB_ID,MODEL_ID=$MODEL_ID}"
```

- `The role defined for the function cannot be assumed` 오류가 나면 역할이 아직 퍼지는 중이에요. 10초 뒤 다시 실행하세요.
- 기본 제한 시간 3초로는 답변 생성이 끝나지 않아서 30초로 늘렸어요.

**테스트 호출**

```bash
aws lambda invoke --function-name campus-guide-chat \
  --cli-binary-format raw-in-base64-out \
  --payload '{"body": "{\"question\": \"졸업하려면 몇 학점이 필요한가요?\"}"}' \
  /tmp/out.json && python3 -m json.tool --no-ensure-ascii /tmp/out.json     # 📸 ④ Lambda 테스트 결과

# 첫 호출로 로그 그룹이 생기면 보관 기간 30일 설정
aws logs put-retention-policy --log-group-name /aws/lambda/campus-guide-chat --retention-in-days 30
```

`statusCode: 200`과 `answer`, `sources`가 나오면 성공이에요. 오류가 나면 `/tmp/out.json`의 `code`와 CloudWatch 로그의 `chat_error` 이벤트를 보고 [디버깅 이력서](debugging-log.md)에 기록하세요.

**코드를 고친 뒤 다시 올릴 때**

```bash
zip -j /tmp/chat.zip backend/chat/lambda_function.py
aws lambda update-function-code --function-name campus-guide-chat --zip-file fileb:///tmp/chat.zip
```

## 7. API Gateway에 `POST /chat` 추가

```bash
API_ID=$(aws apigatewayv2 get-apis --query "Items[?Name=='campus-guide-api'].ApiId" --output text)

INTEGRATION_ID=$(aws apigatewayv2 create-integration --api-id $API_ID \
  --integration-type AWS_PROXY --payload-format-version 2.0 \
  --integration-uri arn:aws:lambda:${AWS_REGION}:${ACCOUNT_ID}:function:campus-guide-chat \
  --timeout-in-millis 30000 --query IntegrationId --output text)

aws apigatewayv2 create-route --api-id $API_ID \
  --route-key "POST /chat" --target integrations/$INTEGRATION_ID

aws lambda add-permission --function-name campus-guide-chat \
  --statement-id apigw-chat --action lambda:InvokeFunction \
  --principal apigateway.amazonaws.com \
  --source-arn "arn:aws:execute-api:$AWS_REGION:$ACCOUNT_ID:$API_ID/*/*/chat"
```

`$default` 스테이지는 자동 배포라서 바로 호출할 수 있어요. 2주차에 건 호출 제한(초당 5회, 버스트 10회)도 `/chat`에 그대로 적용돼요.

```bash
curl -s -X POST "https://$API_ID.execute-api.$AWS_REGION.amazonaws.com/chat" \
  -H "Content-Type: application/json" \
  -d '{"question": "휴학 신청은 언제까지 할 수 있나요?"}' | python3 -m json.tool --no-ensure-ascii   # 📸 ⑤ API 호출 결과
```

> 캡처할 때 API 주소의 `<api-id>` 부분은 가려도 되고, 보고서에는 서비스 접속 주소(CloudFront)만 적어도 돼요.

## 8. 웹 화면 배포 (S3 + CloudFront)

### 8-1. API 주소 설정 파일 만들기

```bash
sed "s#https://<api-id>.execute-api.ap-northeast-2.amazonaws.com#https://$API_ID.execute-api.$AWS_REGION.amazonaws.com#" \
  frontend/config.example.js > frontend/config.js
cat frontend/config.js
```

`frontend/config.js`는 `.gitignore`에 들어 있어서 GitHub에 올라가지 않아요.

### 8-2. CloudFront 배포 만들기 (콘솔)

웹 버킷은 비공개로 두고 CloudFront만 읽을 수 있게 합니다 (아키텍처 구성도의 CloudFront → S3 구조).

**CloudFront → Create distribution**

1. 요금제 선택 화면이 나오면 **Free** 플랜을 고릅니다 (월 0원, WAF 기본 보호 포함). 요금제 화면이 없으면 기본 설정으로 진행하세요.
2. **Origin type: Amazon S3 → `campus-guide-web-esther`** 선택.
3. 비공개 버킷 접근 방식은 **권장 설정(Origin access control, OAC)** 을 그대로 둡니다. 버킷 정책을 자동으로 고쳐 준다는 안내가 나오면 허용하세요.
4. 만들어지면 **Settings → Edit → Default root object** 에 `index.html` 을 입력합니다.
5. **Distribution domain name**(`dxxxxxxxxxxxx.cloudfront.net`)을 복사합니다. 이것이 **서비스 접속 주소**예요.

```bash
WEB_URL=https://dxxxxxxxxxxxx.cloudfront.net     # ← 복사한 주소
DIST_ID=EXXXXXXXXXXXX                             # ← 배포 ID (목록의 ID 열)
```

### 8-3. 웹 파일 올리기

```bash
aws s3 sync frontend/ s3://campus-guide-web-esther/ --exclude "config.example.js" --exclude ".*"

# 파일을 고쳐서 다시 올렸을 때만: CloudFront 캐시 비우기
aws cloudfront create-invalidation --distribution-id $DIST_ID --paths "/*"
```

### 8-4. CORS 허용

웹 주소(CloudFront)와 API 주소가 달라서, API가 웹 주소에서 온 요청을 허용해야 브라우저가 응답을 읽을 수 있어요.

```bash
aws apigatewayv2 update-api --api-id $API_ID --cors-configuration \
  "{\"AllowOrigins\":[\"$WEB_URL\"],\"AllowMethods\":[\"POST\",\"OPTIONS\"],\"AllowHeaders\":[\"content-type\"],\"MaxAge\":300}"
```

> 내 컴퓨터에서 먼저 확인하고 싶으면 `cd frontend && python3 -m http.server 8000` 을 실행하고, 위 `AllowOrigins`에 `"http://localhost:8000"` 도 넣은 뒤 `http://localhost:8000` 을 여세요.

이제 `$WEB_URL` 을 브라우저로 열고 질문해 봅니다.

## 9. 대표 질문으로 동작 확인 📸

[`test-results.md`](test-results.md)의 대표 질문을 웹 화면에서 하나씩 물어보고 결과를 표에 채웁니다. 꼭 남길 캡처:

| 번호 | 캡처 | 확인할 점 |
| --- | --- | --- |
| ⑥ | 웹 화면: 질문 + 답변 + 출처 (분야별 1개 이상) | 답변 문장 뒤 `[1]` 번호, 아래 출처 문서명·쪽수·발췌 |
| ⑦ | 문서에 없는 질문 (예: "학식 메뉴 알려줘") | 지어내지 않고 "찾지 못했습니다"라고 답하는지 |
| ⑧ | CloudWatch Logs `/aws/lambda/campus-guide-chat` | `chat_answer` 로그 (질문, 출처 수, 응답 시간) |
| ⑨ | CloudFront 배포 화면 또는 브라우저 주소창 | 서비스 접속 주소 |

## 10. 비용 관리 ⚠️ 꼭 읽기

| 리소스 | 비용 | 비고 |
| --- | --- | --- |
| **OpenSearch Serverless 컬렉션** | **켜져 있는 동안 시간당 과금.** 최소 용량 기준 시간당 약 0.24~0.5달러, 하루 약 8천~1만 7천 원, 한 달이면 수십만 원 | 질문을 안 해도 나가요 |
| Bedrock Claude (Haiku 계열) | 질문 1개당 1원 남짓 | 수십 번 테스트해도 수백 원 이하 |
| Titan Embeddings V2 | 문서 몇 개 임베딩은 1원 미만 | Sync할 때만 |
| Lambda, API Gateway, S3 | 사실상 0원 | 무료 범위 |
| CloudFront | Free 플랜이면 0원 | |

**과제 일정에 맞춰 이렇게 하세요.**

1. 캡처와 제출(채점·발표로 접속 주소가 필요한 기간 포함)이 끝나면 바로 정리합니다.
2. 며칠 이상 쉴 거면 지웠다가 다시 만드는 편이 싸요. 문서는 S3에 그대로 있어서 4단계(Knowledge Base 만들기 + Sync)만 다시 하면 돼요. 이때 **KB ID가 바뀌므로** Lambda 환경 변수와 5단계 정책을 새 ID로 다시 설정하세요.

**정리 순서**

> 4단계를 콘솔 대신 CLI로 만들었다면 역할·정책이 더 남아 있어요. [`resources.md`](resources.md)의 목록과 순서대로 지우세요.

1. **Bedrock → Knowledge Bases → `campus-guide-kb` → Delete**
2. **Knowledge Base를 지워도 OpenSearch 컬렉션은 남아요.** **Amazon OpenSearch Service → Serverless → Collections** 에서 `bedrock-knowledge-base-…` 컬렉션을 **Delete** 합니다.
3. 남은 게 없는지 확인합니다.

```bash
aws bedrock-agent list-knowledge-bases --query "knowledgeBaseSummaries[].name"
aws opensearchserverless list-collections --query "collectionSummaries[].name"
# 둘 다 [] 이 나와야 정상
```

Lambda, API, CloudFront, S3는 켜 둬도 거의 0원이라 남겨 둬도 돼요 (Knowledge Base가 없으면 `/chat`은 오류를 돌려줘요).

> **선택 사항:** Billing 콘솔 → Budgets에서 월 10달러 예산 알림을 만들어 두면 깜빡 잊어도 메일로 알려줘요.
>
> **참고:** 4단계 벡터 저장소에서 OpenSearch Serverless 대신 **Amazon S3 Vectors**를 고르면 시간당 고정 요금이 없어 훨씬 싸요. 다만 기획서의 구성(OpenSearch Serverless)과 달라지므로, 바꾼다면 보고서에 이유(비용)를 적어 주세요.
