"""캠퍼스 길잡이 질문 응답 Lambda (POST /chat)

학생 질문 → Bedrock Knowledge Base에서 관련 문서 검색 → Claude로 답변 생성 → 답변과 출처를 돌려줌.
RetrieveAndGenerate API 한 번으로 검색과 생성을 같이 처리한다.

환경 변수
  KB_ID        Knowledge Base ID (예: ABCDEFGHIJ)
  MODEL_ID     답변 생성 모델. 다음 중 하나
               - 추론 프로필 ID (예: apac.anthropic.claude-...)  → 계정 ID는 실행 중인 함수 ARN에서 읽음
               - 기반 모델 ID (예: anthropic.claude-...)
               - 전체 ARN (arn:aws:bedrock:...)
  NUM_RESULTS  검색할 문서 조각 수 (기본 5)
"""
import json, os, time, boto3
from botocore.exceptions import ClientError

REGION = os.environ.get("AWS_REGION", "ap-northeast-2")
KB_ID = os.environ.get("KB_ID", "")
MODEL_ID = os.environ.get("MODEL_ID", "")
NUM_RESULTS = int(os.environ.get("NUM_RESULTS", "5"))
MAX_QUESTION_LEN = 500
EXCERPT_LEN = 300

client = boto3.client("bedrock-agent-runtime", region_name=REGION)

# $search_results$ 자리에 검색된 문서 조각이 들어감. $output_format_instructions$가 있어야 출처(citation)가 붙음
PROMPT_TEMPLATE = """당신은 대학교 생활 안내 챗봇 "캠퍼스 길잡이"입니다.
아래 검색 결과에 있는 학교 문서 내용만 근거로 학생의 질문에 한국어로 답하세요.

규칙:
- 검색 결과에 없는 내용은 추측하지 말고 "제공된 학교 문서에서 관련 내용을 찾지 못했습니다. 학과 사무실이나 학생지원팀에 문의해 주세요."라고 답하세요.
- 학점, 금액, 날짜, 기준 같은 숫자는 문서에 적힌 그대로 쓰세요.
- 3~6문장 정도로 간결하게, 필요하면 목록으로 정리하세요.

검색 결과:
$search_results$

$output_format_instructions$

학생 질문: $query$"""

# 오류 코드별 사용자 안내 문구
ERROR_MESSAGES = {
    "AccessDeniedException": "AI 서비스 접근 권한이 없습니다. 관리자에게 문의해 주세요.",
    "ResourceNotFoundException": "지식 베이스를 찾을 수 없습니다. 관리자에게 문의해 주세요.",
    "ThrottlingException": "요청이 많아 잠시 처리할 수 없습니다. 잠시 후 다시 시도해 주세요.",
    "ServiceQuotaExceededException": "요청이 많아 잠시 처리할 수 없습니다. 잠시 후 다시 시도해 주세요.",
    "ValidationException": "요청을 처리할 수 없습니다. 질문을 바꿔서 다시 시도해 주세요.",
}


def log(event, **fields):
    print(json.dumps({"event": event, **fields}, ensure_ascii=False))  # CloudWatch 확인용


def response(status, body):
    return {
        "statusCode": status,
        "headers": {"Content-Type": "application/json; charset=utf-8"},
        "body": json.dumps(body, ensure_ascii=False),
    }


def model_arn(context):
    """MODEL_ID를 RetrieveAndGenerate가 받는 ARN 형태로 바꿈 (계정 ID를 코드에 적지 않기 위해)"""
    if MODEL_ID.startswith("arn:"):
        return MODEL_ID
    prefix = MODEL_ID.split(".", 1)[0]
    if prefix in ("apac", "global", "us", "eu", "jp", "au"):  # 교차 리전 추론 프로필
        account_id = context.invoked_function_arn.split(":")[4]
        return f"arn:aws:bedrock:{REGION}:{account_id}:inference-profile/{MODEL_ID}"
    return f"arn:aws:bedrock:{REGION}::foundation-model/{MODEL_ID}"


def parse_body(event):
    body = event.get("body") or "{}"
    if event.get("isBase64Encoded"):
        import base64
        body = base64.b64decode(body).decode("utf-8")
    return json.loads(body)


def build_sources(citations):
    """citation 목록에서 출처(문서)를 중복 없이 모으고, 답변 문장마다 출처 번호를 붙임"""
    sources, index_by_key, parts = [], {}, []
    for c in citations:
        text = c.get("generatedResponsePart", {}).get("textResponsePart", {}).get("text", "")
        refs = []
        for ref in c.get("retrievedReferences", []):
            uri = ref.get("location", {}).get("s3Location", {}).get("uri", "")
            meta = ref.get("metadata", {}) or {}
            page = meta.get("x-amz-bedrock-kb-document-page-number")
            key = (uri, page)
            if key not in index_by_key:
                index_by_key[key] = len(sources) + 1
                excerpt = " ".join(ref.get("content", {}).get("text", "").split())
                sources.append({
                    "id": index_by_key[key],
                    "title": uri.rsplit("/", 1)[-1] or uri,
                    "uri": uri,
                    "page": int(page) if isinstance(page, (int, float)) else page,
                    "excerpt": excerpt[:EXCERPT_LEN] + ("…" if len(excerpt) > EXCERPT_LEN else ""),
                })
            if index_by_key[key] not in refs:
                refs.append(index_by_key[key])
        parts.append({"text": text, "source_ids": refs})
    return sources, parts


def lambda_handler(event, context):
    method = event.get("requestContext", {}).get("http", {}).get("method", "POST")
    if method == "OPTIONS":  # CORS 사전 요청 (보통 API Gateway가 처리)
        return {"statusCode": 204, "headers": {}, "body": ""}

    try:
        data = parse_body(event)
    except (ValueError, UnicodeDecodeError):
        return response(400, {"error": "요청 형식이 올바르지 않습니다. JSON으로 보내 주세요."})

    question = str(data.get("question", "")).strip()
    if not question:
        return response(400, {"error": "질문을 입력해 주세요."})
    if len(question) > MAX_QUESTION_LEN:
        return response(400, {"error": f"질문은 {MAX_QUESTION_LEN}자 이내로 입력해 주세요."})

    params = {
        "input": {"text": question},
        "retrieveAndGenerateConfiguration": {
            "type": "KNOWLEDGE_BASE",
            "knowledgeBaseConfiguration": {
                "knowledgeBaseId": KB_ID,
                "modelArn": model_arn(context),
                "retrievalConfiguration": {
                    "vectorSearchConfiguration": {"numberOfResults": NUM_RESULTS}
                },
                "generationConfiguration": {
                    "promptTemplate": {"textPromptTemplate": PROMPT_TEMPLATE},
                    "inferenceConfig": {"textInferenceConfig": {"maxTokens": 1024, "temperature": 0}},
                },
            },
        },
    }
    if data.get("session_id"):  # 같은 대화 이어가기 (선택)
        params["sessionId"] = str(data["session_id"])

    started = time.time()
    try:
        res = client.retrieve_and_generate(**params)
    except ClientError as e:
        code = e.response.get("Error", {}).get("Code", "Unknown")
        log("chat_error", error_code=code, error=str(e), question=question[:100])
        status = 429 if code in ("ThrottlingException", "ServiceQuotaExceededException") else 502
        return response(status, {"error": ERROR_MESSAGES.get(code, "답변을 만드는 중 오류가 발생했습니다."), "code": code})
    except Exception as e:
        log("chat_error", error_code="Internal", error=str(e), question=question[:100])
        return response(500, {"error": "답변을 만드는 중 오류가 발생했습니다.", "code": "Internal"})

    answer = res.get("output", {}).get("text", "")
    sources, parts = build_sources(res.get("citations", []))
    latency_ms = int((time.time() - started) * 1000)
    log("chat_answer", question=question[:100], source_count=len(sources), latency_ms=latency_ms,
        guardrail=res.get("guardrailAction"))

    return response(200, {
        "question": question,
        "answer": answer,
        "parts": parts,        # 답변 조각 + 해당 조각의 출처 번호
        "sources": sources,    # 출처 문서 목록
        "session_id": res.get("sessionId"),
        "latency_ms": latency_ms,
    })
