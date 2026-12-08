# 로컬 Claude Code에 붙여 넣을 지시문

터미널에서 `bash scripts/week4/run_all.sh`를 직접 실행하는 쪽이 가장 안전해요. 그래도 Claude Code에 맡기고 싶으면 아래를 그대로 붙여 넣으세요.

시작하기 전에 직접 할 것:

1. 저장소 폴더에서 `git checkout main && git pull`
2. `aws login` (브라우저 로그인은 사람만 할 수 있어요)
3. 맥 충전기 꽂고 뚜껑 열어 두기

---

```text
4주차 모니터링 실행을 맡길게. 나는 중간에 확인할 수 없으니 아래 규칙을 꼭 지켜줘.

[할 일]
1. 저장소 루트에서 `bash scripts/week4/run_all.sh` 를 백그라운드로 실행하고, 출력은 .week4/run_all.out 에 저장해.
   (약 1시간 걸려. 5분마다 .week4/run_all.out 끝부분만 읽어서 진행 상황을 확인해.)
2. 끝나면 docs/week4/results/STATUS.txt 와 종료 코드를 보고 아래 [끝난 뒤]대로 해.

[허용되는 명령: 이것만]
- bash scripts/week4/run_all.sh
- .venv/bin/python scripts/week4/week4_monitor.py cleanup   (종료 코드 3일 때만, 최대 2번)
- aws sts get-caller-identity   (출력의 계정 ID는 채팅에 옮기지 말 것)
- docs/week4/results/ 와 .week4/ 안의 파일 읽기, docs/week4/report-draft.md 쓰기

[금지]
- 위에 없는 aws 명령으로 리소스를 만들거나 바꾸거나 지우는 것 (콘솔 조작 포함)
- scripts/, infra/, backend/, docs/week4/questions.csv 등 저장소 파일 수정
- IAM 사용자·액세스 키 생성, 정책 권한 추가, 공개 설정 변경, 다른 리전 사용
- git commit / push, Claude Code 권한·설정 변경, sudo
- 실패했을 때 원인을 추측해서 직접 고치거나 다른 방법으로 우회하는 것
- 12자리 계정 ID, 액세스 키를 채팅·파일에 적는 것

[예상과 다르면]
- 스크립트가 멈추거나 오류가 나면 고치지 말고 멈춰. 스크립트가 알아서 정리(삭제)까지 해.
- 이해 안 되는 상황이면 아무것도 하지 말고, .week4/run.log 마지막 40줄을 요약해서 나한테 남겨.

[끝난 뒤]
- 종료 코드 0 (✅): docs/week4/results/summary.md 와 traffic_results.csv 를 읽고,
  docs/week4/report-template.md 형식으로 docs/week4/report-draft.md 초안을 써줘.
  숫자는 summary.md 에 있는 값만 쓰고, 답변 판정은 questions.csv 의 expected 와 비교해서 ✅/△/❌ 로 쓰되 "초안" 이라고 표시해.
  자동 판정이 "확인 필요" 인 질문은 따로 모아줘.
- 종료 코드 2 (⚠️ 실행 실패, 정리됨): 다시 실행하지 말고, run.log 마지막 40줄에서 어디서 왜 멈췄는지 요약해줘.
- 종료 코드 3 (🚨 정리 확인 안 됨): cleanup 을 실행해. 그래도 3이면 멈추고 "컬렉션이 남아 있을 수 있음, 직접 확인 필요" 라고 맨 위에 크게 적어줘.
- 종료 코드 4·10·11 (❌ 시작 전 멈춤): AWS는 바뀌지 않았어. 메시지만 요약해줘.
- 마지막에 STATUS.txt 내용을 그대로 보여줘.
```

---

중간에 Claude Code가 명령 실행 허락을 물으면 위 허용 목록에 있는 명령인지 보고 허락하세요. 목록에 없는 명령이면 거절하면 돼요.
