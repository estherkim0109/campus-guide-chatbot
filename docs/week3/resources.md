# 3주차에 만든 AWS 리소스 목록 (삭제용)

4단계 Knowledge Base는 콘솔 Quick create 대신 **CLI로 하나씩 만들었어요.** 그래서 KB를 지워도 남는 리소스가 콘솔 방식보다 많아요. 정리할 때는 아래 순서대로 지우세요. 계정 ID는 `<ACCOUNT_ID>`로 가렸어요.

## 리소스

| 단계 | 종류 | 이름 | ID / ARN | 과금 |
| --- | --- | --- | --- | --- |
| 2 | S3 객체 | `s3://campus-guide-docs-esther/raw/{academic,graduation,scholarship}/*.pdf` (7개) | | 거의 0원 |
| 4 | IAM 역할 | `campus-guide-kb-role` (인라인 정책 `campus-guide-kb-access`) | `arn:aws:iam::<ACCOUNT_ID>:role/campus-guide-kb-role` | 없음 |
| 4 | AOSS 암호화 정책 | `campus-guide-kb-enc` (AWS 소유 키) | | 없음 |
| 4 | AOSS 네트워크 정책 | `campus-guide-kb-net` (퍼블릭 엔드포인트) | | 없음 |
| 4 | AOSS 데이터 접근 정책 | `campus-guide-kb-access` (KB 역할 + `dev-esther`) | | 없음 |
| 4 | **AOSS 컬렉션** | `campus-guide-kb` (VECTORSEARCH, 대기 복제본 끔) | `tzvbp73x41pvkphi2f1m` | ⚠️ **켜 두는 동안 시간당 과금** |
| 4 | AOSS 인덱스 | `bedrock-knowledge-base-default-index` (컬렉션 안, 1024차원 faiss/hnsw) | | 컬렉션과 함께 삭제 |
| 4 | Bedrock Knowledge Base | `campus-guide-kb` (Titan Text Embeddings V2, 1024차원) | `E85CCO34NU` | 없음 (임베딩은 Sync할 때만) |
| 4 | Bedrock 데이터 소스 | `campus-guide-docs-large` (`raw/` 접두사, 고정 크기 3000토큰·겹침 10%) | `6DTOC95DUO` | 없음 |
| 4 | CloudWatch 로그 그룹 | `/aws/vendedlogs/bedrock/knowledge-base/campus-guide-kb` (30일 보관) | | 거의 0원 |
| 4 | 로그 전달 (source / destination / delivery) | `campus-guide-kb-logs` / `campus-guide-kb-logs-cwl` / delivery | `AJBo5o3qMHaG0tjg` | 없음 |

- 만든 날짜: 2026-11-30
- 처음 만든 데이터 소스 `campus-guide-docs`(`CFWNXA98TI`, 기본 청킹)는 Titan 호출 한도 문제로 삭제함 ([디버깅 이력서 오류 5](debugging-log.md))
- 문서는 Sync 대신 문서별 직접 수집으로 넣었음. 문서를 추가하면 Sync를 써도 되지만, 조각이 60개를 넘는 큰 문서는 다시 429가 날 수 있음
- 답변 생성 모델(5·6단계에서 사용): `global.anthropic.claude-haiku-4-5-20251001-v1:0`

| 5 | IAM 역할 | `campus-guide-chat-role` (`AWSLambdaBasicExecutionRole` + 인라인 `campus-guide-chat-bedrock`) | `arn:aws:iam::<ACCOUNT_ID>:role/campus-guide-chat-role` | 없음 |
| 6 | Lambda | `campus-guide-chat` (Python 3.13, 30초, 256MB, `NUM_RESULTS=3`) | | 거의 0원 |
| 6 | CloudWatch 로그 그룹 | `/aws/lambda/campus-guide-chat` (30일 보관) | | 거의 0원 |
| 7 | API Gateway 통합·라우트 | `campus-guide-api`의 `POST /chat` (권한 문 `apigw-chat`) | 라우트 `6b9auyd` | 거의 0원 |

| 8 | CloudFront OAC | `campus-guide-web-oac` | `E235UB4KT556YS` | 없음 |
| 8 | CloudFront 배포 | `https://db42d44ecese.cloudfront.net` (기본 객체 `index.html`, HTTPS 리디렉션, PriceClass_200) | `ES8P1PDWJ41H6` | 프리 티어(월 1TB·1천만 요청) 안이면 0원 |
| 8 | S3 버킷 정책 | `campus-guide-web-esther` (위 배포만 `s3:GetObject` 허용) | | 없음 |
| 8 | S3 객체 | `campus-guide-web-esther/{index.html,app.js,style.css,config.js}` | | 거의 0원 |
| 8 | API CORS 설정 | `campus-guide-api` 허용 출처 = CloudFront 주소 | | 없음 |

남겨 둬도 되는 것(5~8단계)은 거의 0원이에요. 지우려면 라우트 → 통합 → Lambda → 역할 순서로 지웁니다.

설정 원본: [`infra/campus-guide-kb-trust-policy.json`](../../infra/campus-guide-kb-trust-policy.json), [`infra/campus-guide-kb-policy.json`](../../infra/campus-guide-kb-policy.json), 인덱스 생성 스크립트 [`infra/create_kb_index.py`](../../infra/create_kb_index.py)

## 정리 순서

시간당 과금되는 컬렉션이 핵심이에요. 아래 명령을 순서대로 실행합니다.

```bash
export AWS_REGION=ap-northeast-2
KB_ID=$(aws bedrock-agent list-knowledge-bases --query "knowledgeBaseSummaries[?name=='campus-guide-kb'].knowledgeBaseId" --output text)
DS_ID=$(aws bedrock-agent list-data-sources --knowledge-base-id $KB_ID --query "dataSourceSummaries[0].dataSourceId" --output text)

# 0) KB 로그 전달 해제
aws logs delete-delivery --id AJBo5o3qMHaG0tjg
aws logs delete-delivery-source --name campus-guide-kb-logs
aws logs delete-delivery-destination --name campus-guide-kb-logs-cwl
aws logs delete-log-group --log-group-name /aws/vendedlogs/bedrock/knowledge-base/campus-guide-kb

# 1) 데이터 소스 → Knowledge Base
aws bedrock-agent delete-data-source --knowledge-base-id $KB_ID --data-source-id $DS_ID
aws bedrock-agent delete-knowledge-base --knowledge-base-id $KB_ID

# 2) 컬렉션 (인덱스도 같이 지워짐) ⚠️ 과금 중지
aws opensearchserverless delete-collection --id tzvbp73x41pvkphi2f1m

# 3) 컬렉션 정책 (컬렉션 삭제가 끝난 뒤)
aws opensearchserverless delete-access-policy   --type data       --name campus-guide-kb-access
aws opensearchserverless delete-security-policy --type network    --name campus-guide-kb-net
aws opensearchserverless delete-security-policy --type encryption --name campus-guide-kb-enc

# 4) KB 역할
aws iam delete-role-policy --role-name campus-guide-kb-role --policy-name campus-guide-kb-access
aws iam delete-role --role-name campus-guide-kb-role

# 확인: 모두 [] 이면 정상
aws bedrock-agent list-knowledge-bases --query "knowledgeBaseSummaries[].name"
aws opensearchserverless list-collections --query "collectionSummaries[].name"
```

> 다시 만들 때는 컬렉션 ID와 KB ID가 바뀌어요. KB 역할 정책의 `<COLLECTION_ID>`, chat 역할 정책의 `<KB_ID>`, Lambda 환경 변수 `KB_ID`를 새 값으로 바꿔야 해요.
