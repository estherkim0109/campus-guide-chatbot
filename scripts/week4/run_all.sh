#!/usr/bin/env bash
# 4주차 한 번에 실행: 패키지 준비 → 모의 실행(AWS 없음) → 계획 확인(dry-run) → 실제 실행(+자동 정리)
# 사용법 (저장소 루트에서, aws login 직후):  bash scripts/week4/run_all.sh
set -uo pipefail
cd "$(dirname "$0")/../.." || exit 1
export AWS_REGION=ap-northeast-2 AWS_DEFAULT_REGION=ap-northeast-2
mkdir -p .week4

echo "▶ 0/4 파이썬 패키지 준비 (.venv)"
if [ ! -x .venv/bin/python ]; then
  python3 -m venv .venv || { echo "❌ python3 venv 생성 실패"; exit 10; }
fi
.venv/bin/pip install -q --upgrade boto3 matplotlib certifi > .week4/pip.log 2>&1 \
  || { echo "❌ 패키지 설치 실패 (.week4/pip.log 확인)"; exit 10; }
PY=.venv/bin/python

echo "▶ 1/4 모의 실행 (가짜 AWS, 비용 없음)"
if ! $PY scripts/week4/selftest.py > .week4/selftest.log 2>&1; then
  tail -20 .week4/selftest.log
  echo "❌ 모의 실행 실패 → AWS는 건드리지 않고 멈춤"; exit 11
fi
tail -1 .week4/selftest.log

echo "▶ 2/4 계획 확인 (dry-run, 읽기 전용 점검)"
$PY scripts/week4/week4_monitor.py run --dry-run || { rc=$?; echo "❌ 사전 점검에서 멈춤 (AWS 변경 없음)"; exit $rc; }

echo "▶ 3/4 실제 실행 (약 1시간, 끝나면 KB·컬렉션 자동 삭제)"
AWAKE=""
command -v caffeinate >/dev/null 2>&1 && AWAKE="caffeinate -ims"   # 맥이 잠들지 않게
$AWAKE $PY scripts/week4/week4_monitor.py run
rc=$?

echo "▶ 4/4 결과"
cat docs/week4/results/STATUS.txt 2>/dev/null
case $rc in
  0) echo "✅ 끝. 결과: docs/week4/results/ (summary.md, captures/*.png)";;
  2) echo "⚠️ 실행 중 멈췄지만 과금 리소스는 정리됨. .week4/run.log 확인";;
  3) echo "🚨 정리가 확인되지 않음! 지금 실행: $PY scripts/week4/week4_monitor.py cleanup";;
  *) echo "❌ 종료 코드 $rc. .week4/run.log 확인";;
esac
exit $rc
