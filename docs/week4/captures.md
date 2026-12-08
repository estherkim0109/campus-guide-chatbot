# 4주차 보고서 캡처 목록

**대부분 자동으로 만들어져요.** 스크립트가 CloudWatch에서 그래프를 PNG로 바로 받아 오고(`GetMetricWidgetImage`, 콘솔 로그인 필요 없음, 계정 ID 안 나옴), Logs Insights 결과와 질문별 결과는 표·차트 PNG로 그려요. 모두 `docs/week4/results/captures/`에 저장돼요.

콘솔 화면 캡처는 "실제로 CloudWatch 콘솔을 썼다"는 증거로 2~3장만 있으면 충분해요. **KB를 지운 뒤에도 지표·로그·대시보드는 남아 있어서 나중에 찍어도 돼요.**

## 자동 캡처

| 번호 | 파일 | 내용 | 과제 항목 | 보고서 위치 |
| --- | --- | --- | --- | --- |
| A1 | `c01_api_requests.png` | API 요청 수, 4xx(버스트 때 429 포함), 5xx | 1 요청 수·오류 | 4-1 |
| A2 | `c02_api_latency.png` | API 응답 시간 평균·p90, Lambda 통합 시간 | 1 응답 시간 | 4-2 |
| A3 | `c03_lambda_invocations.png` | Lambda 호출·오류·제한·동시 실행 | 1 오류 | 4-1 |
| A4 | `c04_lambda_duration.png` | Lambda 실행 시간 평균·p90·최대 | 1 응답 시간 | 4-2 |
| A5 | `c05_chat_custom.png` | 로그에서 뽑은 지표: 답변 수, 출처 없는 답변 수, 오류 로그 수, RAG 시간 | 1 로그 | 4-3 |
| A6 | `c06_bedrock.png` | Bedrock 모델별 호출 수·지연·제한 (Claude, Titan) | 1·3 지연 원인 | 4-2 |
| A7 | `c07_bedrock_tokens.png` | Claude 입력·출력 토큰 (비용 근거) | 4 비용 | 7 |
| A8 | `c08_alarm_slow.png` | 답변 지연 p90과 알람 기준선 6초 | 1 모니터링 | 2, 4-4 |
| A9 | `c09_alarm_errors.png` | Lambda 오류와 알람 기준선 | 1 모니터링 | 2, 4-4 |
| A10 | `c1x_q1_events.png` | Logs Insights: 결과 종류별 건수 | 1 로그 | 4-3 |
| A11 | `c1x_q2_latency.png` | Logs Insights: 응답 시간 통계 (평균, p50, p90, 최소, 최대) | 1 응답 시간 | 4-2 |
| A12 | `c1x_q3_timeline.png` | Logs Insights: 분 단위 답변 수·평균 시간 | 2 트래픽 | 4-1 |
| A13 | `c1x_q4_errors.png` | Logs Insights: 오류 코드별 건수 | 3 오류 | 6 |
| A14 | `c1x_q5_nosource.png` | Logs Insights: 출처 없이 답한 질문 | 3 출처 | 5 |
| A15 | `c1x_q6_slowest.png` | Logs Insights: 가장 느린 질문 10개 | 3 지연 | 6 |
| A16 | `c1x_q7_lambda_report.png` | Logs Insights: Lambda 콜드 스타트 수·초기화 시간·최대 메모리 | 4 인사이트 | 7 |
| A17 | `c1x_q8_kb_status.png`, `c1x_q9_kb_chunks.png` | KB 수집 로그: 상태별 건수, 조각 생성·실패 수 | 3 오류 | 3, 6 |
| A18 | `c20_kb_ingestion.png` | 문서별 수집 결과·걸린 시간 | 3 | 3 |
| A19 | `c21_latency_per_question.png` | 질문별 응답 시간 막대 (분야별 색) | 2·3 | 4-2 |
| A20 | `c22_status_codes.png` | 단계별 HTTP 상태 코드 (정상·오류 테스트·버스트) | 2 트래픽 | 4-1 |

그래프에는 테스트 단계(질문 시작, 오류 테스트, 버스트, 반복)가 세로선으로 표시돼요. 시간은 한국 시간(KST)이에요.

> 결과 파일: `summary.md`(숫자 요약), `traffic_results.csv`(질문·답변·출처·시간 전체, 엑셀에서 열림), `logs_insights.json`(쿼리 원본 결과)

## 직접 찍을 콘솔 캡처 (2~3장)

찍기 전에 **오른쪽 위 계정 메뉴의 12자리 계정 ID를 가리세요.**

| 번호 | 어디서 | 무엇을 | 필수 |
| --- | --- | --- | --- |
| M1 | CloudWatch → 대시보드 → `campus-guide-week4` | 대시보드 전체 화면. 오른쪽 위 시간 범위를 테스트한 시간대로 맞추기 (예: 절대 시간, 오늘 저녁 1시간) | ✅ |
| M2 | CloudWatch → Logs Insights | 로그 그룹 `/aws/lambda/campus-guide-chat` 선택, 아래 쿼리 실행 후 쿼리 + 결과 표가 함께 보이게 | ✅ |
| M3 | CloudWatch → 경보 → 모든 경보 | 알람 2개와 상태(정상/경보) 목록 | 선택 |

M2에 쓸 쿼리:

```
filter event = "chat_answer"
| stats count(*) as answers, avg(latency_ms) as avg_ms, pct(latency_ms, 90) as p90_ms, max(latency_ms) as max_ms by bin(5m)
```

## 이번에는 못 찍는 것

- **웹 화면 질문·답변**: KB를 자동으로 지우기 때문에 실행이 끝난 뒤에는 답변이 안 나와요. 3주차 캡처(⑥·⑦)를 다시 쓰거나, 꼭 필요하면 실행 중(질문 단계, 시작 후 약 35~45분)에 CloudFront 주소로 들어가 찍으세요. 실제 질문·답변 내용은 `traffic_results.csv`에 모두 있어요.
