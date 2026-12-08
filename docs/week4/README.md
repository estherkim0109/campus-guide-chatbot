# 4주차: 서비스 모니터링 및 운영 결과 분석

3주차에 만든 챗봇을 다시 켜서 테스트 질문을 보내고, CloudWatch로 요청 수·응답 시간·오류·로그를 본 뒤 보고서를 씁니다. **명령 하나로 전부 자동으로 하고, 끝나면 비싼 리소스(Knowledge Base·OpenSearch 컬렉션)는 스스로 지워요.**

| 파일 | 내용 |
| --- | --- |
| [`captures.md`](captures.md) | 보고서에 넣을 캡처 목록 (자동 / 직접) |
| [`questions.csv`](questions.csv) | 테스트 질문 33개와 문서 기준 정답 |
| [`report-template.md`](report-template.md) | 보고서 틀 (빈칸 채우기) |
| [`local-claude-prompt.md`](local-claude-prompt.md) | 로컬 Claude Code에 맡길 때 붙여 넣을 지시문 |
| [`../../scripts/week4/week4_monitor.py`](../../scripts/week4/week4_monitor.py) | 실행 스크립트 |
| [`../../scripts/week4/run_all.sh`](../../scripts/week4/run_all.sh) | 한 번에 실행 (모의 실행 → 점검 → 실행) |
| `results/` | 실행하면 생기는 결과 (그래프 PNG, CSV, 요약) |

## 1. 실행 방법 (터미널 3줄)

맥 충전기를 꽂고, 뚜껑을 연 채로 두세요 (약 1시간).

```bash
cd ~/campus-guide-chatbot          # 저장소 폴더 (위치가 다르면 바꿔 주세요)
git checkout main && git pull       # 4주차 파일 받기
aws login                           # 브라우저에서 로그인
bash scripts/week4/run_all.sh       # 끝. 자리를 비워도 됩니다
```

끝나면 화면 마지막 줄과 `docs/week4/results/STATUS.txt`를 보세요.

| 마지막 줄 | 뜻 | 할 일 |
| --- | --- | --- |
| ✅ 끝 | 성공, 정리까지 확인됨 | `results/summary.md`와 `results/captures/` 보고 보고서 작성 |
| ⚠️ 실행 중 멈췄지만 정리됨 | 비용 걱정 없음 | `.week4/run.log` 끝부분 확인 (Claude에게 보여 줘도 됨) |
| 🚨 정리가 확인되지 않음 | **컬렉션이 남아 시간당 과금 중일 수 있음** | `aws login` 후 `.venv/bin/python scripts/week4/week4_monitor.py cleanup` |
| ❌ 사전 점검에서 멈춤 | AWS는 아무것도 바뀌지 않음 | 메시지 확인 |

> 로컬 Claude Code에 맡기고 싶으면 [`local-claude-prompt.md`](local-claude-prompt.md)를 붙여 넣으세요. 다만 **터미널에서 직접 실행하는 쪽이 가장 안전해요.** 스크립트가 정해진 일만 하고, 중간에 누가 "알아서 고치는" 일이 없어요.

## 2. 스크립트가 하는 일 (순서대로)

| 단계 | 하는 일 | 걸리는 시간 |
| --- | --- | --- |
| 0 | 모의 실행: 가짜 AWS로 전체 흐름을 먼저 돌려 봄 (비용 0) | 수 초 |
| 1 | 사전 점검 (읽기 전용): 계정, 문서 버킷, Lambda, API, 모델 호출, 남은 리소스, 질문 수 | 1분 |
| 2 | KB 다시 만들기: KB 역할 → OpenSearch 정책 3개 → 컬렉션 → 벡터 인덱스 → KB → 데이터 소스 (3주차와 같은 설정) | 10~15분 |
| 3 | 문서 8개를 하나씩 수집, 문서마다 70초 쉼 (Titan 분당 60회 한도, [3주차 오류 5](../week3/debugging-log.md)) | 약 20분 |
| 4 | Lambda를 새 KB에 연결 (환경 변수 `KB_ID`, chat 역할 정책의 KB ID만 교체) | 1분 |
| 5 | 모니터링 설정: 메트릭 필터 4개, 알람 2개, 대시보드 `campus-guide-week4` | 1분 |
| 6 | 테스트 트래픽: 질문 33개(4초 간격) → 오류 테스트 5개 → 동시 요청 12개 → 3분 쉬고 반복 질문 5개 | 약 10분 |
| 7 | 4분 기다린 뒤 그래프 PNG 저장, Logs Insights 쿼리 9개 | 5분 |
| 8 | **정리**: KB 로그 전달 → 데이터 소스 → KB → 컬렉션 → 정책 3개 → KB 역할 삭제, 그리고 남은 게 없는지 확인 | 5~10분 |

8단계는 **중간에 오류가 나거나 Ctrl+C로 멈춰도 항상 실행돼요.**

## 3. 안전장치

| 걱정 | 막는 방법 |
| --- | --- |
| 엉뚱한 리소스를 지움 | 지울 수 있는 이름이 스크립트에 고정돼 있음 (허용 목록). 그리고 이 스크립트가 만들 때 붙인 태그 `ManagedBy=week4-script`가 있어야만 지움. 태그 없는 같은 이름 리소스가 있으면 **시작도 안 하고 멈춤** |
| 권한을 넓힘 | IAM 사용자·액세스 키를 만들지 않음. 역할 정책은 `scripts/week4/policies/*.json`(3주차 `infra/` 정책의 사본)을 그대로 쓰고 `<ACCOUNT_ID>` 같은 자리표시자만 채움. `*` 권한이나 `iam:` 권한이 들어 있으면 멈춤 |
| 외부 공개 범위 변경 | S3 버킷 정책, CloudFront, API 설정은 읽기만 함. 문서 버킷은 목록만 읽음 |
| 다른 리전에 생성 | 리전을 `ap-northeast-2`로 고정 |
| 요청 폭주·과금 | `/chat` 호출 최대 80회, 질문 최대 50개, 전체 실행 최대 110분. 넘으면 멈추고 정리 |
| 컬렉션 과금이 계속됨 | 끝나면(실패해도) 자동 삭제 후 `list-knowledge-bases`·`list-collections`가 비었는지 확인. 확인 못 하면 🚨 표시 |
| 계정 ID 노출 | 결과 파일과 화면 출력에서 12자리 숫자를 가림. 그래프 PNG는 범례 이름을 직접 지정해 ID가 안 나옴. 마지막에 결과 폴더를 다시 검사 |
| 루트 계정 사용 | 루트로 실행하면 멈춤 |
| 알림 메일 폭탄 | 알람에 알림(SNS)을 연결하지 않음. 상태만 기록 |

**한 가지 그대로 둔 것:** OpenSearch 컬렉션의 네트워크 정책은 3주차처럼 퍼블릭 엔드포인트예요. 접근은 데이터 접근 정책으로 KB 역할과 실행한 사람만 허용돼 있고, 한 시간 안에 지워요.

## 4. 비용

| 항목 | 예상 |
| --- | --- |
| OpenSearch Serverless 컬렉션 (약 1시간) | 약 0.3~0.5달러 (수백 원) |
| Claude Haiku 4.5 답변 (약 50회) | 수십 원 |
| Titan 임베딩 (문서 8개 + 질문) | 1원 미만 |
| 대시보드·알람 2개·커스텀 지표 4개 | 무료 범위 (대시보드 3개, 알람 10개까지 무료) |
| Lambda, API Gateway, CloudWatch Logs | 사실상 0원 |

## 5. 끝난 뒤 남는 것

| 남는 것 | 이유 | 지우는 법 |
| --- | --- | --- |
| 대시보드 `campus-guide-week4`, 알람 2개, 메트릭 필터 4개 | 콘솔에서 직접 캡처할 수 있게 (무료 범위) | 제출 후 `.venv/bin/python scripts/week4/week4_monitor.py cleanup --all` |
| KB 로그 그룹 `/aws/vendedlogs/bedrock/knowledge-base/campus-guide-kb` | 수집 로그 캡처용 (30일 보관, 거의 0원) | 위와 같음 |
| Lambda `KB_ID` | 지워진 KB를 가리킴 (3주차 끝과 같은 상태). `/chat`은 "지식 베이스를 찾을 수 없습니다" 응답 | 다시 쓸 때 스크립트를 다시 실행 |

지표와 로그는 KB를 지운 뒤에도 남아요. 그래서 **콘솔 캡처는 내일 해도 돼요** ([`captures.md`](captures.md)).

## 6. 질문 목록 바꾸기

[`questions.csv`](questions.csv)를 엑셀이나 편집기로 고치면 돼요.

| 열 | 뜻 |
| --- | --- |
| `type` | `normal` 문서에 답이 있음, `out_of_scope` 문서에 없음(거절해야 정상), `edge` 짧은 말·구어체·영어·잘못된 전제·프롬프트 주입 등 |
| `expected` | 원문 기준 정답 (보고서 판정용) |
| `keywords` | 자동 1차 판정용. `|`는 "모두 있어야 함", `;`는 "이 중 하나" |
| `must_not` | 답에 있으면 안 되는 문구 (예: 시스템 프롬프트 노출) |
| `repeat` | `yes`면 3분 쉬고 한 번 더 물어 응답 시간 비교 |

자동 판정은 키워드만 보는 거라, 보고서의 최종 판정(✅/△/❌)은 답변을 원문과 비교해서 정해야 해요.
