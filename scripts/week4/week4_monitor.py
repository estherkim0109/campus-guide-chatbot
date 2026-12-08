#!/usr/bin/env python3
"""캠퍼스 길잡이 4주차: 서비스 모니터링 자동 실행 스크립트

한 번 실행하면 아래 순서로 진행하고, 끝나면(중간에 실패해도) 시간당 과금되는 리소스를 지웁니다.

  1) 사전 점검 (읽기 전용)              5) 테스트 트래픽 (질문 목록 + 오류·버스트 테스트)
  2) Knowledge Base 다시 만들기          6) 지표 그래프 PNG, Logs Insights 결과 저장
  3) 문서를 하나씩 수집 (Titan 분당 60회)  7) 결과 요약 + 계정 ID·비밀 값 검사
  4) 모니터링 설정 (메트릭 필터·알람·대시보드) 8) 정리: KB·컬렉션·KB 역할 삭제  ← 항상 실행

사용법 (저장소 루트에서)
  python scripts/week4/week4_monitor.py preflight        # 읽기 전용 점검만
  python scripts/week4/week4_monitor.py run --dry-run    # 계획만 출력 (AWS 변경 없음)
  python scripts/week4/week4_monitor.py run              # 실제 실행 (마지막에 자동 정리)
  python scripts/week4/week4_monitor.py cleanup          # 과금 리소스(KB 관련)만 정리
  python scripts/week4/week4_monitor.py cleanup --all    # 대시보드·알람·메트릭 필터까지 정리

안전장치 (자세한 설명은 docs/week4/README.md)
  - 리전은 ap-northeast-2로 고정. 아래 ALLOW 목록에 있는 이름의 리소스만 만들거나 지움
  - 지울 때는 이 스크립트가 붙인 태그(ManagedBy=week4-script)를 확인 (태그를 못 붙이는 정책류는 이름으로만)
  - IAM 사용자·액세스 키는 만들지 않음. 역할 정책은 scripts/week4/policies/*.json(infra/ 사본) 그대로 (자리표시자만 채움)
  - 공개 범위를 넓히는 변경 없음 (S3 버킷 정책, CloudFront, API 설정은 읽기만)
  - /chat 호출 수 상한 MAX_HTTP_REQUESTS, 전체 실행 시간 상한 MAX_RUN_MINUTES
  - 결과 파일과 화면 출력에서 12자리 계정 ID를 가림. 끝에 결과 폴더를 다시 검사
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import json
import os
import re
import signal
import ssl
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

# ───────────────────────── 설정 ─────────────────────────
REGION = "ap-northeast-2"
REPO = Path(__file__).resolve().parents[2]
QUESTIONS_CSV = REPO / "docs/week4/questions.csv"
POLICY_DIR = Path(__file__).resolve().parent / "policies"   # infra/ 정책의 사본 (이 스크립트만으로 실행되게)
OUT = REPO / "docs/week4/results"           # 보고서에 쓸 결과 (계정 ID 가린 것만)
CAPTURES = OUT / "captures"
STATE_DIR = REPO / ".week4"                  # 실행 상태·원본 로그 (.gitignore, 커밋 금지)
STATE_FILE = STATE_DIR / "state.json"
LOG_FILE = STATE_DIR / "run.log"

# 기존 리소스 (3주차에 만든 것. 읽기 + 아래 두 가지 변경만 함)
DOCS_BUCKET = "campus-guide-docs-esther"
DOCS_PREFIX = "raw/"
LAMBDA_NAME = "campus-guide-chat"            # 변경: 환경 변수 KB_ID 값만 새 KB로 교체
CHAT_ROLE = "campus-guide-chat-role"         # 변경: 인라인 정책을 infra/campus-guide-chat-bedrock.json(새 KB ID)으로 다시 등록
CHAT_ROLE_POLICY = "campus-guide-chat-bedrock"
API_NAME = "campus-guide-api"
LAMBDA_LOG_GROUP = "/aws/lambda/campus-guide-chat"

# 이번에 만들고 끝나면 지우는 리소스 (3주차 resources.md 4단계와 같은 이름)
KB_NAME = "campus-guide-kb"
KB_ROLE = "campus-guide-kb-role"
KB_ROLE_POLICY = "campus-guide-kb-access"
COLLECTION = "campus-guide-kb"
AOSS_ENC = "campus-guide-kb-enc"
AOSS_NET = "campus-guide-kb-net"
AOSS_ACCESS = "campus-guide-kb-access"
INDEX = "bedrock-knowledge-base-default-index"
DS_NAME = "campus-guide-docs-large"
KB_LOG_GROUP = "/aws/vendedlogs/bedrock/knowledge-base/campus-guide-kb"
KB_LOG_SOURCE = "campus-guide-kb-logs"
KB_LOG_DEST = "campus-guide-kb-logs-cwl"

# 이번에 만들고 남겨 두는 모니터링 리소스 (무료 범위. cleanup --all로 지움)
DASHBOARD = "campus-guide-week4"
ALARM_ERRORS = "campus-guide-chat-errors"
ALARM_SLOW = "campus-guide-chat-slow"
METRIC_NS = "CampusGuide"
METRIC_FILTERS = {
    # 필터 이름: (패턴, 지표 이름, 값, 단위)
    "campus-guide-chat-latency": ('{ $.event = "chat_answer" }', "ChatLatencyMs", "$.latency_ms", "Milliseconds"),
    "campus-guide-chat-answers": ('{ $.event = "chat_answer" }', "ChatAnswers", "1", "Count"),
    "campus-guide-chat-nosource": ('{ ($.event = "chat_answer") && ($.source_count = 0) }', "NoSourceAnswers", "1", "Count"),
    "campus-guide-chat-errorlogs": ('{ $.event = "chat_error" }', "ChatErrors", "1", "Count"),
}

ALLOW = {
    "iam_role": {KB_ROLE, CHAT_ROLE},
    "iam_role_policy": {(KB_ROLE, KB_ROLE_POLICY), (CHAT_ROLE, CHAT_ROLE_POLICY)},
    "aoss_collection": {COLLECTION},
    "aoss_security_policy": {AOSS_ENC, AOSS_NET},
    "aoss_access_policy": {AOSS_ACCESS},
    "kb": {KB_NAME},
    "data_source": {DS_NAME},
    "log_group": {KB_LOG_GROUP},
    "delivery_source": {KB_LOG_SOURCE},
    "delivery_destination": {KB_LOG_DEST},
    "lambda_env": {LAMBDA_NAME},
    "metric_filter": set(METRIC_FILTERS),
    "alarm": {ALARM_ERRORS, ALARM_SLOW},
    "dashboard": {DASHBOARD},
}

EMBED_MODEL = "amazon.titan-embed-text-v2:0"
TAGS = {"Project": "campus-guide", "Week": "4", "ManagedBy": "week4-script"}
DOC_EXTS = (".pdf", ".md", ".txt", ".csv", ".docx", ".html", ".htm")

# 상한값
MAX_HTTP_REQUESTS = 80        # /chat 호출 총 개수 상한 (오류 테스트·버스트 포함)
MAX_QUESTIONS = 50            # 질문 목록 최대 개수
QUESTION_INTERVAL_SEC = 4     # 질문 사이 간격 (질문마다 Titan 임베딩 1회 → 분당 60회 한도 아래로)
BURST_SIZE = 12               # 동시 요청 수 (API 호출 제한 초당 5·버스트 10 관찰용)
IDLE_BEFORE_REPEAT_SEC = 180  # 반복 질문 전에 쉬는 시간
INGEST_PAUSE_SEC = 70         # 문서 하나 수집 후 쉬는 시간 (Titan 분당 60회 한도 회복)
METRICS_WAIT_SEC = 240        # 트래픽 후 지표가 CloudWatch에 모일 때까지 대기
MAX_DOCS = 20
MAX_RUN_MINUTES = 110         # 이 시간을 넘기면 멈추고 정리
HTTP_TIMEOUT_SEC = 35

ACCOUNT_RE = re.compile(r"(?<!\d)\d{12}(?!\d)")
SECRET_RES = [
    re.compile(r"\b(AKIA|ASIA)[A-Z0-9]{16}\b"),
    re.compile(r"(?i)aws_secret_access_key|aws_session_token|SecretAccessKey|SessionToken"),
]

sleep = time.sleep   # selftest에서 바꿔 끼움


class SafetyStop(Exception):
    """예상하지 못한 상황. 즉흥적으로 고치지 않고 멈춘 뒤 정리한다."""


# ───────────────────────── 로그·마스킹 ─────────────────────────
_account_id = ""


def mask(text) -> str:
    s = str(text)
    if _account_id:
        s = s.replace(_account_id, "<ACCOUNT_ID>")
    return ACCOUNT_RE.sub("<12자리 숫자 가림>", s)


def now_utc() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def kst(t: dt.datetime) -> str:
    return t.astimezone(dt.timezone(dt.timedelta(hours=9))).strftime("%Y-%m-%d %H:%M:%S KST")


def log(msg: str, level: str = "INFO") -> None:
    line = f"[{now_utc().astimezone(dt.timezone(dt.timedelta(hours=9))).strftime('%H:%M:%S')}] {level:5} {mask(msg)}"
    print(line, flush=True)
    STATE_DIR.mkdir(exist_ok=True)
    with LOG_FILE.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def banner(msg: str) -> None:
    log("=" * 60)
    log(msg)
    log("=" * 60)


# ───────────────────────── 상태 파일 ─────────────────────────
def load_state() -> dict:
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    return {}


def save_state(state: dict) -> None:
    STATE_DIR.mkdir(exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


# ───────────────────────── AWS 세션 ─────────────────────────
def make_session():
    """기본 자격 증명을 먼저 쓰고, 없으면 `aws configure export-credentials`(aws login 등)로 받아 자동 갱신."""
    import boto3
    s = boto3.Session(region_name=REGION)
    try:
        s.client("sts", region_name=REGION).get_caller_identity()
        return s
    except Exception as e:  # noqa: BLE001
        log(f"기본 자격 증명 사용 불가 ({type(e).__name__}) → AWS CLI 자격 증명 사용")

    import botocore.session
    from botocore.credentials import RefreshableCredentials

    def fetch():
        p = subprocess.run(["aws", "configure", "export-credentials", "--format", "process"],
                           capture_output=True, text=True, timeout=120)
        if p.returncode != 0:
            raise SafetyStop("AWS CLI 자격 증명을 가져오지 못했습니다. `aws login`을 다시 실행해 주세요.")
        d = json.loads(p.stdout)
        exp = d.get("Expiration") or (now_utc() + dt.timedelta(minutes=10)).isoformat()
        return {"access_key": d["AccessKeyId"], "secret_key": d["SecretAccessKey"],
                "token": d.get("SessionToken"), "expiry_time": exp}

    creds = RefreshableCredentials.create_from_metadata(metadata=fetch(), refresh_using=fetch,
                                                        method="aws-cli-export")
    bs = botocore.session.get_session()
    bs._credentials = creds  # noqa: SLF001
    return boto3.Session(botocore_session=bs, region_name=REGION)


class AWS:
    """서비스별 클라이언트 (리전 고정)."""

    def __init__(self, session):
        self.s = session
        self._c = {}

    def __getattr__(self, name):
        svc = {"agent": "bedrock-agent", "agent_rt": "bedrock-agent-runtime", "brt": "bedrock-runtime",
               "apigw": "apigatewayv2", "cw": "cloudwatch", "lam": "lambda",
               "aoss": "opensearchserverless"}.get(name, name)
        if svc not in self._c:
            self._c[svc] = self.s.client(svc, region_name=REGION)
        return self._c[svc]


def err_code(e: Exception) -> str:
    return getattr(e, "response", {}).get("Error", {}).get("Code", type(e).__name__)


def allow(kind: str, name) -> None:
    if name not in ALLOW[kind]:
        raise SafetyStop(f"허용 목록에 없는 리소스라 멈춤: {kind} {name}")


def wait_until(desc: str, fn, timeout: int, every: int = 15):
    """fn()이 None이 아닌 값을 돌려줄 때까지 기다림."""
    start = time.monotonic()
    while True:
        v = fn()
        if v is not None:
            return v
        if time.monotonic() - start > timeout:
            raise SafetyStop(f"시간 초과: {desc} ({timeout}초)")
        sleep(every)


# ───────────────────────── 정책 파일 ─────────────────────────
def render_policy(filename: str, **subs) -> str:
    """저장소의 정책 JSON에서 자리표시자만 바꿈. 권한을 넓히는 내용이 없는지 확인."""
    text = (POLICY_DIR / filename).read_text(encoding="utf-8")
    for k, v in subs.items():
        text = text.replace(f"<{k}>", v)
    if re.search(r"<[A-Z_]+>", text):
        raise SafetyStop(f"{filename}: 채우지 못한 자리표시자가 남음")
    doc = json.loads(text)
    for st in doc.get("Statement", []):
        actions = st.get("Action", [])
        actions = [actions] if isinstance(actions, str) else actions
        if any(a == "*" or a.endswith(":*") or a.startswith("iam:") for a in actions):
            raise SafetyStop(f"{filename}: 넓은 권한(*, iam:)이 들어 있어 멈춤")
        if st.get("Effect") != "Allow" and st.get("Effect") != "Deny":
            raise SafetyStop(f"{filename}: 형식 오류")
    return json.dumps(doc)


# ───────────────────────── 1) 사전 점검 ─────────────────────────
def preflight(aws: AWS, strict_clean: bool = True) -> dict:
    """읽기 전용 점검. 문제가 있으면 SafetyStop."""
    global _account_id
    banner("1) 사전 점검 (읽기 전용)")
    info = {}
    ident = aws.sts.get_caller_identity()
    _account_id = ident["Account"]
    arn = ident["Arn"]
    if arn.endswith(":root"):
        raise SafetyStop("루트 계정으로 실행 중입니다. 루트로는 실행하지 않습니다.")
    info["account"] = _account_id
    info["caller_arn"] = arn
    log(f"리전 {REGION}, 호출자 {arn}")

    # 문서 버킷
    objs = aws.s3.list_objects_v2(Bucket=DOCS_BUCKET, Prefix=DOCS_PREFIX).get("Contents", [])
    docs = [o for o in objs if o["Key"].lower().endswith(DOC_EXTS) and o.get("Size", 0) > 0]
    if not docs:
        raise SafetyStop(f"s3://{DOCS_BUCKET}/{DOCS_PREFIX} 에 문서가 없습니다.")
    if len(docs) > MAX_DOCS:
        raise SafetyStop(f"문서가 {len(docs)}개로 상한({MAX_DOCS}) 초과")
    if any(o["Size"] > 50 * 1024 * 1024 for o in docs):
        raise SafetyStop("50MB를 넘는 문서가 있습니다.")
    info["docs"] = sorted(({"key": o["Key"], "size": o["Size"]} for o in docs), key=lambda d: d["size"])
    log(f"문서 {len(docs)}개 확인 (s3://{DOCS_BUCKET}/{DOCS_PREFIX})")

    # Lambda
    cfg = aws.lam.get_function_configuration(FunctionName=LAMBDA_NAME)
    env = (cfg.get("Environment") or {}).get("Variables", {})
    if not env.get("MODEL_ID"):
        raise SafetyStop("Lambda 환경 변수 MODEL_ID가 없습니다.")
    if not cfg.get("Role", "").endswith(f":role/{CHAT_ROLE}"):
        raise SafetyStop("Lambda 실행 역할이 campus-guide-chat-role이 아닙니다.")
    info["model_id"] = env["MODEL_ID"]
    info["lambda_env_before"] = env
    log(f"Lambda {LAMBDA_NAME} 확인 (MODEL_ID={env['MODEL_ID']}, NUM_RESULTS={env.get('NUM_RESULTS', '기본 5')})")
    aws.iam.get_role(RoleName=CHAT_ROLE)

    # API
    apis = [a for a in aws.apigw.get_apis().get("Items", []) if a.get("Name") == API_NAME]
    if len(apis) != 1:
        raise SafetyStop(f"API {API_NAME} 가 {len(apis)}개 있습니다 (1개여야 함).")
    api = apis[0]
    endpoint = api["ApiEndpoint"].rstrip("/")
    if not re.fullmatch(r"https://[a-z0-9]+\.execute-api\.ap-northeast-2\.amazonaws\.com", endpoint):
        raise SafetyStop("API 주소 형식이 예상과 다릅니다.")
    routes = [r["RouteKey"] for r in aws.apigw.get_routes(ApiId=api["ApiId"]).get("Items", [])]
    if "POST /chat" not in routes:
        raise SafetyStop("API에 POST /chat 라우트가 없습니다.")
    stage = next((s for s in aws.apigw.get_stages(ApiId=api["ApiId"]).get("Items", [])
                  if s.get("StageName") == "$default"), {})
    rs = stage.get("DefaultRouteSettings", {})
    info["api_id"] = api["ApiId"]
    info["chat_url"] = endpoint + "/chat"
    info["throttle"] = {"rate": rs.get("ThrottlingRateLimit"), "burst": rs.get("ThrottlingBurstLimit")}
    log(f"API {API_NAME} POST /chat 확인 (호출 제한 초당 {info['throttle']['rate']}, 버스트 {info['throttle']['burst']})")

    # 답변 모델 호출 가능 여부 (아주 짧은 호출 1번, 1원 미만)
    try:
        aws.brt.converse(modelId=env["MODEL_ID"],
                         messages=[{"role": "user", "content": [{"text": "ping"}]}],
                         inferenceConfig={"maxTokens": 5})
        log("답변 모델 호출 확인")
    except Exception as e:  # noqa: BLE001
        raise SafetyStop(f"답변 모델 호출 실패: {err_code(e)}")

    # 남아 있는 KB 관련 리소스
    left = leftovers(aws)
    info["leftovers"] = left
    if left:
        ours = all(v == "ours" for v in left.values())
        log(f"이미 있는 KB 관련 리소스: {left}", "WARN")
        if strict_clean:
            if ours:
                raise SafetyStop("이전 실행에서 남은 리소스가 있습니다. 먼저 `cleanup`을 실행하세요.")
            raise SafetyStop("이 스크립트가 만들지 않은 같은 이름의 리소스가 있습니다. 사람이 확인해야 합니다.")
    else:
        log("KB 관련 리소스 없음 (깨끗한 상태)")

    # 질문 목록
    qs = load_questions()
    planned = len(qs) + len(ERROR_TESTS) + BURST_SIZE + sum(1 for q in qs if q["repeat"])
    if planned > MAX_HTTP_REQUESTS:
        raise SafetyStop(f"예정 호출 {planned}회가 상한 {MAX_HTTP_REQUESTS}회를 넘습니다.")
    info["planned_requests"] = planned
    log(f"질문 {len(qs)}개, 예정 /chat 호출 {planned}회 (상한 {MAX_HTTP_REQUESTS})")

    # 정책 파일 렌더링 확인
    render_policy("campus-guide-kb-trust-policy.json", ACCOUNT_ID=_account_id)
    render_policy("campus-guide-kb-policy.json", ACCOUNT_ID=_account_id, COLLECTION_ID="x" * 20)
    render_policy("campus-guide-chat-bedrock.json", ACCOUNT_ID=_account_id, KB_ID="X" * 10)
    log("정책 파일 확인 (와일드카드 권한·iam 권한 없음)")
    log("사전 점검 통과")
    return info


def has_our_tag(tags) -> bool:
    if isinstance(tags, dict):
        return tags.get("ManagedBy") == TAGS["ManagedBy"]
    return any((t.get("key") or t.get("Key")) == "ManagedBy" and (t.get("value") or t.get("Value")) == TAGS["ManagedBy"]
               for t in tags or [])


def find_kb(aws: AWS):
    kbs = aws.agent.list_knowledge_bases(maxResults=100).get("knowledgeBaseSummaries", [])
    return [k for k in kbs if k.get("name") == KB_NAME]


def find_collection(aws: AWS):
    return aws.aoss.list_collections(collectionFilters={"name": COLLECTION}).get("collectionSummaries", [])


def kb_arn(kb_id: str) -> str:
    return f"arn:aws:bedrock:{REGION}:{_account_id}:knowledge-base/{kb_id}"


def leftovers(aws: AWS) -> dict:
    """KB 관련 리소스가 남아 있는지: {이름: 'ours'|'foreign'}"""
    found = {}
    for kb in find_kb(aws):
        tags = aws.agent.list_tags_for_resource(resourceArn=kb_arn(kb["knowledgeBaseId"])).get("tags", {})
        found[f"kb:{kb['knowledgeBaseId']}"] = "ours" if has_our_tag(tags) else "foreign"
    for c in find_collection(aws):
        tags = aws.aoss.list_tags_for_resource(resourceArn=c["arn"]).get("tags", [])
        found[f"collection:{c['id']}"] = "ours" if has_our_tag(tags) else "foreign"
    try:
        aws.iam.get_role(RoleName=KB_ROLE)
        tags = aws.iam.list_role_tags(RoleName=KB_ROLE).get("Tags", [])
        found[f"role:{KB_ROLE}"] = "ours" if has_our_tag(tags) else "foreign"
    except Exception as e:  # noqa: BLE001
        if err_code(e) != "NoSuchEntity":
            raise
    return found


# ───────────────────────── 2) KB 다시 만들기 ─────────────────────────
def caller_principal(aws: AWS, arn: str) -> str:
    """AOSS 데이터 접근 정책에 넣을 IAM 사용자/역할 ARN"""
    if ":user/" in arn:
        return arn
    m = re.match(r"arn:aws:sts::\d{12}:assumed-role/([^/]+)/", arn)
    if m:
        return aws.iam.get_role(RoleName=m.group(1))["Role"]["Arn"]
    raise SafetyStop("호출자 형식을 알 수 없어 멈춤")


def create_kb_stack(aws: AWS, info: dict, state: dict) -> None:
    banner("2) Knowledge Base 다시 만들기")
    acct = _account_id
    created = state.setdefault("created", {})

    # 2-1 KB 역할 (신뢰 정책만 먼저)
    allow("iam_role", KB_ROLE)
    role = aws.iam.create_role(
        RoleName=KB_ROLE,
        AssumeRolePolicyDocument=render_policy("campus-guide-kb-trust-policy.json", ACCOUNT_ID=acct),
        Description="campus-guide week4 KB role (auto-deleted)",
        Tags=[{"Key": k, "Value": v} for k, v in TAGS.items()])
    role_arn = role["Role"]["Arn"]
    created["kb_role"] = KB_ROLE
    save_state(state)
    log(f"IAM 역할 생성: {KB_ROLE}")

    # 2-2 AOSS 정책 3개 (3주차와 같은 구성)
    coll_res = [f"collection/{COLLECTION}"]
    allow("aoss_security_policy", AOSS_ENC)
    aws.aoss.create_security_policy(
        name=AOSS_ENC, type="encryption",
        policy=json.dumps({"Rules": [{"ResourceType": "collection", "Resource": coll_res}], "AWSOwnedKey": True}))
    created["aoss_enc"] = AOSS_ENC
    allow("aoss_security_policy", AOSS_NET)
    aws.aoss.create_security_policy(
        name=AOSS_NET, type="network",
        policy=json.dumps([{"Rules": [{"ResourceType": "collection", "Resource": coll_res}], "AllowFromPublic": True}]))
    created["aoss_net"] = AOSS_NET
    principal = caller_principal(aws, info["caller_arn"])
    allow("aoss_access_policy", AOSS_ACCESS)
    aws.aoss.create_access_policy(
        name=AOSS_ACCESS, type="data",
        policy=json.dumps([{
            "Rules": [
                {"ResourceType": "collection", "Resource": coll_res,
                 "Permission": ["aoss:DescribeCollectionItems", "aoss:CreateCollectionItems",
                                "aoss:UpdateCollectionItems"]},
                {"ResourceType": "index", "Resource": [f"index/{COLLECTION}/*"],
                 "Permission": ["aoss:CreateIndex", "aoss:DescribeIndex", "aoss:ReadDocument",
                                "aoss:WriteDocument", "aoss:UpdateIndex", "aoss:DeleteIndex"]},
            ],
            "Principal": [role_arn, principal],
        }]))
    created["aoss_access"] = AOSS_ACCESS
    save_state(state)
    log("OpenSearch Serverless 정책 3개 생성 (암호화: AWS 소유 키, 접근: KB 역할 + 실행자만)")

    # 2-3 컬렉션 ⚠️ 여기서부터 시간당 과금
    allow("aoss_collection", COLLECTION)
    c = aws.aoss.create_collection(name=COLLECTION, type="VECTORSEARCH", standbyReplicas="DISABLED",
                                   description="campus-guide week4 (auto-deleted)",
                                   tags=[{"key": k, "value": v} for k, v in TAGS.items()])
    coll_id = c["createCollectionDetail"]["id"]
    created["collection_id"] = coll_id
    state["collection_created_at"] = now_utc().isoformat()
    save_state(state)
    log(f"컬렉션 생성 요청: {COLLECTION} ({coll_id}) ⚠️ 지금부터 시간당 과금 (끝나면 자동 삭제)")

    def coll_ready():
        d = aws.aoss.batch_get_collection(ids=[coll_id]).get("collectionDetails", [])
        if d and d[0]["status"] == "FAILED":
            raise SafetyStop("컬렉션 생성 실패")
        return d[0] if d and d[0]["status"] == "ACTIVE" else None

    coll = wait_until("컬렉션 ACTIVE", coll_ready, timeout=20 * 60, every=20)
    coll_arn, coll_ep = coll["arn"], coll["collectionEndpoint"]
    log("컬렉션 ACTIVE")

    # 2-4 KB 역할 권한 (컬렉션 ID 채움)
    allow("iam_role_policy", (KB_ROLE, KB_ROLE_POLICY))
    aws.iam.put_role_policy(RoleName=KB_ROLE, PolicyName=KB_ROLE_POLICY,
                            PolicyDocument=render_policy("campus-guide-kb-policy.json",
                                                         ACCOUNT_ID=acct, COLLECTION_ID=coll_id))
    log("KB 역할 인라인 정책 등록 (policies/campus-guide-kb-policy.json)")

    # 2-5 벡터 인덱스 (infra/create_kb_index.py와 같은 설정)
    create_index(aws, coll_ep)

    # 2-6 Knowledge Base
    allow("kb", KB_NAME)

    def try_create_kb():
        try:
            return aws.agent.create_knowledge_base(
                name=KB_NAME, roleArn=role_arn, description="campus-guide week4 (auto-deleted)",
                knowledgeBaseConfiguration={"type": "VECTOR", "vectorKnowledgeBaseConfiguration": {
                    "embeddingModelArn": f"arn:aws:bedrock:{REGION}::foundation-model/{EMBED_MODEL}",
                    "embeddingModelConfiguration": {"bedrockEmbeddingModelConfiguration": {"dimensions": 1024}}}},
                storageConfiguration={"type": "OPENSEARCH_SERVERLESS", "opensearchServerlessConfiguration": {
                    "collectionArn": coll_arn, "vectorIndexName": INDEX,
                    "fieldMapping": {"vectorField": "bedrock-knowledge-base-default-vector",
                                     "textField": "AMAZON_BEDROCK_TEXT_CHUNK",
                                     "metadataField": "AMAZON_BEDROCK_METADATA"}}},
                tags=TAGS)["knowledgeBase"]
        except Exception as e:  # noqa: BLE001  역할·인덱스 권한이 퍼지는 중이면 ValidationException
            if err_code(e) in ("ValidationException", "AccessDeniedException"):
                log(f"KB 생성 재시도 대기 ({err_code(e)}: {str(e)[:120]})", "WARN")
                return None
            raise

    kb = wait_until("KB 생성", try_create_kb, timeout=6 * 60, every=30)
    kb_id = kb["knowledgeBaseId"]
    created["kb_id"] = kb_id
    save_state(state)

    def kb_ready():
        st = aws.agent.get_knowledge_base(knowledgeBaseId=kb_id)["knowledgeBase"]["status"]
        if st == "FAILED":
            raise SafetyStop("KB 상태 FAILED")
        return st if st == "ACTIVE" else None

    wait_until("KB ACTIVE", kb_ready, timeout=10 * 60, every=10)
    log(f"Knowledge Base ACTIVE: {kb_id}")

    # 2-7 데이터 소스 (3000토큰·겹침 10%, 3주차 오류 5 참고)
    allow("data_source", DS_NAME)
    ds = aws.agent.create_data_source(
        knowledgeBaseId=kb_id, name=DS_NAME,
        dataSourceConfiguration={"type": "S3", "s3Configuration": {
            "bucketArn": f"arn:aws:s3:::{DOCS_BUCKET}", "inclusionPrefixes": [DOCS_PREFIX]}},
        vectorIngestionConfiguration={"chunkingConfiguration": {
            "chunkingStrategy": "FIXED_SIZE",
            "fixedSizeChunkingConfiguration": {"maxTokens": 3000, "overlapPercentage": 10}}})["dataSource"]
    created["ds_id"] = ds["dataSourceId"]
    save_state(state)
    log(f"데이터 소스 생성: {DS_NAME}")

    # 2-8 KB 로그 → CloudWatch (수집 결과 확인용. 실패해도 계속)
    try:
        setup_kb_logs(aws, kb_id, state)
    except SafetyStop:
        raise
    except Exception as e:  # noqa: BLE001
        log(f"KB 로그 설정 실패 (계속 진행): {err_code(e)}", "WARN")


def create_index(aws: AWS, endpoint: str) -> None:
    from botocore.auth import SigV4Auth
    from botocore.awsrequest import AWSRequest
    body = {
        "settings": {"index": {"knn": True, "knn.algo_param.ef_search": 512}},
        "mappings": {"properties": {
            "bedrock-knowledge-base-default-vector": {
                "type": "knn_vector", "dimension": 1024,
                "method": {"name": "hnsw", "engine": "faiss", "space_type": "l2",
                           "parameters": {"ef_construction": 512, "m": 16}}},
            "AMAZON_BEDROCK_TEXT_CHUNK": {"type": "text"},
            "AMAZON_BEDROCK_METADATA": {"type": "text", "index": False},
        }},
    }
    data = json.dumps(body).encode()
    url = f"{endpoint.rstrip('/')}/{INDEX}"
    if not re.fullmatch(r"https://[a-z0-9]+\.ap-northeast-2\.aoss\.amazonaws\.com/" + INDEX, url):
        raise SafetyStop("컬렉션 주소 형식이 예상과 다릅니다.")

    def attempt():
        req = AWSRequest(method="PUT", url=url, data=data,
                         headers={"Content-Type": "application/json",
                                  "x-amz-content-sha256": hashlib.sha256(data).hexdigest()})
        SigV4Auth(aws.s.get_credentials().get_frozen_credentials(), "aoss", REGION).add_auth(req)
        status, text = raw_http(req.url, "PUT", data, dict(req.headers))
        if 200 <= status < 300 or "resource_already_exists" in text:
            return True
        if status in (401, 403, 404):  # 접근 정책이 퍼지는 중
            log(f"인덱스 생성 재시도 대기 (HTTP {status})", "WARN")
            return None
        raise SafetyStop(f"인덱스 생성 실패 HTTP {status}: {text[:200]}")

    wait_until("벡터 인덱스 생성", attempt, timeout=6 * 60, every=20)
    log("벡터 인덱스 생성 → 반영 대기 60초")
    sleep(60)


def setup_kb_logs(aws: AWS, kb_id: str, state: dict) -> None:
    created = state["created"]
    allow("log_group", KB_LOG_GROUP)
    try:
        aws.logs.create_log_group(logGroupName=KB_LOG_GROUP, tags=TAGS)
    except Exception as e:  # noqa: BLE001
        if err_code(e) != "ResourceAlreadyExistsException":
            raise
    created["kb_log_group"] = KB_LOG_GROUP
    aws.logs.put_retention_policy(logGroupName=KB_LOG_GROUP, retentionInDays=30)
    allow("delivery_source", KB_LOG_SOURCE)
    aws.logs.put_delivery_source(name=KB_LOG_SOURCE, resourceArn=kb_arn(kb_id), logType="APPLICATION_LOGS",
                                 tags=TAGS)
    created["kb_log_source"] = KB_LOG_SOURCE
    allow("delivery_destination", KB_LOG_DEST)
    dest = aws.logs.put_delivery_destination(
        name=KB_LOG_DEST, tags=TAGS,
        deliveryDestinationConfiguration={
            "destinationResourceArn": f"arn:aws:logs:{REGION}:{_account_id}:log-group:{KB_LOG_GROUP}"})
    created["kb_log_dest"] = KB_LOG_DEST
    dlv = aws.logs.create_delivery(deliverySourceName=KB_LOG_SOURCE,
                                   deliveryDestinationArn=dest["deliveryDestination"]["arn"], tags=TAGS)
    created["kb_delivery_id"] = dlv["delivery"]["id"]
    save_state(state)
    log(f"KB 로그 → CloudWatch Logs {KB_LOG_GROUP}")


# ───────────────────────── 3) 문서 수집 ─────────────────────────
def ingest_docs(aws: AWS, info: dict, state: dict) -> list:
    banner("3) 문서 하나씩 수집 (Titan 분당 60회 한도 → 문서마다 70초 쉼)")
    kb_id, ds_id = state["created"]["kb_id"], state["created"]["ds_id"]
    results = []
    docs = info["docs"]
    for i, d in enumerate(docs, 1):
        uri = f"s3://{DOCS_BUCKET}/{d['key']}"
        ident = {"dataSourceType": "S3", "s3": {"uri": uri}}
        t0 = time.monotonic()
        started = False
        for attempt in (1, 2):   # 일시 오류면 70초 쉬고 한 번만 다시 시도
            try:
                aws.agent.ingest_knowledge_base_documents(
                    knowledgeBaseId=kb_id, dataSourceId=ds_id,
                    documents=[{"content": {"dataSourceType": "S3", "s3": {"s3Location": {"uri": uri}}}}])
                started = True
                break
            except Exception as e:  # noqa: BLE001
                if err_code(e) in ("AccessDeniedException", "ValidationException", "ResourceNotFoundException"):
                    raise
                log(f"수집 요청 실패 {d['key']}: {err_code(e)} (시도 {attempt}/2)", "WARN")
                sleep(INGEST_PAUSE_SEC)
        if not started:
            results.append({"document": d["key"].rsplit("/", 1)[-1], "size_kb": round(d["size"] / 1024, 1),
                            "status": "REQUEST_FAILED", "reason": "수집 요청 2회 실패", "seconds": 0})
            continue

        def done():
            det = aws.agent.get_knowledge_base_documents(
                knowledgeBaseId=kb_id, dataSourceId=ds_id, documentIdentifiers=[ident]).get("documentDetails", [])
            st = det[0].get("status") if det else None
            if st in ("INDEXED", "FAILED", "METADATA_PARTIALLY_INDEXED", "METADATA_UPDATE_FAILED",
                      "PARTIALLY_INDEXED", "NOT_FOUND", "IGNORED"):
                return det[0]
            return None

        det = wait_until(f"문서 수집 {d['key']}", done, timeout=15 * 60, every=10)
        secs = int(time.monotonic() - t0)
        results.append({"document": d["key"].rsplit("/", 1)[-1], "size_kb": round(d["size"] / 1024, 1),
                        "status": det.get("status"), "reason": (det.get("statusReason") or "")[:200],
                        "seconds": secs})
        log(f"[{i}/{len(docs)}] {d['key']} → {det.get('status')} ({secs}초)")
        sleep(INGEST_PAUSE_SEC)   # 마지막 문서 뒤에도 쉼 (바로 이어지는 검색·질문도 Titan을 씀)
    bad = [r for r in results if r["status"] != "INDEXED"]
    if len(bad) == len(results):
        raise SafetyStop("모든 문서 수집이 실패했습니다.")
    if bad:
        log(f"수집 실패 문서 {len(bad)}개: {[b['document'] for b in bad]} (계속 진행, 요약에 기록)", "WARN")
    return results


def verify_retrieval(aws: AWS, state: dict) -> list:
    kb_id = state["created"]["kb_id"]
    checks = [("academic", "휴학 기간"), ("graduation", "졸업 이수 학점"), ("scholarship", "성적 장학금 평점 기준")]
    out = []
    for folder, q in checks:
        res = aws.agent_rt.retrieve(knowledgeBaseId=kb_id, retrievalQuery={"text": q},
                                    retrievalConfiguration={"vectorSearchConfiguration": {"numberOfResults": 3}})
        uris = [r.get("location", {}).get("s3Location", {}).get("uri", "") for r in res.get("retrievalResults", [])]
        ok = any(f"/{folder}/" in u for u in uris)
        out.append({"query": q, "expected_folder": folder, "ok": ok,
                    "top": [u.rsplit("/", 1)[-1] for u in uris]})
        log(f"검색 확인 '{q}' → {'OK' if ok else '기대 폴더 없음'} {[u.rsplit('/', 1)[-1] for u in uris]}")
        sleep(2)
    if not any(c["ok"] for c in out):
        raise SafetyStop("검색 확인이 모두 실패했습니다.")
    return out


def wire_lambda(aws: AWS, info: dict, state: dict) -> None:
    banner("Lambda를 새 KB에 연결")
    kb_id = state["created"]["kb_id"]
    allow("iam_role_policy", (CHAT_ROLE, CHAT_ROLE_POLICY))
    env = dict(aws.lam.get_function_configuration(FunctionName=LAMBDA_NAME)["Environment"]["Variables"])
    old_kb = env.get("KB_ID", "")
    # 지금 등록된 정책에서 옛 KB ID만 새 ID로 바꿈 (다른 권한은 그대로). 없으면 저장소 정책 사본 사용
    doc = None
    try:
        cur = aws.iam.get_role_policy(RoleName=CHAT_ROLE, PolicyName=CHAT_ROLE_POLICY)["PolicyDocument"]
        cur_text = cur if isinstance(cur, str) else json.dumps(cur)
        if old_kb and re.fullmatch(r"[A-Z0-9]{10}", old_kb) and f"knowledge-base/{old_kb}" in cur_text:
            doc = cur_text.replace(f"knowledge-base/{old_kb}", f"knowledge-base/{kb_id}")
            how = "현재 정책에서 KB ID만 교체"
    except Exception as e:  # noqa: BLE001
        if err_code(e) != "NoSuchEntity":
            raise
    if doc is None:
        doc = render_policy("campus-guide-chat-bedrock.json", ACCOUNT_ID=_account_id, KB_ID=kb_id)
        how = "policies/campus-guide-chat-bedrock.json 사용"
    aws.iam.put_role_policy(RoleName=CHAT_ROLE, PolicyName=CHAT_ROLE_POLICY, PolicyDocument=doc)
    log(f"chat 역할 정책을 새 KB로 다시 등록 ({how})")
    allow("lambda_env", LAMBDA_NAME)
    state["lambda_kb_before"] = env.get("KB_ID")
    env["KB_ID"] = kb_id
    aws.lam.update_function_configuration(FunctionName=LAMBDA_NAME, Environment={"Variables": env})

    def updated():
        c = aws.lam.get_function_configuration(FunctionName=LAMBDA_NAME)
        if c.get("LastUpdateStatus") == "Failed":
            raise SafetyStop("Lambda 설정 변경 실패")
        return True if c.get("LastUpdateStatus") in ("Successful", None) and c.get("State", "Active") == "Active" else None

    wait_until("Lambda 설정 반영", updated, timeout=180, every=5)
    save_state(state)
    log("Lambda 환경 변수 KB_ID 교체 완료 (다른 환경 변수는 그대로)")
    sleep(15)  # IAM 정책 반영 대기


# ───────────────────────── 4) 모니터링 설정 ─────────────────────────
def api_dims(info: dict) -> list:
    return ["ApiId", info["api_id"]]


def setup_monitoring(aws: AWS, info: dict, state: dict) -> None:
    banner("4) 모니터링 설정 (메트릭 필터, 알람, 대시보드)")
    for name, (pattern, metric, value, unit) in METRIC_FILTERS.items():
        allow("metric_filter", name)
        aws.logs.put_metric_filter(logGroupName=LAMBDA_LOG_GROUP, filterName=name, filterPattern=pattern,
                                   metricTransformations=[{"metricName": metric, "metricNamespace": METRIC_NS,
                                                           "metricValue": value, "unit": unit}])
    log(f"메트릭 필터 {len(METRIC_FILTERS)}개 (로그의 chat_answer/chat_error → CampusGuide 지표)")

    allow("alarm", ALARM_ERRORS)
    aws.cw.put_metric_alarm(
        AlarmName=ALARM_ERRORS, AlarmDescription="campus-guide-chat Lambda 오류 1건 이상 (알림 없음, 관찰용)",
        Namespace="AWS/Lambda", MetricName="Errors", Dimensions=[{"Name": "FunctionName", "Value": LAMBDA_NAME}],
        Statistic="Sum", Period=60, EvaluationPeriods=1, Threshold=1, ComparisonOperator="GreaterThanOrEqualToThreshold",
        TreatMissingData="notBreaching", ActionsEnabled=False, Tags=[{"Key": k, "Value": v} for k, v in TAGS.items()])
    allow("alarm", ALARM_SLOW)
    aws.cw.put_metric_alarm(
        AlarmName=ALARM_SLOW, AlarmDescription="/chat 답변 시간 p90 6초 이상 (알림 없음, 관찰용)",
        Namespace=METRIC_NS, MetricName="ChatLatencyMs", ExtendedStatistic="p90", Period=60, EvaluationPeriods=1,
        Threshold=6000, ComparisonOperator="GreaterThanOrEqualToThreshold", TreatMissingData="notBreaching",
        ActionsEnabled=False, Tags=[{"Key": k, "Value": v} for k, v in TAGS.items()])
    log("알람 2개 (Lambda 오류, 답변 지연 p90≥6초). 알림 전송(SNS)은 설정하지 않음")

    allow("dashboard", DASHBOARD)
    aws.cw.put_dashboard(DashboardName=DASHBOARD, DashboardBody=json.dumps(dashboard_body(aws, info)))
    log(f"대시보드 {DASHBOARD} 생성 (콘솔: CloudWatch → 대시보드)")


def bedrock_models(aws: AWS) -> list:
    ms = aws.cw.list_metrics(Namespace="AWS/Bedrock", MetricName="Invocations").get("Metrics", [])
    ids = []
    for m in ms:
        for d in m.get("Dimensions", []):
            if d["Name"] == "ModelId" and ("claude" in d["Value"] or "titan-embed" in d["Value"]) and d["Value"] not in ids:
                ids.append(d["Value"])
    return ids[:4]


def short_model(mid: str) -> str:
    return "Titan Embed V2" if "titan" in mid else ("Claude " + ("Haiku" if "haiku" in mid else "model"))


def widget_defs(aws: AWS, info: dict) -> dict:
    """이미지/대시보드 공용 그래프 정의. 범례에 ID가 나오지 않게 label을 모두 직접 지정."""
    api = api_dims(info)
    fn = ["FunctionName", LAMBDA_NAME]
    w = {
        "c01_api_requests": {"title": "API Gateway /chat - Requests & Errors (per minute)", "metrics": [
            ["AWS/ApiGateway", "Count", *api, {"label": "Requests", "stat": "Sum"}],
            ["AWS/ApiGateway", "4xx", *api, {"label": "4xx (client error / throttled)", "stat": "Sum"}],
            ["AWS/ApiGateway", "5xx", *api, {"label": "5xx (server error)", "stat": "Sum"}]]},
        "c02_api_latency": {"title": "API Gateway - Latency (ms)", "metrics": [
            ["AWS/ApiGateway", "Latency", *api, {"label": "Latency avg", "stat": "Average"}],
            ["AWS/ApiGateway", "Latency", *api, {"label": "Latency p90", "stat": "p90"}],
            ["AWS/ApiGateway", "IntegrationLatency", *api, {"label": "Integration (Lambda) avg", "stat": "Average"}]]},
        "c03_lambda_invocations": {"title": "Lambda campus-guide-chat - Invocations / Errors / Throttles", "metrics": [
            ["AWS/Lambda", "Invocations", *fn, {"label": "Invocations", "stat": "Sum"}],
            ["AWS/Lambda", "Errors", *fn, {"label": "Errors", "stat": "Sum"}],
            ["AWS/Lambda", "Throttles", *fn, {"label": "Throttles", "stat": "Sum"}],
            ["AWS/Lambda", "ConcurrentExecutions", *fn, {"label": "Concurrent (max)", "stat": "Maximum"}]]},
        "c04_lambda_duration": {"title": "Lambda campus-guide-chat - Duration (ms)", "metrics": [
            ["AWS/Lambda", "Duration", *fn, {"label": "Duration avg", "stat": "Average"}],
            ["AWS/Lambda", "Duration", *fn, {"label": "Duration p90", "stat": "p90"}],
            ["AWS/Lambda", "Duration", *fn, {"label": "Duration max", "stat": "Maximum"}]]},
        "c05_chat_custom": {"title": "Chat answers (from logs, metric filters)", "metrics": [
            [METRIC_NS, "ChatAnswers", {"label": "Answers", "stat": "Sum"}],
            [METRIC_NS, "NoSourceAnswers", {"label": "Answers with no source", "stat": "Sum"}],
            [METRIC_NS, "ChatErrors", {"label": "chat_error logs", "stat": "Sum"}],
            [METRIC_NS, "ChatLatencyMs", {"label": "RAG latency avg (ms, right)", "stat": "Average", "yAxis": "right"}]]},
    }
    models = bedrock_models(aws)
    if models:
        w["c06_bedrock"] = {"title": "Bedrock models - Invocations / Latency (ms, right)", "metrics": (
            [["AWS/Bedrock", "Invocations", "ModelId", m, {"label": f"{short_model(m)} calls", "stat": "Sum"}] for m in models]
            + [["AWS/Bedrock", "InvocationLatency", "ModelId", m,
                {"label": f"{short_model(m)} latency avg", "stat": "Average", "yAxis": "right"}] for m in models]
            + [["AWS/Bedrock", "InvocationThrottles", "ModelId", m,
                {"label": f"{short_model(m)} throttles", "stat": "Sum"}] for m in models])}
        w["c07_bedrock_tokens"] = {"title": "Bedrock Claude - Tokens per minute", "metrics": (
            [["AWS/Bedrock", "InputTokenCount", "ModelId", m, {"label": f"{short_model(m)} input", "stat": "Sum"}]
             for m in models if "claude" in m]
            + [["AWS/Bedrock", "OutputTokenCount", "ModelId", m, {"label": f"{short_model(m)} output", "stat": "Sum"}]
               for m in models if "claude" in m])}
    w["c08_alarm_slow"] = {"title": "Alarm: chat latency p90 >= 6000 ms", "metrics": [
        [METRIC_NS, "ChatLatencyMs", {"label": "RAG latency p90 (ms)", "stat": "p90"}]],
        "annotations": {"horizontal": [{"label": "alarm threshold 6000 ms", "value": 6000, "color": "#d62728"}]}}
    w["c09_alarm_errors"] = {"title": "Alarm: Lambda errors >= 1", "metrics": [
        ["AWS/Lambda", "Errors", *fn, {"label": "Lambda Errors", "stat": "Sum"}]],
        "annotations": {"horizontal": [{"label": "alarm threshold 1", "value": 1, "color": "#d62728"}]}}
    return w


def dashboard_body(aws: AWS, info: dict) -> dict:
    widgets, x, y = [], 0, 0
    for key, d in widget_defs(aws, info).items():
        props = {"title": d["title"], "metrics": d["metrics"], "view": "timeSeries", "region": REGION,
                 "period": 60, "stacked": False}
        if "annotations" in d:
            props["annotations"] = d["annotations"]
        widgets.append({"type": "metric", "x": x, "y": y, "width": 12, "height": 6, "properties": props})
        x, y = (12, y) if x == 0 else (0, y + 6)
    y += 6
    widgets.append({"type": "alarm", "x": 0, "y": y, "width": 24, "height": 3, "properties": {
        "title": "Alarms", "alarms": [f"arn:aws:cloudwatch:{REGION}:{_account_id}:alarm:{a}"
                                      for a in (ALARM_ERRORS, ALARM_SLOW)]}})
    widgets.append({"type": "log", "x": 0, "y": y + 3, "width": 24, "height": 8, "properties": {
        "title": "최근 답변 (Logs Insights)", "region": REGION, "view": "table",
        "query": f"SOURCE '{LAMBDA_LOG_GROUP}' | filter event = \"chat_answer\" or event = \"chat_error\""
                 " | fields @timestamp, event, question, source_count, latency_ms, error_code"
                 " | sort @timestamp desc | limit 50"}})
    return {"widgets": widgets}


# ───────────────────────── 5) 테스트 트래픽 ─────────────────────────
ERROR_TESTS = [
    # (id, 설명, method, body, 기대 상태)
    ("E01", "빈 질문", "POST", json.dumps({"question": ""}), 400),
    ("E02", "500자 초과 질문", "POST", json.dumps({"question": "졸업 " * 260}, ensure_ascii=False), 400),
    ("E03", "JSON 형식 오류", "POST", "{question: 졸업", 400),
    ("E04", "question 필드 없음", "POST", json.dumps({"q": "졸업 학점"}, ensure_ascii=False), 400),
    ("E05", "GET 메서드 (라우트 없음)", "GET", None, 404),
]

_http_lock = threading.Lock()
_http_count = 0


def ssl_context():
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def raw_http(url: str, method: str, data: bytes | None, headers: dict, timeout: int = HTTP_TIMEOUT_SEC):
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ssl_context()) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")
    except Exception as e:  # noqa: BLE001  타임아웃·연결 오류
        return 0, f"{type(e).__name__}: {e}"


def call_chat(url: str, method: str, body: str | None):
    global _http_count
    with _http_lock:
        if _http_count >= MAX_HTTP_REQUESTS:
            raise SafetyStop(f"/chat 호출 상한 {MAX_HTTP_REQUESTS}회 도달")
        _http_count += 1
    t0 = time.monotonic()
    status, text = raw_http(url, method, body.encode("utf-8") if body is not None else None,
                            {"Content-Type": "application/json"})
    ms = int((time.monotonic() - t0) * 1000)
    try:
        data = json.loads(text)
    except ValueError:
        data = {"raw": text[:300]}
    return status, (data if isinstance(data, dict) else {"raw": str(data)[:300]}), ms


def load_questions() -> list:
    with QUESTIONS_CSV.open(encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    qs = []
    for r in rows:
        q = (r.get("question") or "").strip()
        if not q:
            continue
        qs.append({"id": r["id"].strip(), "category": r["category"].strip(), "type": r["type"].strip(),
                   "question": q, "expected": (r.get("expected") or "").strip(),
                   "keywords": (r.get("keywords") or "").strip(), "must_not": (r.get("must_not") or "").strip(),
                   "repeat": (r.get("repeat") or "").strip().lower() in ("y", "yes", "1", "true")})
    if len(qs) > MAX_QUESTIONS:
        raise SafetyStop(f"질문이 {len(qs)}개로 상한 {MAX_QUESTIONS}개 초과")
    if len({q["id"] for q in qs}) != len(qs):
        raise SafetyStop("질문 id가 중복됩니다.")
    return qs


def norm(s: str) -> str:
    return re.sub(r"\s+", "", s or "").lower()


def auto_check(q: dict, status: int, data: dict) -> str:
    """자동 1차 판정 (최종 판정은 사람이 원문과 비교해서)."""
    if status != 200:
        return f"오류 HTTP {status}"
    ans = data.get("answer", "")
    n = len(data.get("sources", []))
    bad = [m for m in q.get("must_not", "").split("|") if m.strip() and norm(m) in norm(ans)]
    if bad:
        return f"확인 필요: 금지 문구 포함({', '.join(bad)})"
    refused = "찾지 못했" in ans
    if q["type"] == "out_of_scope":
        if refused and n == 0:
            return "정상 거절"
        return "확인 필요: 거절했지만 출처 있음" if refused else "확인 필요: 범위 밖인데 답함"
    groups = [g for g in q.get("keywords", "").split("|") if g.strip()]
    if not groups:
        return "직접 확인"
    missing = [g for g in groups if not any(norm(alt) in norm(ans) for alt in g.split(";") if alt.strip())]
    if missing:
        return f"확인 필요: 키워드 없음({', '.join(missing)})"
    if n == 0:
        return "확인 필요: 출처 없음"
    return "키워드 일치"


def fmt_sources(data: dict) -> str:
    out = []
    for s in data.get("sources", []) or []:
        title = re.sub(r"\.pdf$", "", str(s.get("title", "")))
        out.append(f"{title} p.{s['page']}" if s.get("page") not in (None, "") else title)
    return "; ".join(out)


def record(rows: list, phase: str, q: dict, status: int, data: dict, ms: int, check: str) -> None:
    rows.append({
        "phase": phase, "time_kst": kst(now_utc()), "id": q["id"], "category": q.get("category", ""),
        "type": q.get("type", ""), "question": q["question"][:120], "http_status": status, "client_ms": ms,
        "server_latency_ms": data.get("latency_ms", ""), "source_count": len(data.get("sources", []) or []),
        "sources": fmt_sources(data), "error_code": data.get("code", ""),
        "answer": (data.get("answer") or data.get("error") or data.get("message") or data.get("raw") or "")[:1500],
        "expected": q.get("expected", ""), "auto_check": check,
    })


def send_traffic(info: dict, state: dict) -> list:
    banner("5) 테스트 트래픽")
    url = info["chat_url"]
    qs = load_questions()
    rows: list = []
    phases = state.setdefault("phases", {})

    phases["main_start"] = now_utc().isoformat()
    for i, q in enumerate(qs, 1):
        status, data, ms = call_chat(url, "POST", json.dumps({"question": q["question"]}, ensure_ascii=False))
        check = auto_check(q, status, data)
        record(rows, "main", q, status, data, ms, check)
        log(f"[{i}/{len(qs)}] {q['id']} HTTP {status} {ms}ms 출처 {len(data.get('sources', []) or [])}개 → {check}")
        sleep(QUESTION_INTERVAL_SEC)
    phases["main_end"] = now_utc().isoformat()
    save_state(state)

    log("오류 처리 테스트 (Bedrock 호출 없음)")
    phases["errors_start"] = now_utc().isoformat()
    for eid, desc, method, body, expect in ERROR_TESTS:
        status, data, ms = call_chat(url, method, body)
        check = "정상 (기대한 오류 응답)" if status == expect else f"확인 필요: 기대 {expect}"
        record(rows, "error_test", {"id": eid, "category": "오류 테스트", "type": "error", "question": desc,
                                    "expected": f"HTTP {expect}"}, status, data, ms, check)
        log(f"{eid} {desc}: HTTP {status} → {check}")
        sleep(2)
    save_state(state)

    sleep(20)
    log(f"버스트 테스트: 같은 질문 {BURST_SIZE}개 동시 요청 (API 호출 제한 관찰)")
    phases["burst_start"] = now_utc().isoformat()
    bq = {"id": "B", "category": "버스트", "type": "burst", "question": "졸업하려면 몇 학점이 필요한가요?",
          "expected": "일부는 200, 제한을 넘으면 429", "keywords": "130", "must_not": ""}
    barrier = threading.Barrier(BURST_SIZE)

    def one(_):
        barrier.wait(timeout=30)
        return call_chat(url, "POST", json.dumps({"question": bq["question"]}, ensure_ascii=False))

    with ThreadPoolExecutor(max_workers=BURST_SIZE) as ex:
        results = list(ex.map(one, range(BURST_SIZE)))
    for j, (status, data, ms) in enumerate(results, 1):
        check = "제한됨(429)" if status == 429 else auto_check(bq, status, data)
        record(rows, "burst", dict(bq, id=f"B{j:02d}"), status, data, ms, check)
    codes = {}
    for s, _, _ in results:
        codes[s] = codes.get(s, 0) + 1
    log(f"버스트 결과 상태 코드: {codes}")
    save_state(state)

    reps = [q for q in qs if q["repeat"]]
    if reps:
        log(f"{IDLE_BEFORE_REPEAT_SEC}초 쉰 뒤 반복 질문 {len(reps)}개 (응답 시간 비교)")
        sleep(IDLE_BEFORE_REPEAT_SEC)
        phases["repeat_start"] = now_utc().isoformat()
        for q in reps:
            status, data, ms = call_chat(url, "POST", json.dumps({"question": q["question"]}, ensure_ascii=False))
            check = auto_check(q, status, data)
            record(rows, "repeat", q, status, data, ms, check)
            log(f"반복 {q['id']} HTTP {status} {ms}ms → {check}")
            sleep(QUESTION_INTERVAL_SEC)
    phases["traffic_end"] = now_utc().isoformat()
    save_state(state)
    log(f"트래픽 끝: /chat 호출 총 {_http_count}회")
    return rows


# ───────────────────────── 6) 캡처·Logs Insights ─────────────────────────
def capture_metric_images(aws: AWS, info: dict, state: dict) -> list:
    banner("6) 지표 그래프 PNG 만들기 (GetMetricWidgetImage, 콘솔 로그인 없음, 계정 ID 안 나옴)")
    CAPTURES.mkdir(parents=True, exist_ok=True)
    start = dt.datetime.fromisoformat(state["phases"]["main_start"]) - dt.timedelta(minutes=5)
    end = now_utc() + dt.timedelta(minutes=1)
    ph = state["phases"]
    z = lambda iso: dt.datetime.fromisoformat(iso).astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
    vertical = [{"label": lbl, "value": z(ph[k])} for k, lbl in
                (("main_start", "questions"), ("errors_start", "error tests"), ("burst_start", "burst"),
                 ("repeat_start", "repeat")) if ph.get(k)]
    made = []
    for key, d in widget_defs(aws, info).items():
        widget = {"title": d["title"], "metrics": d["metrics"], "view": "timeSeries", "period": 60,
                  "start": start.strftime("%Y-%m-%dT%H:%M:%SZ"), "end": end.strftime("%Y-%m-%dT%H:%M:%SZ"),
                  "width": 1000, "height": 420, "timezone": "+0900", "legend": {"position": "bottom"},
                  "annotations": {"vertical": vertical, **d.get("annotations", {})}}
        try:
            img = aws.cw.get_metric_widget_image(MetricWidget=json.dumps(widget), OutputFormat="png")
            p = CAPTURES / f"{key}.png"
            p.write_bytes(img["MetricWidgetImage"])
            made.append(p.name)
            log(f"캡처 저장: docs/week4/results/captures/{p.name}")
        except Exception as e:  # noqa: BLE001
            log(f"캡처 실패 {key}: {err_code(e)} (건너뜀)", "WARN")
    return made


INSIGHTS = {
    "q1_events": (LAMBDA_LOG_GROUP, "요청 결과 종류별 건수",
                  'filter ispresent(event) | stats count(*) as count by event'),
    "q2_latency": (LAMBDA_LOG_GROUP, "답변 시간 통계 (Lambda 안에서 잰 RAG 시간, ms)",
                   'filter event = "chat_answer" | stats count(*) as answers, avg(latency_ms) as avg_ms, '
                   'pct(latency_ms, 50) as p50_ms, pct(latency_ms, 90) as p90_ms, min(latency_ms) as min_ms, '
                   'max(latency_ms) as max_ms'),
    "q3_timeline": (LAMBDA_LOG_GROUP, "분 단위 답변 수·평균 시간",
                    'filter event = "chat_answer" | stats count(*) as answers, avg(latency_ms) as avg_ms by bin(1m) '
                    '| sort @timestamp asc'),
    "q4_errors": (LAMBDA_LOG_GROUP, "오류 코드별 건수",
                  'filter event = "chat_error" | stats count(*) as errors by error_code'),
    "q5_nosource": (LAMBDA_LOG_GROUP, "출처 없이 답한 질문",
                    'filter event = "chat_answer" and source_count = 0 | fields @timestamp, question, latency_ms '
                    '| sort @timestamp asc | limit 30'),
    "q6_slowest": (LAMBDA_LOG_GROUP, "가장 느린 질문 10개",
                   'filter event = "chat_answer" | sort latency_ms desc | fields question, source_count, latency_ms '
                   '| limit 10'),
    "q7_lambda_report": (LAMBDA_LOG_GROUP, "Lambda 실행 통계 (콜드 스타트 포함)",
                         'filter @type = "REPORT" | stats count(*) as invocations, avg(@duration) as avg_ms, '
                         'max(@duration) as max_ms, max(@maxMemoryUsed / 1000 / 1000) as max_mem_mb, '
                         'count(@initDuration) as cold_starts, avg(@initDuration) as avg_init_ms'),
    "q8_kb_status": (KB_LOG_GROUP, "KB 수집 로그: 상태별 건수",
                     'parse @message /"status":\\s*"(?<st>[A-Z_]+)"/ | filter ispresent(st) '
                     '| stats count(*) as events by st'),
    "q9_kb_chunks": (KB_LOG_GROUP, "KB 수집 로그: 조각 생성·실패 수",
                     'parse @message /"created":\\s*(?<created>\\d+)/ '
                     '| parse @message /"failed_to_create":\\s*(?<failed>\\d+)/ | filter ispresent(created) '
                     '| stats sum(created) as chunks_created, sum(failed) as chunks_failed, count(*) as documents'),
}


def run_insights(aws: AWS, state: dict) -> dict:
    banner("Logs Insights 쿼리")
    start = dt.datetime.fromisoformat(state.get("phases", {}).get("main_start") or state["started_at"])
    start = start - dt.timedelta(minutes=90)  # KB 수집 로그까지 포함
    end = now_utc()
    out = {}
    for key, (group, title, query) in INSIGHTS.items():
        try:
            qid = aws.logs.start_query(logGroupNames=[group], startTime=int(start.timestamp()),
                                       endTime=int(end.timestamp()), queryString=query, limit=200)["queryId"]

            def done():
                r = aws.logs.get_query_results(queryId=qid)
                if r["status"] in ("Failed", "Cancelled", "Timeout"):
                    raise RuntimeError(r["status"])
                return r if r["status"] == "Complete" else None

            r = wait_until(f"쿼리 {key}", done, timeout=120, every=3)
            rows = [{f["field"]: f["value"] for f in row if not f["field"].startswith("@ptr")} for row in r["results"]]
            out[key] = {"title": title, "query": query, "log_group": group, "rows": rows}
            log(f"{key} {title}: {len(rows)}행")
        except SafetyStop:
            raise
        except Exception as e:  # noqa: BLE001
            out[key] = {"title": title, "query": query, "log_group": group, "rows": [], "error": err_code(e)}
            log(f"{key} 실패: {err_code(e)} (건너뜀)", "WARN")
    return out


def korean_font():
    try:
        from matplotlib import font_manager
        names = {f.name for f in font_manager.fontManager.ttflist}
        for n in ("AppleGothic", "Apple SD Gothic Neo", "Malgun Gothic", "NanumGothic", "Noto Sans CJK KR",
                  "Noto Sans KR", "WenQuanYi Zen Hei"):
            if n in names:
                return n
    except Exception:  # noqa: BLE001
        pass
    return None


def render_images(rows: list, insights: dict, ingest: list) -> list:
    """matplotlib가 있으면 표·차트 PNG를 만듦 (없으면 건너뜀)."""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        log("matplotlib가 없어 표·차트 PNG는 건너뜀 (CSV·MD는 저장됨)", "WARN")
        return []
    CAPTURES.mkdir(parents=True, exist_ok=True)
    font = korean_font()
    if font:
        plt.rcParams["font.family"] = font
    plt.rcParams["axes.unicode_minus"] = False
    made = []

    def table_png(name, title, cols, data):
        if not data:
            return
        data = [[mask(str(v))[:60] for v in r] for r in data[:25]]
        fig_h = 1.0 + 0.38 * (len(data) + 1)
        fig, ax = plt.subplots(figsize=(min(16, 2.2 + 2.4 * len(cols)), fig_h), dpi=150)
        ax.axis("off")
        ax.set_title(title, loc="left", fontsize=12, fontweight="bold")
        t = ax.table(cellText=data, colLabels=cols, loc="upper left", cellLoc="left")
        t.auto_set_font_size(False)
        t.set_fontsize(9)
        t.auto_set_column_width(list(range(len(cols))))
        for (r, _), cell in t.get_celld().items():
            cell.set_edgecolor("#cccccc")
            if r == 0:
                cell.set_facecolor("#eef2f7")
        fig.savefig(CAPTURES / name, bbox_inches="tight")
        plt.close(fig)
        made.append(name)

    for key, res in insights.items():
        if res.get("rows"):
            cols = list(res["rows"][0].keys())
            table_png(f"c1x_{key}.png", f"Logs Insights - {res['title']}", cols,
                      [[r.get(c, "") for c in cols] for r in res["rows"]])
    if ingest:
        table_png("c20_kb_ingestion.png", "문서 수집 결과", ["문서", "크기(KB)", "상태", "걸린 시간(초)"],
                  [[d["document"], d["size_kb"], d["status"], d["seconds"]] for d in ingest])

    q_rows = [r for r in rows if r["phase"] in ("main", "repeat") and r["http_status"] == 200]
    if q_rows:
        colors = {"학사": "#4C72B0", "졸업": "#55A868", "장학": "#C44E52", "범위 밖": "#8172B2", "엣지": "#CCB974"}
        fig, ax = plt.subplots(figsize=(14, 5), dpi=150)
        labels = [f"{r['id']}{'(반복)' if r['phase'] == 'repeat' else ''}" for r in q_rows]
        ax.bar(range(len(q_rows)), [r["client_ms"] / 1000 for r in q_rows],
               color=[colors.get(r["category"], "#999999") for r in q_rows])
        ax.set_xticks(range(len(q_rows)))
        ax.set_xticklabels(labels, rotation=90, fontsize=7)
        ax.set_ylabel("응답 시간 (초, 클라이언트 측정)")
        ax.set_title("질문별 응답 시간 (색: 분야)", loc="left", fontweight="bold")
        from matplotlib.patches import Patch
        ax.legend(handles=[Patch(color=c, label=k) for k, c in colors.items()], fontsize=8, loc="upper right")
        fig.savefig(CAPTURES / "c21_latency_per_question.png", bbox_inches="tight")
        plt.close(fig)
        made.append("c21_latency_per_question.png")

    codes = {}
    for r in rows:
        k = f"{r['phase']}:{r['http_status']}"
        codes[k] = codes.get(k, 0) + 1
    if codes:
        fig, ax = plt.subplots(figsize=(9, 4), dpi=150)
        ks = sorted(codes)
        ax.barh(ks, [codes[k] for k in ks], color="#4C72B0")
        for i, k in enumerate(ks):
            ax.text(codes[k], i, f" {codes[k]}", va="center", fontsize=9)
        ax.set_xlabel("요청 수")
        ax.set_title("단계별 HTTP 상태 코드", loc="left", fontweight="bold")
        fig.savefig(CAPTURES / "c22_status_codes.png", bbox_inches="tight")
        plt.close(fig)
        made.append("c22_status_codes.png")
    for m in made:
        log(f"캡처 저장: docs/week4/results/captures/{m}")
    return made


# ───────────────────────── 7) 결과 저장·요약 ─────────────────────────
def pct(values: list, p: float):
    if not values:
        return ""
    v = sorted(values)
    k = (len(v) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(v) - 1)
    return int(v[lo] + (v[hi] - v[lo]) * (k - lo))


def md_table(cols: list, rows: list) -> str:
    esc = lambda s: mask(str(s)).replace("|", "\\|").replace("\n", " ")  # noqa: E731
    out = ["| " + " | ".join(cols) + " |", "| " + " | ".join("---" for _ in cols) + " |"]
    out += ["| " + " | ".join(esc(c) for c in r) + " |" for r in rows]
    return "\n".join(out)


def write_results(info: dict, state: dict, rows: list, ingest: list, retrieval: list, insights: dict,
                  images: list) -> None:
    banner("7) 결과 저장")
    OUT.mkdir(parents=True, exist_ok=True)
    if rows:
        with (OUT / "traffic_results.csv").open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader()
            for r in rows:
                w.writerow({k: mask(v) for k, v in r.items()})
    (OUT / "logs_insights.json").write_text(mask(json.dumps(insights, ensure_ascii=False, indent=2)), encoding="utf-8")

    ok = [r for r in rows if r["phase"] in ("main", "repeat") and r["http_status"] == 200]
    lat = [r["client_ms"] for r in ok]
    srv = [int(r["server_latency_ms"]) for r in ok if str(r["server_latency_ms"]).isdigit()]
    codes = {}
    for r in rows:
        codes[r["http_status"]] = codes.get(r["http_status"], 0) + 1
    checks = {}
    for r in rows:
        if r["phase"] in ("main",):
            k = r["auto_check"].split(":")[0].split("(")[0].strip()
            checks[k] = checks.get(k, 0) + 1
    ph = state.get("phases", {})
    c_start, c_end = state.get("collection_created_at"), state.get("collection_deleted_at")
    hours = ""
    if c_start and c_end:
        hours = round((dt.datetime.fromisoformat(c_end) - dt.datetime.fromisoformat(c_start)).total_seconds() / 3600, 2)

    s = [f"# 4주차 모니터링 실행 결과 요약", "",
         f"- 실행: {kst(dt.datetime.fromisoformat(state['started_at']))} ~ {kst(now_utc())}",
         f"- 답변 모델: `{info.get('model_id', '')}`, 임베딩: Titan Text Embeddings V2 (3000토큰 청킹)",
         f"- API 호출 제한: 초당 {info.get('throttle', {}).get('rate')}회, 버스트 {info.get('throttle', {}).get('burst')}회",
         f"- /chat 호출 총 {_http_count}회 (상한 {MAX_HTTP_REQUESTS})",
         (f"- 컬렉션(시간당 과금) 사용 시간: 약 {hours}시간" if hours != "" else "- 컬렉션 사용 시간: 확인 못 함 (STATUS.txt의 정리 결과 확인)"), ""]
    s += ["## 트래픽 단계", "", md_table(["단계", "시작 (KST)"], [[k, kst(dt.datetime.fromisoformat(v))] for k, v in ph.items()]), ""]
    s += ["## 상태 코드", "", md_table(["HTTP 상태", "건수"], sorted(codes.items(), key=lambda x: str(x[0]))), ""]
    s += ["## 응답 시간 (정상 답변, ms)", "",
          md_table(["측정 위치", "건수", "평균", "p50", "p90", "최소", "최대"], [
              ["클라이언트 (API 왕복)", len(lat), int(sum(lat) / len(lat)) if lat else "", pct(lat, .5), pct(lat, .9),
               min(lat) if lat else "", max(lat) if lat else ""],
              ["Lambda 내부 (RAG)", len(srv), int(sum(srv) / len(srv)) if srv else "", pct(srv, .5), pct(srv, .9),
               min(srv) if srv else "", max(srv) if srv else ""]]), ""]
    s += ["## 자동 1차 판정 (본 질문)", "", md_table(["판정", "건수"], sorted(checks.items())), "",
          "> 자동 판정은 키워드·거절 문구만 본 것이에요. 보고서의 최종 판정은 `traffic_results.csv`의 답변을 원문과 비교해서 정하세요.", ""]
    s += ["## 확인이 필요한 응답", "", md_table(["id", "질문", "HTTP", "판정"], [
        [r["id"], r["question"][:50], r["http_status"], r["auto_check"]] for r in rows
        if r["phase"] == "main" and not r["auto_check"].startswith(("키워드 일치", "정상"))]), ""]
    if ingest:
        s += ["## 문서 수집", "", md_table(["문서", "크기(KB)", "상태", "초", "사유"],
                                         [[d["document"], d["size_kb"], d["status"], d["seconds"], d["reason"]] for d in ingest]), ""]
    if retrieval:
        s += ["## 검색 확인", "", md_table(["질의", "기대 폴더", "결과", "상위 문서"],
                                         [[c["query"], c["expected_folder"], "OK" if c["ok"] else "확인 필요",
                                           ", ".join(c["top"])] for c in retrieval]), ""]
    s += ["## Logs Insights", ""]
    for key, res in insights.items():
        s += [f"### {key} {res['title']}", "", f"로그 그룹 `{res['log_group']}`", "", "```", res["query"], "```", ""]
        if res.get("rows"):
            cols = list(res["rows"][0].keys())
            s += [md_table(cols, [[r.get(c, "") for c in cols] for r in res["rows"][:30]]), ""]
        else:
            s += [f"결과 없음{' (' + res['error'] + ')' if res.get('error') else ''}", ""]
    s += ["## 캡처 파일", ""] + [f"- `captures/{m}`" for m in images] + [""]
    (OUT / "summary.md").write_text(mask("\n".join(s)), encoding="utf-8")
    log("저장: docs/week4/results/summary.md, traffic_results.csv, logs_insights.json")


def scan_outputs() -> list:
    """결과 폴더에 계정 ID·액세스 키가 남았는지 검사하고, 있으면 가림."""
    found = []
    if not OUT.exists():
        return found
    for p in OUT.rglob("*"):
        if p.is_file() and p.suffix.lower() in (".csv", ".md", ".json", ".txt"):
            t = p.read_text(encoding="utf-8-sig", errors="replace")
            hit = bool(ACCOUNT_RE.search(t)) or (_account_id and _account_id in t) or any(r.search(t) for r in SECRET_RES)
            if hit:
                found.append(str(p.relative_to(REPO)))
                t2 = mask(t)
                for r in SECRET_RES:
                    t2 = r.sub("<가림>", t2)
                p.write_text(t2, encoding="utf-8")
    return found


# ───────────────────────── 8) 정리 ─────────────────────────
def gone(fn) -> bool:
    try:
        fn()
        return False
    except Exception as e:  # noqa: BLE001
        if err_code(e) in ("ResourceNotFoundException", "NoSuchEntity", "NotFoundException"):
            return True
        raise


def cleanup(aws: AWS, state: dict, monitoring_too: bool = False) -> bool:
    """KB 관련 과금 리소스를 이름 + 태그 확인 후 삭제. 다 지워졌는지 확인해서 True/False."""
    banner("8) 정리: KB·컬렉션·KB 역할 삭제")
    global _account_id
    if not _account_id:
        _account_id = aws.sts.get_caller_identity()["Account"]
    problems = []
    foreign = False   # 태그 없는 같은 이름 리소스가 있으면 이름만으로 지우는 정책류도 건드리지 않음

    def step(desc, fn):
        try:
            fn()
            log(f"삭제: {desc}")
        except Exception as e:  # noqa: BLE001
            if err_code(e) in ("ResourceNotFoundException", "NoSuchEntity", "NotFoundException"):
                log(f"이미 없음: {desc}")
            else:
                problems.append(f"{desc}: {err_code(e)}")
                log(f"삭제 실패: {desc}: {err_code(e)} {str(e)[:150]}", "ERROR")

    # 0) KB 로그 전달
    for d in aws.logs.describe_deliveries().get("deliveries", []):
        if d.get("deliverySourceName") == KB_LOG_SOURCE:
            step(f"로그 전달 {d['id']}", lambda d=d: aws.logs.delete_delivery(id=d["id"]))
    step(f"로그 전달 소스 {KB_LOG_SOURCE}", lambda: aws.logs.delete_delivery_source(name=KB_LOG_SOURCE))
    step(f"로그 전달 대상 {KB_LOG_DEST}", lambda: aws.logs.delete_delivery_destination(name=KB_LOG_DEST))
    # KB 로그 그룹은 보고서용으로 남김 (거의 0원, 30일 보관). --all이면 삭제
    if monitoring_too:
        step(f"로그 그룹 {KB_LOG_GROUP}", lambda: aws.logs.delete_log_group(logGroupName=KB_LOG_GROUP))

    # 1) 데이터 소스 → KB (우리 태그가 있는 것만)
    for kb in find_kb(aws):
        kid = kb["knowledgeBaseId"]
        tags = aws.agent.list_tags_for_resource(resourceArn=kb_arn(kid)).get("tags", {})
        if not has_our_tag(tags):
            foreign = True
            problems.append(f"KB {kid}: 이 스크립트 태그가 없어 지우지 않음 (사람 확인 필요)")
            log(problems[-1], "ERROR")
            continue
        for ds in aws.agent.list_data_sources(knowledgeBaseId=kid).get("dataSourceSummaries", []):
            if ds.get("name") != DS_NAME:
                problems.append(f"데이터 소스 {ds.get('name')}: 허용 목록에 없어 지우지 않음")
                continue
            step(f"데이터 소스 {DS_NAME}", lambda ds=ds: aws.agent.delete_data_source(
                knowledgeBaseId=kid, dataSourceId=ds["dataSourceId"]))
            try:
                wait_until("데이터 소스 삭제", lambda ds=ds: True if gone(lambda: aws.agent.get_data_source(
                    knowledgeBaseId=kid, dataSourceId=ds["dataSourceId"])) else None, timeout=300, every=10)
            except SafetyStop as e:
                log(f"{e} (KB 삭제 계속)", "WARN")
        step(f"Knowledge Base {kid}", lambda: aws.agent.delete_knowledge_base(knowledgeBaseId=kid))
        try:
            wait_until("KB 삭제", lambda: True if gone(lambda: aws.agent.get_knowledge_base(knowledgeBaseId=kid)) else None,
                       timeout=300, every=10)
        except SafetyStop as e:
            problems.append(str(e))

    # 2) 컬렉션 ⚠️ 과금 중지
    for c in find_collection(aws):
        tags = aws.aoss.list_tags_for_resource(resourceArn=c["arn"]).get("tags", [])
        if not has_our_tag(tags):
            foreign = True
            problems.append(f"컬렉션 {c['id']}: 이 스크립트 태그가 없어 지우지 않음 (사람 확인 필요)")
            log(problems[-1], "ERROR")
            continue
        if c.get("status") != "DELETING":
            step(f"컬렉션 {COLLECTION} ({c['id']})", lambda c=c: aws.aoss.delete_collection(id=c["id"]))
        try:
            wait_until("컬렉션 삭제", lambda: True if not find_collection(aws) else None, timeout=15 * 60, every=20)
            state["collection_deleted_at"] = now_utc().isoformat()
        except SafetyStop as e:
            problems.append(str(e))

    # 3) 컬렉션 정책 (컬렉션이 없을 때만)
    if not find_collection(aws) and not foreign:
        step(f"데이터 접근 정책 {AOSS_ACCESS}", lambda: aws.aoss.delete_access_policy(type="data", name=AOSS_ACCESS))
        step(f"네트워크 정책 {AOSS_NET}", lambda: aws.aoss.delete_security_policy(type="network", name=AOSS_NET))
        step(f"암호화 정책 {AOSS_ENC}", lambda: aws.aoss.delete_security_policy(type="encryption", name=AOSS_ENC))

    # 4) KB 역할 (우리 태그가 있을 때만)
    try:
        tags = aws.iam.list_role_tags(RoleName=KB_ROLE).get("Tags", [])
        if has_our_tag(tags):
            step(f"역할 정책 {KB_ROLE_POLICY}", lambda: aws.iam.delete_role_policy(RoleName=KB_ROLE, PolicyName=KB_ROLE_POLICY))
            step(f"IAM 역할 {KB_ROLE}", lambda: aws.iam.delete_role(RoleName=KB_ROLE))
        else:
            problems.append(f"역할 {KB_ROLE}: 이 스크립트 태그가 없어 지우지 않음 (사람 확인 필요)")
    except Exception as e:  # noqa: BLE001
        if err_code(e) != "NoSuchEntity":
            problems.append(f"역할 확인 실패: {err_code(e)}")

    if monitoring_too:
        banner("모니터링 리소스 정리 (--all)")
        step(f"대시보드 {DASHBOARD}", lambda: aws.cw.delete_dashboards(DashboardNames=[DASHBOARD]))
        step("알람 2개", lambda: aws.cw.delete_alarms(AlarmNames=[ALARM_ERRORS, ALARM_SLOW]))
        for name in METRIC_FILTERS:
            step(f"메트릭 필터 {name}", lambda name=name: aws.logs.delete_metric_filter(
                logGroupName=LAMBDA_LOG_GROUP, filterName=name))

    # 확인
    kbs, colls = find_kb(aws), find_collection(aws)
    role_gone = gone(lambda: aws.iam.get_role(RoleName=KB_ROLE))
    ok = not kbs and not colls and role_gone and not problems
    state["cleanup"] = {"time": now_utc().isoformat(), "kb_left": len(kbs), "collections_left": len(colls),
                        "kb_role_gone": role_gone, "problems": problems, "verified": ok}
    save_state(state)
    if ok:
        banner("✅ 정리 확인: KB 0개, 컬렉션 0개, KB 역할 없음 → 시간당 과금 리소스 없음")
    else:
        banner("🚨 정리가 끝나지 않았습니다! 아래 문제를 확인하고 `cleanup`을 다시 실행하세요")
        for p in problems:
            log(p, "ERROR")
        log(f"남은 KB {len(kbs)}개, 컬렉션 {len(colls)}개, KB 역할 남음={not role_gone}", "ERROR")
    return ok


# ───────────────────────── 실행 ─────────────────────────
def write_status(text: str) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "STATUS.txt").write_text(mask(text) + "\n", encoding="utf-8")


def plan_text(info: dict) -> str:
    docs = info["docs"]
    ingest_min = len(docs) * (INGEST_PAUSE_SEC + 90) / 60
    qn = len(load_questions())
    traffic_min = (qn * (QUESTION_INTERVAL_SEC + 3) + IDLE_BEFORE_REPEAT_SEC + 120) / 60
    total = 15 + ingest_min + traffic_min + METRICS_WAIT_SEC / 60 + 5 + 10
    return "\n".join([
        "실행 계획 (AWS 변경 없음, --dry-run)",
        f"  만들기: IAM 역할 {KB_ROLE}, AOSS 정책 {AOSS_ENC}/{AOSS_NET}/{AOSS_ACCESS}, 컬렉션 {COLLECTION},",
        f"          인덱스 {INDEX}, KB {KB_NAME}, 데이터 소스 {DS_NAME}, KB 로그 전달 → {KB_LOG_GROUP}",
        f"  바꾸기: Lambda {LAMBDA_NAME} 환경 변수 KB_ID, 역할 {CHAT_ROLE} 인라인 정책(새 KB ID)",
        f"  모니터링: 메트릭 필터 {len(METRIC_FILTERS)}개, 알람 {ALARM_ERRORS}/{ALARM_SLOW} (알림 없음), 대시보드 {DASHBOARD}",
        f"  문서 {len(docs)}개 하나씩 수집 (약 {ingest_min:.0f}분)",
        f"  /chat 호출 {info['planned_requests']}회 (질문 {qn} + 오류 테스트 {len(ERROR_TESTS)} + 버스트 {BURST_SIZE} + 반복), 상한 {MAX_HTTP_REQUESTS}",
        f"  끝나면 삭제: 위 '만들기' 전부 (KB 로그 그룹은 보고서용으로 남김)",
        f"  예상 소요: 약 {total:.0f}분 (상한 {MAX_RUN_MINUTES}분), 컬렉션 과금 약 {total / 60:.1f}시간분",
    ])


_deadline = [0.0]


def check_deadline() -> None:
    if _deadline[0] and time.monotonic() > _deadline[0]:
        raise SafetyStop(f"전체 실행 시간 상한 {MAX_RUN_MINUTES}분 초과")


def cmd_run(aws: AWS, dry_run: bool) -> int:
    info = preflight(aws)
    if dry_run:
        banner(plan_text(info))
        log("DRY-RUN OK: 실제로 실행하려면 --dry-run 없이 다시 실행")
        return 0

    state = {"started_at": now_utc().isoformat(), "phases": {}}
    save_state(state)
    if OUT.exists():
        for p in list(CAPTURES.glob("*.png")) + [OUT / n for n in ("summary.md", "traffic_results.csv",
                                                                   "logs_insights.json", "STATUS.txt")]:
            if p.exists():
                p.unlink()
    write_status("RUNNING")
    _deadline[0] = time.monotonic() + MAX_RUN_MINUTES * 60
    rows, ingest, retrieval, insights, images = [], [], [], {}, []
    error = None
    try:
        create_kb_stack(aws, info, state)
        check_deadline()
        ingest = ingest_docs(aws, info, state)
        check_deadline()
        retrieval = verify_retrieval(aws, state)
        wire_lambda(aws, info, state)
        setup_monitoring(aws, info, state)
        check_deadline()
        rows = send_traffic(info, state)
        check_deadline()
        log(f"지표가 모일 때까지 {METRICS_WAIT_SEC}초 대기")
        sleep(METRICS_WAIT_SEC)
        images = capture_metric_images(aws, info, state)
    except (Exception, KeyboardInterrupt) as e:  # noqa: BLE001
        error = e
        log(f"중단: {type(e).__name__}: {e}", "ERROR")
        log(mask(traceback.format_exc()), "ERROR")
    finally:
        try:
            cleaned = cleanup(aws, state)
        except Exception as e:  # noqa: BLE001
            cleaned = False
            log(f"정리 중 예외: {type(e).__name__}: {e}", "ERROR")
        try:
            insights = run_insights(aws, state)
            images += render_images(rows, insights, ingest)
            write_results(info, state, rows, ingest, retrieval, insights, images)
        except Exception as e:  # noqa: BLE001
            log(f"결과 저장 중 예외: {type(e).__name__}: {e}", "ERROR")
        masked = scan_outputs()
        if masked:
            log(f"결과 파일에서 계정 ID/비밀 값 패턴을 찾아 가렸음: {masked}", "WARN")
        else:
            log("결과 폴더 검사: 계정 ID·액세스 키 없음")

    status = []
    status.append("RUN: SUCCESS" if error is None else f"RUN: FAILED ({type(error).__name__}: {error})")
    status.append("CLEANUP: VERIFIED (KB·컬렉션·KB 역할 모두 삭제됨)" if cleaned
                  else "CLEANUP: NOT VERIFIED 🚨 지금 `python scripts/week4/week4_monitor.py cleanup` 실행 필요")
    write_status("\n".join(status))
    banner(" / ".join(status))
    if not cleaned:
        return 3
    return 0 if error is None else 2


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="캠퍼스 길잡이 4주차 모니터링 자동 실행")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("preflight", help="읽기 전용 점검")
    r = sub.add_parser("run", help="실행 (끝나면 자동 정리)")
    r.add_argument("--dry-run", action="store_true", help="계획만 출력")
    c = sub.add_parser("cleanup", help="KB 관련 과금 리소스 정리")
    c.add_argument("--all", action="store_true", help="대시보드·알람·메트릭 필터·KB 로그 그룹까지 정리")
    args = ap.parse_args(argv)

    os.environ["AWS_REGION"] = REGION
    os.environ["AWS_DEFAULT_REGION"] = REGION
    # SIGTERM(창 닫기 등)도 정리 단계를 거치게
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))

    try:
        aws = AWS(make_session())
        if args.cmd == "preflight":
            preflight(aws, strict_clean=False)
            return 0
        if args.cmd == "run":
            return cmd_run(aws, args.dry_run)
        if args.cmd == "cleanup":
            ok = cleanup(aws, load_state(), monitoring_too=args.all)
            return 0 if ok else 3
    except SafetyStop as e:
        log(f"멈춤: {e}", "ERROR")
        log("AWS 리소스는 바꾸지 않았습니다 (사전 점검 단계)." if args.cmd != "cleanup" else "정리 중 멈춤", "ERROR")
        return 4
    return 1


if __name__ == "__main__":
    sys.exit(main())
