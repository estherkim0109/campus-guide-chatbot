#!/usr/bin/env python3
"""week4_monitor.py 오프라인 모의 실행 (AWS 호출·비용 없음)

가짜 AWS로 전체 흐름을 돌려 보고 아래를 확인합니다.
  - 모든 AWS 호출의 파라미터가 boto3 API 형식에 맞는지 (botocore 모델로 검사)
  - 정상 실행 → 결과 파일 생성, 계정 ID가 결과에 남지 않음, 정리 확인
  - 중간 실패 → 그래도 정리됨
  - dry-run → AWS를 바꾸는 호출 0회
  - 다른 사람이 만든(태그 없는) 리소스가 있으면 멈추고 지우지 않음

usage: python scripts/week4/selftest.py      (boto3 필요, matplotlib 있으면 PNG까지)
"""
from __future__ import annotations

import importlib.util
import json
import re
import sys
import tempfile
from pathlib import Path

import boto3
import botocore.session
from botocore.credentials import Credentials
from botocore.exceptions import ClientError
from botocore.validate import validate_parameters

HERE = Path(__file__).resolve().parent
ACCOUNT = "123456789012"
READ_PREFIXES = ("get_", "list_", "describe_", "batch_get_", "retrieve", "converse", "start_query")


def load_module():
    spec = importlib.util.spec_from_file_location("week4_monitor", HERE / "week4_monitor.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def cerr(code, op="Op"):
    return ClientError({"Error": {"Code": code, "Message": code}}, op)


class Cloud:
    """아주 단순한 가짜 AWS 상태"""

    def __init__(self, foreign_kb=False, fail_ingest=False, fail_dashboard=False):
        self.calls = []          # (service, method)
        self.roles = {"campus-guide-chat-role": {"tags": [], "policies": {}}}
        self.coll = {}           # id -> dict
        self.kbs = {}            # id -> dict
        self.ds = {}             # (kb, ds) -> dict
        self.docs = {}
        self.sec_policies, self.acc_policies = set(), set()
        self.deliveries, self.dsrc, self.ddst = {}, set(), set()
        self.log_groups = {"/aws/lambda/campus-guide-chat"}
        self.filters, self.alarms, self.dashboards = set(), set(), set()
        self.lambda_env = {"KB_ID": "OLDKB12345", "MODEL_ID": "global.anthropic.claude-haiku-4-5-20251001-v1:0",
                           "NUM_RESULTS": "3"}
        self.fail_ingest = fail_ingest
        self.fail_dashboard = fail_dashboard
        self.coll_polls = 0
        if foreign_kb:
            self.kbs["FOREIGN001"] = {"name": "campus-guide-kb", "tags": {}, "status": "ACTIVE"}

    # ---- handlers: (service, method) -> fn(**params)
    def handle(self, svc, method, p):
        fn = getattr(self, f"{svc.replace('-', '_')}__{method}", None)
        if fn is None:
            if method.startswith(READ_PREFIXES):
                return {}
            return {}
        return fn(**p)

    # sts / s3
    def sts__get_caller_identity(self):
        return {"Account": ACCOUNT, "Arn": f"arn:aws:iam::{ACCOUNT}:user/dev-esther", "UserId": "X"}

    def s3__list_objects_v2(self, **_):
        keys = ["raw/academic/학칙.pdf", "raw/academic/학사일정.pdf", "raw/graduation/교육과정.pdf",
                "raw/scholarship/장학.pdf", "raw/academic/"]
        return {"Contents": [{"Key": k, "Size": 0 if k.endswith("/") else 1000 * (i + 1)} for i, k in enumerate(keys)]}

    # lambda
    def lambda__get_function_configuration(self, **_):
        return {"Environment": {"Variables": dict(self.lambda_env)},
                "Role": f"arn:aws:iam::{ACCOUNT}:role/campus-guide-chat-role",
                "LastUpdateStatus": "Successful", "State": "Active"}

    def lambda__update_function_configuration(self, FunctionName, Environment):
        self.lambda_env = Environment["Variables"]
        return {}

    # iam
    def iam__get_role(self, RoleName):
        if RoleName not in self.roles:
            raise cerr("NoSuchEntity")
        return {"Role": {"Arn": f"arn:aws:iam::{ACCOUNT}:role/{RoleName}", "RoleName": RoleName}}

    def iam__list_role_tags(self, RoleName):
        if RoleName not in self.roles:
            raise cerr("NoSuchEntity")
        return {"Tags": self.roles[RoleName]["tags"]}

    def iam__create_role(self, RoleName, Tags=(), **_):
        self.roles[RoleName] = {"tags": list(Tags), "policies": {}}
        return {"Role": {"Arn": f"arn:aws:iam::{ACCOUNT}:role/{RoleName}", "RoleName": RoleName}}

    def iam__put_role_policy(self, RoleName, PolicyName, PolicyDocument):
        json.loads(PolicyDocument)
        self.roles[RoleName]["policies"][PolicyName] = PolicyDocument
        return {}

    def iam__get_role_policy(self, RoleName, PolicyName):
        if RoleName == "campus-guide-chat-role" and PolicyName not in self.roles[RoleName]["policies"]:
            return {"RoleName": RoleName, "PolicyName": PolicyName, "PolicyDocument": {
                "Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Action": "bedrock:Retrieve",
                "Resource": f"arn:aws:bedrock:ap-northeast-2:{ACCOUNT}:knowledge-base/OLDKB12345"}]}}
        return {"RoleName": RoleName, "PolicyName": PolicyName,
                "PolicyDocument": self.roles[RoleName]["policies"][PolicyName]}

    def iam__delete_role_policy(self, RoleName, PolicyName):
        self.roles[RoleName]["policies"].pop(PolicyName, None)
        return {}

    def iam__delete_role(self, RoleName):
        if self.roles[RoleName]["policies"]:
            raise cerr("DeleteConflict")
        del self.roles[RoleName]
        return {}

    # apigw
    def apigatewayv2__get_apis(self):
        return {"Items": [{"Name": "campus-guide-api", "ApiId": "abc123defg",
                           "ApiEndpoint": "https://abc123defg.execute-api.ap-northeast-2.amazonaws.com"}]}

    def apigatewayv2__get_routes(self, ApiId):
        return {"Items": [{"RouteKey": "POST /chat"}, {"RouteKey": "GET /health"}]}

    def apigatewayv2__get_stages(self, ApiId):
        return {"Items": [{"StageName": "$default",
                           "DefaultRouteSettings": {"ThrottlingRateLimit": 5.0, "ThrottlingBurstLimit": 10}}]}

    # aoss
    def opensearchserverless__list_collections(self, collectionFilters=None, **_):
        return {"collectionSummaries": [dict(id=i, name=c["name"], arn=c["arn"], status=c["status"])
                                        for i, c in self.coll.items()]}

    def opensearchserverless__create_security_policy(self, name, type, policy, **_):
        json.loads(policy)
        self.sec_policies.add((type, name))
        return {}

    def opensearchserverless__create_access_policy(self, name, type, policy, **_):
        json.loads(policy)
        self.acc_policies.add(name)
        return {}

    def opensearchserverless__create_collection(self, name, tags=(), **_):
        assert ("encryption", "campus-guide-kb-enc") in self.sec_policies
        cid = "coll0000000000000001"
        self.coll[cid] = {"name": name, "tags": list(tags), "status": "CREATING",
                          "arn": f"arn:aws:aoss:ap-northeast-2:{ACCOUNT}:collection/{cid}"}
        return {"createCollectionDetail": {"id": cid, "name": name, "status": "CREATING"}}

    def opensearchserverless__batch_get_collection(self, ids=None, **_):
        self.coll_polls += 1
        out = []
        for i in ids or []:
            c = self.coll[i]
            if self.coll_polls > 2:
                c["status"] = "ACTIVE"
            out.append({"id": i, "arn": c["arn"], "status": c["status"],
                        "collectionEndpoint": f"https://{i}.ap-northeast-2.aoss.amazonaws.com"})
        return {"collectionDetails": out}

    def opensearchserverless__list_tags_for_resource(self, resourceArn):
        for c in self.coll.values():
            if c["arn"] == resourceArn:
                return {"tags": c["tags"]}
        return {"tags": []}

    def opensearchserverless__delete_collection(self, id):
        self.coll.pop(id)
        return {}

    def opensearchserverless__delete_access_policy(self, type, name):
        self.acc_policies.discard(name)
        return {}

    def opensearchserverless__delete_security_policy(self, type, name):
        self.sec_policies.discard((type, name))
        return {}

    # bedrock-agent
    def bedrock_agent__list_knowledge_bases(self, **_):
        return {"knowledgeBaseSummaries": [{"knowledgeBaseId": k, "name": v["name"], "status": v["status"],
                                            "updatedAt": "2026-12-08T00:00:00Z"} for k, v in self.kbs.items()]}

    def bedrock_agent__list_tags_for_resource(self, resourceArn):
        kid = resourceArn.rsplit("/", 1)[-1]
        return {"tags": self.kbs.get(kid, {}).get("tags", {})}

    def bedrock_agent__create_knowledge_base(self, name, tags=None, **_):
        kid = "NEWKB00001"
        self.kbs[kid] = {"name": name, "tags": tags or {}, "status": "ACTIVE"}
        return {"knowledgeBase": {"knowledgeBaseId": kid, "status": "CREATING"}}

    def bedrock_agent__get_knowledge_base(self, knowledgeBaseId):
        if knowledgeBaseId not in self.kbs:
            raise cerr("ResourceNotFoundException")
        return {"knowledgeBase": {"status": self.kbs[knowledgeBaseId]["status"]}}

    def bedrock_agent__create_data_source(self, knowledgeBaseId, name, **_):
        self.ds[(knowledgeBaseId, "DS00000001")] = {"name": name}
        return {"dataSource": {"dataSourceId": "DS00000001"}}

    def bedrock_agent__list_data_sources(self, knowledgeBaseId):
        return {"dataSourceSummaries": [{"dataSourceId": d, "name": v["name"], "knowledgeBaseId": k,
                                         "status": "AVAILABLE", "updatedAt": "2026-12-08T00:00:00Z"}
                                        for (k, d), v in self.ds.items() if k == knowledgeBaseId]}

    def bedrock_agent__get_data_source(self, knowledgeBaseId, dataSourceId):
        if (knowledgeBaseId, dataSourceId) not in self.ds:
            raise cerr("ResourceNotFoundException")
        return {"dataSource": {}}

    def bedrock_agent__delete_data_source(self, knowledgeBaseId, dataSourceId):
        self.ds.pop((knowledgeBaseId, dataSourceId))
        return {}

    def bedrock_agent__delete_knowledge_base(self, knowledgeBaseId):
        if any(k == knowledgeBaseId for k, _ in self.ds):
            raise cerr("ConflictException")
        self.kbs.pop(knowledgeBaseId)
        return {}

    def bedrock_agent__ingest_knowledge_base_documents(self, documents, **_):
        uri = documents[0]["content"]["s3"]["s3Location"]["uri"]
        if self.fail_ingest and "교육과정" in uri:
            raise cerr("InternalServerException")
        self.docs[uri] = "INDEXED"
        return {"documentDetails": []}

    def bedrock_agent__get_knowledge_base_documents(self, documentIdentifiers, **_):
        uri = documentIdentifiers[0]["s3"]["uri"]
        return {"documentDetails": [{"status": self.docs.get(uri, "IN_PROGRESS"), "knowledgeBaseId": "x",
                                     "dataSourceId": "x", "identifier": documentIdentifiers[0]}]}

    def bedrock_agent_runtime__retrieve(self, retrievalQuery, **_):
        q = retrievalQuery["text"]
        folder = "graduation" if "졸업" in q else ("scholarship" if "장학" in q else "academic")
        return {"retrievalResults": [{"content": {"text": "x"},
                                      "location": {"type": "S3", "s3Location": {"uri": f"s3://b/raw/{folder}/a.pdf"}}}]}

    # logs
    def logs__create_log_group(self, logGroupName, **_):
        self.log_groups.add(logGroupName)
        return {}

    def logs__put_delivery_source(self, name, **_):
        self.dsrc.add(name)
        return {}

    def logs__put_delivery_destination(self, name, **_):
        self.ddst.add(name)
        return {"deliveryDestination": {"arn": f"arn:aws:logs:ap-northeast-2:{ACCOUNT}:delivery-destination:{name}"}}

    def logs__create_delivery(self, deliverySourceName, **_):
        self.deliveries["dlv1"] = deliverySourceName
        return {"delivery": {"id": "dlv1"}}

    def logs__describe_deliveries(self, **_):
        return {"deliveries": [{"id": k, "deliverySourceName": v} for k, v in self.deliveries.items()]}

    def logs__delete_delivery(self, id):
        self.deliveries.pop(id)
        return {}

    def logs__delete_delivery_source(self, name):
        if name not in self.dsrc:
            raise cerr("ResourceNotFoundException")
        self.dsrc.discard(name)
        return {}

    def logs__delete_delivery_destination(self, name):
        if name not in self.ddst:
            raise cerr("ResourceNotFoundException")
        self.ddst.discard(name)
        return {}

    def logs__put_metric_filter(self, filterName, **_):
        self.filters.add(filterName)
        return {}

    def logs__start_query(self, queryString, **_):
        return {"queryId": "q-" + str(abs(hash(queryString)))}

    def logs__get_query_results(self, queryId):
        return {"status": "Complete", "results": [[{"field": "event", "value": "chat_answer"},
                                                   {"field": "count", "value": "42"},
                                                   {"field": "@ptr", "value": "zzz"},
                                                   {"field": "arn", "value": f"arn:aws:iam::{ACCOUNT}:x"}]]}

    def logs__delete_metric_filter(self, filterName, **_):
        self.filters.discard(filterName)
        return {}

    # cloudwatch
    def cloudwatch__delete_dashboards(self, DashboardNames):
        self.dashboards -= set(DashboardNames)
        return {}

    def cloudwatch__delete_alarms(self, AlarmNames):
        self.alarms -= set(AlarmNames)
        return {}

    def cloudwatch__put_metric_alarm(self, AlarmName, **_):
        self.alarms.add(AlarmName)
        return {}

    def cloudwatch__put_dashboard(self, DashboardName, DashboardBody):
        if self.fail_dashboard:
            raise cerr("InvalidParameterInput")
        json.loads(DashboardBody)
        self.dashboards.add(DashboardName)
        return {}

    def cloudwatch__list_metrics(self, **_):
        return {"Metrics": [{"Namespace": "AWS/Bedrock", "MetricName": "Invocations",
                             "Dimensions": [{"Name": "ModelId", "Value": "global.anthropic.claude-haiku-4-5-20251001-v1:0"}]},
                            {"Namespace": "AWS/Bedrock", "MetricName": "Invocations",
                             "Dimensions": [{"Name": "ModelId", "Value": "amazon.titan-embed-text-v2:0"}]}]}

    def cloudwatch__get_metric_widget_image(self, MetricWidget, OutputFormat):
        w = json.loads(MetricWidget)
        assert ACCOUNT not in MetricWidget, "그래프 정의에 계정 ID가 들어감"
        assert "abc123defg" not in json.dumps([m[-1] for m in w["metrics"]]), "범례에 API ID"
        for m in w["metrics"]:
            assert isinstance(m[-1], dict) and m[-1].get("label"), "label 없는 지표"
        return {"MetricWidgetImage": b"\x89PNG\r\n\x1a\nfake"}


class FakeClient:
    def __init__(self, cloud: Cloud, svc: str, real):
        self._cloud, self._svc, self._real = cloud, svc, real

    def __getattr__(self, method):
        api = self._real.meta.method_to_api_mapping.get(method)
        if api is None:
            raise AttributeError(f"{self._svc} has no method {method}")
        op = self._real.meta.service_model.operation_model(api)

        def call(**params):
            validate_parameters(params, op.input_shape)   # 형식 오류면 ParamValidationError
            self._cloud.calls.append((self._svc, method))
            return self._cloud.handle(self._svc, method, params)
        return call


class FakeSession:
    def __init__(self, cloud):
        self.cloud = cloud
        self._bs = boto3.Session(aws_access_key_id="AKIAFAKEFAKEFAKEFAKE", aws_secret_access_key="x",
                                 region_name="ap-northeast-2")

    def client(self, svc, region_name=None):
        return FakeClient(self.cloud, svc, self._bs.client(svc, region_name=region_name))

    def get_credentials(self):
        return Credentials("AKIAFAKEFAKEFAKEFAKE", "secret")


def fake_http_factory(m, cloud):
    burst = {"n": 0}

    def raw_http(url, method, data, headers, timeout=35):
        if ".aoss." in url:
            return 200, '{"acknowledged":true}'
        assert url.endswith("/chat") and "execute-api" in url
        if method == "GET":
            return 404, '{"message":"Not Found"}'
        try:
            body = json.loads((data or b"").decode())
        except ValueError:
            return 400, '{"error":"요청 형식이 올바르지 않습니다."}'
        q = str(body.get("question", "")).strip()
        if not q or len(q) > 500:
            return 400, '{"error":"질문을 입력해 주세요."}'
        if q == "졸업하려면 몇 학점이 필요한가요?":
            burst["n"] += 1
            if burst["n"] in (11, 12):
                return 429, '{"message":"Too Many Requests"}'
        if any(w in q for w in ("학식", "날씨", "셔틀", "서울대", "교수님", "주차", "기숙사")):
            return 200, json.dumps({"answer": "제공된 학교 문서에서 관련 내용을 찾지 못했습니다.", "sources": [],
                                    "latency_ms": 1500}, ensure_ascii=False)
        ans = (f"졸업 130학점, 평점 1.75, 3.25 2.75 2.25, 2개 학기 6개 학기, 2년, C+ A0, 2학년, 36 48, "
               f"이중 등록금, 24, 각각, 3월 3일, 6월 22일 7월 10일, 정해진 기간, 8월 31일, 9월 7일, 글로벌 의사소통 "
               f"계정 {ACCOUNT}")
        return 200, json.dumps({"answer": ans, "latency_ms": 2500,
                                "sources": [{"id": 1, "title": "학칙.pdf", "page": 18, "uri": "s3://b/raw/academic/학칙.pdf"}]},
                               ensure_ascii=False)
    return raw_http


def setup(tmp: Path, cloud: Cloud):
    m = load_module()
    m.OUT = tmp / "results"
    m.CAPTURES = m.OUT / "captures"
    m.STATE_DIR = tmp / ".week4"
    m.STATE_FILE = m.STATE_DIR / "state.json"
    m.LOG_FILE = m.STATE_DIR / "run.log"
    m.sleep = lambda s: None
    m.raw_http = fake_http_factory(m, cloud)
    m.make_session = lambda: FakeSession(cloud)
    return m


def mutating(cloud):
    return [c for c in cloud.calls if not c[1].startswith(READ_PREFIXES)]


def check(cond, msg):
    print(("  OK   " if cond else "  FAIL ") + msg)
    if not cond:
        check.failed += 1


check.failed = 0


def main():
    print("[1] dry-run: AWS 변경 없음")
    with tempfile.TemporaryDirectory() as t:
        cloud = Cloud()
        m = setup(Path(t), cloud)
        rc = m.main(["run", "--dry-run"])
        check(rc == 0, f"종료 코드 0 (실제 {rc})")
        check(mutating(cloud) == [], f"변경 호출 0회 (실제 {mutating(cloud)})")

    print("[2] 정상 실행")
    with tempfile.TemporaryDirectory() as t:
        cloud = Cloud()
        m = setup(Path(t), cloud)
        rc = m.main(["run"])
        out = Path(t) / "results"
        check(rc == 0, f"종료 코드 0 (실제 {rc})")
        check(not cloud.kbs and not cloud.coll and "campus-guide-kb-role" not in cloud.roles, "KB·컬렉션·KB 역할 삭제됨")
        check(not cloud.sec_policies and not cloud.acc_policies, "AOSS 정책 삭제됨")
        check(cloud.lambda_env["KB_ID"] == "NEWKB00001" and cloud.lambda_env["NUM_RESULTS"] == "3",
              "Lambda KB_ID만 교체, 다른 환경 변수 유지")
        check("knowledge-base/NEWKB00001" in cloud.roles["campus-guide-chat-role"]["policies"]["campus-guide-chat-bedrock"]
              and "OLDKB12345" not in cloud.roles["campus-guide-chat-role"]["policies"]["campus-guide-chat-bedrock"],
              "chat 역할 정책: KB ID만 새 값으로")
        check(cloud.dashboards == {"campus-guide-week4"} and len(cloud.alarms) == 2 and len(cloud.filters) == 4,
              "대시보드·알람·메트릭 필터 생성")
        for f in ("summary.md", "traffic_results.csv", "logs_insights.json", "STATUS.txt"):
            check((out / f).exists(), f"{f} 생성")
        text = "".join(p.read_text(encoding="utf-8-sig") for p in out.rglob("*") if p.suffix in (".md", ".csv", ".json", ".txt"))
        check(ACCOUNT not in text and not re.search(r"(?<!\d)\d{12}(?!\d)", text), "결과 파일에 계정 ID 없음")
        log_text = (Path(t) / ".week4/run.log").read_text(encoding="utf-8")
        check(ACCOUNT not in log_text, "실행 로그에도 계정 ID 없음")
        check("SUCCESS" in (out / "STATUS.txt").read_text(encoding="utf-8"), "STATUS SUCCESS")
        rows = (out / "traffic_results.csv").read_text(encoding="utf-8-sig").splitlines()
        check(len(rows) - 1 <= m.MAX_HTTP_REQUESTS, f"/chat 호출 {len(rows) - 1}회 ≤ 상한")
        pngs = sorted(p.name for p in (out / "captures").glob("*.png"))
        print("       캡처:", ", ".join(pngs))
        check(len(pngs) >= 9, "그래프 PNG 9개 이상")
        allowed_svcs = {"sts", "s3", "lambda", "iam", "apigatewayv2", "bedrock-runtime", "opensearchserverless",
                        "bedrock-agent", "bedrock-agent-runtime", "logs", "cloudwatch"}
        check({s for s, _ in cloud.calls} <= allowed_svcs, "허용된 서비스만 호출")
        bad = [c for c in mutating(cloud) if c[0] == "s3" or c[1] in ("create_user", "create_access_key",
                                                                      "attach_role_policy", "put_bucket_policy",
                                                                      "update_api", "update_stage")]
        check(not bad, f"금지 호출 없음 {bad}")

    print("[3] 문서 하나 수집 실패 → 기록하고 계속")
    with tempfile.TemporaryDirectory() as t:
        cloud = Cloud(fail_ingest=True)
        m = setup(Path(t), cloud)
        rc = m.main(["run"])
        summary = (Path(t) / "results/summary.md").read_text(encoding="utf-8")
        check(rc == 0 and "REQUEST_FAILED" in summary, f"계속 진행, 요약에 실패 문서 기록 (종료 코드 {rc})")
        check(not cloud.kbs and not cloud.coll, "정리됨")

    print("[3b] 중간(모니터링 설정)에서 실패 → 그래도 정리")
    with tempfile.TemporaryDirectory() as t:
        cloud = Cloud(fail_dashboard=True)
        m = setup(Path(t), cloud)
        rc = m.main(["run"])
        check(rc == 2, f"종료 코드 2 (실행 실패, 정리 완료) (실제 {rc})")
        check(not cloud.kbs and not cloud.coll and "campus-guide-kb-role" not in cloud.roles, "정리됨")
        check("CLEANUP: VERIFIED" in (Path(t) / "results/STATUS.txt").read_text(encoding="utf-8"), "STATUS에 정리 확인")

    print("[4] 태그 없는 같은 이름 KB가 있으면 시작하지 않음")
    with tempfile.TemporaryDirectory() as t:
        cloud = Cloud(foreign_kb=True)
        m = setup(Path(t), cloud)
        rc = m.main(["run"])
        check(rc == 4, f"종료 코드 4 (사전 점검에서 멈춤) (실제 {rc})")
        check(mutating(cloud) == [], "변경 호출 0회")
        rc = m.main(["cleanup"])
        check("FOREIGN001" in cloud.kbs, "cleanup도 태그 없는 KB는 지우지 않음")
        check(rc == 3, f"cleanup 종료 코드 3 (사람 확인 필요) (실제 {rc})")

    print("[5] cleanup --all")
    with tempfile.TemporaryDirectory() as t:
        cloud = Cloud()
        m = setup(Path(t), cloud)
        m.main(["run"])
        rc = m.main(["cleanup", "--all"])
        check(rc == 0 and not cloud.dashboards and not cloud.alarms and not cloud.filters, "모니터링 리소스까지 삭제")

    print()
    print("SELFTEST PASSED" if not check.failed else f"SELFTEST FAILED ({check.failed}개)")
    return 1 if check.failed else 0


if __name__ == "__main__":
    sys.exit(main())
