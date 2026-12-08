# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

Campus guide chatbot: a serverless RAG Q&A service on AWS (Seoul region, `ap-northeast-2`) that answers student questions from university documents. It's a cloud architecture course project. Code comments and user-facing strings are in Korean.

The project is at an early stage (week 3 MVP). There is a health-check Lambda, a `/chat` RAG Lambda, IAM policy JSONs and a static frontend. There is no build system, dependency manifest, test suite, linter or IaC tool yet. Resources are provisioned by hand in the AWS console, and Lambda code is deployed as zip uploads (`*.zip` is gitignored).

## Target architecture (`docs/architecture.png`)

The diagram is the source of truth for planned components. New code should fit into one of these flows:

- **Query path:** Student → WAF → CloudFront (serves the static frontend from an S3 bucket) → API Gateway `/chat` (Cognito token validation) → Q&A Lambda. That Lambda retrieves from Bedrock Knowledge Bases, generates an answer with Bedrock Claude, and stores conversation history and feedback in DynamoDB.
- **Ingestion path:** An admin uploads documents to the S3 docs bucket (`raw/` and `meta/` prefixes). This triggers EventBridge, then a trigger Lambda, then a Knowledge Base ingestion job. The job chunks and embeds documents with Titan Embeddings V2 and indexes them in OpenSearch Serverless.
- **Cross-cutting:** least-privilege IAM roles per function, KMS encryption, CloudWatch Logs/dashboards/alarms and CloudTrail.

## Layout and conventions

- `backend/<function>/lambda_function.py`: one directory per Lambda, with handler `lambda_handler`. `backend/health/` lists `raw/` in the docs bucket to verify S3 access. Its bucket name comes from the `DOCS_BUCKET` env var. `backend/chat/` handles `POST /chat`: it calls Bedrock `RetrieveAndGenerate` with the `KB_ID` and `MODEL_ID` env vars (an inference profile ID gets its account ID from the function ARN) and returns `answer`, `parts` and `sources`.
- `infra/`: IAM policy JSON documents attached to Lambda roles by hand. `campus-guide-docs-read.json` grants read-only access to the `campus-guide-docs-esther` bucket. `campus-guide-chat-bedrock.json` is the `/chat` role policy; it uses `<ACCOUNT_ID>`/`<KB_ID>` placeholders that are filled with `sed` at deploy time. Keep policies scoped to specific resources and never commit real account IDs.
- `frontend/`: static web app (S3 + CloudFront). The API URL lives in `frontend/config.js`, which is gitignored; `config.example.js` is the template.
- `docs/week3/`: deployment guide, debugging log template and test results for the week-3 MVP.
- `docs/week4/` + `scripts/week4/`: week-4 monitoring. `week4_monitor.py` recreates the KB, sends test traffic from `docs/week4/questions.csv`, saves CloudWatch graph PNGs and Logs Insights results to `docs/week4/results/`, then always deletes the KB stack (allowlisted names + `ManagedBy=week4-script` tag). `selftest.py` runs it against a fake AWS; run it after any change. Run state goes to `.week4/` (gitignored).
- Lambdas log structured JSON to stdout (`print(json.dumps({"event": ..., ...}, ensure_ascii=False))`) for CloudWatch, and return API Gateway proxy responses with `Content-Type: application/json; charset=utf-8`. Keep `ensure_ascii=False` so Korean text stays readable.

## Running locally

There is no test harness. To exercise a handler, set the env vars and AWS credentials, then call it directly:

```bash
DOCS_BUCKET=campus-guide-docs-esther AWS_REGION=ap-northeast-2 \
  python -c "import sys; sys.path.insert(0,'backend/health'); from lambda_function import lambda_handler; print(lambda_handler({}, None))"
```
