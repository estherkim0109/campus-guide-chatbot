"""OpenSearch Serverless 컬렉션에 Bedrock KB용 벡터 인덱스 생성 (SigV4 서명)
콘솔 Quick create 대신 CLI로 KB를 만들 때 사용 (docs/week3/resources.md 참고)

usage:
  ( eval "$(aws configure export-credentials --format env)"; \
    python infra/create_kb_index.py <collection_endpoint> [create|get] )
필요 패키지: boto3
"""
import hashlib, json, sys, urllib.request, urllib.error
import boto3
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest

REGION = "ap-northeast-2"
INDEX = "bedrock-knowledge-base-default-index"
endpoint, action = sys.argv[1].rstrip("/"), (sys.argv[2] if len(sys.argv) > 2 else "create")

body = {
    "settings": {"index": {"knn": True, "knn.algo_param.ef_search": 512}},
    "mappings": {
        "properties": {
            "bedrock-knowledge-base-default-vector": {
                "type": "knn_vector",
                "dimension": 1024,  # Titan Text Embeddings V2 기본 차원
                "method": {"name": "hnsw", "engine": "faiss", "space_type": "l2",
                           "parameters": {"ef_construction": 512, "m": 16}},
            },
            "AMAZON_BEDROCK_TEXT_CHUNK": {"type": "text"},
            "AMAZON_BEDROCK_METADATA": {"type": "text", "index": False},
        }
    },
}

method = "PUT" if action == "create" else "GET"
data = json.dumps(body).encode() if method == "PUT" else None
# AOSS는 서명된 요청에 본문 해시 헤더(x-amz-content-sha256)가 꼭 있어야 함 (없으면 403)
req = AWSRequest(method=method, url=f"{endpoint}/{INDEX}", data=data,
                 headers={"Content-Type": "application/json",
                          "x-amz-content-sha256": hashlib.sha256(data or b"").hexdigest()})
SigV4Auth(boto3.Session().get_credentials(), "aoss", REGION).add_auth(req)
r = urllib.request.Request(req.url, data=data, headers=dict(req.headers), method=method)
try:
    with urllib.request.urlopen(r) as resp:
        print(resp.status, resp.read().decode()[:500])
except urllib.error.HTTPError as e:
    print(e.code, e.read().decode()[:500])
    sys.exit(1)
