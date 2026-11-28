# AskAnswers — Role-Based Enterprise RAG & Hybrid Retrieval Engine

![Python](https://img.shields.io/badge/Python-3.11+-3776AB?style=flat&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688?style=flat&logo=fastapi&logoColor=white)
![LLM](https://img.shields.io/badge/AWS_Bedrock-Claude_3.5_Haiku_%26_3.7_Sonnet-FF9900?style=flat&logo=amazonaws&logoColor=white)
![Retrieval](https://img.shields.io/badge/Retrieval-Hybrid_%2B_Custom_BM25_Reranker-6366F1?style=flat)
![Database](https://img.shields.io/badge/Database-PostgreSQL_%2B_SQLAlchemy-4169E1?style=flat&logo=postgresql&logoColor=white)

An enterprise, role-based Retrieval-Augmented Generation (RAG) backend built for high-volume customer support and internal operations. It routes queries through a fast **Gatekeeper LLM**, enforces **role-isolated Knowledge Base access**, runs **parallel hybrid search with a custom multi-signal BM25 reranker**, and streams grounded answers over **Server-Sent Events (SSE)** with deterministic, zero-hallucination source citations.

## Why Two-Tier RAG + Custom Reranking?

1. **Latency & Cost Optimization via Gatekeeper Routing:** Uses **Claude 3.5 Haiku** as a sub-second Gatekeeper to classify intent, generate thread titles, and decompose questions into parallel search sub-queries—with a fallback retrieval override so valid queries are never falsely rejected.
2. **High Precision on Operational Tables & Exact Codes:** Pairs **AWS Bedrock Hybrid Search** (vector + keyword) with a custom Python **BM25Okapi + Regex Reranker** that boosts structured timestamps, measurements, and article title matches while penalizing verbose noise.
3. **Zero-Hallucination Source Attribution:** Indexes retrieved chunks as `[1]..[8]`, instructs **Claude 3.7 Sonnet (`temperature=0.0`)** to cite bracket indices, and programmatically resolves those indices to verified Knowledge Base permalinks.

## System Architecture & Request Flow

```mermaid
flowchart TD
    A[Client UI: POST /converse or /converse/stream] --> B[FastAPI Controller + PostgreSQL Thread/Message Init]
    B --> C[Gatekeeper LLM: Claude 3.5 Haiku]
    C --> D{retrieval == true?}
    D -- False --> E[Fallback KB Safety Check]
    E -- No Match --> F[Return Clarification Question & Persist]
    E -- Docs Found: Override --> G[Role-Based Knowledge Base Router]
    D -- True --> G
    G --> H[Parallel Hybrid Retrieval via asyncio.gather]
    H --> I[Score Filter >= 0.22 + MD5 Deduplication]
    I --> J[Custom BM25Okapi + Regex Reranker]
    J --> K[Top 8 Grounded Chunks]
    K --> L[Generator LLM: Claude 3.7 Sonnet at temp=0.0]
    L --> M[Deterministic Citation Resolver + PostgreSQL Commit]
```

## Repository Structure

```text
askanswers/
├── bot_service/src/backend/
│   ├── main.py                     # FastAPI entrypoint & Uvicorn runner
│   ├── aws_bedrock/manager.py      # Bedrock Runtime, Agent & Prompt Management
│   ├── common/                     # Config, security validation, JSON parser & logging
│   ├── conversation/               # /converse, SSE /converse/stream, BM25 reranker & ORM
│   ├── database/manager.py         # PostgreSQL connection pooling & SQLite fallback
│   └── health/                     # Liveness & readiness probes
├── benchmarks/                     # Automated retrieval & latency evaluation suite
├── archive/                        # Legacy v1 Lambda & async feedback Lambda reference
├── Dockerfile                      # Production container build
├── docker-compose-main.yml         # Local multi-container stack
└── .env.example                    # Environment variable template
```

## API Endpoints

| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `POST` | `/askanswers-be/api/v1/converse` | Synchronous RAG chat completion with verified source links |
| `POST` | `/askanswers-be/api/v1/converse/stream` | Real-time Server-Sent Events (SSE) token streaming endpoint |
| `GET` | `/askanswers-be/api/v1/threads` | Retrieve paginated conversation history for a user |
| `GET` | `/askanswers-be/api/v1/threads/{thread_id}/messages` | Fetch full message history, retrieved chunks, and feedback status |
| `PATCH` | `/askanswers-be/api/v1/threads/{thread_id}` | Rename a thread or move it to a folder |
| `POST` | `/askanswers-be/api/v1/folder` | Create a validated user folder to organize saved threads |
| `GET` | `/health` | Service health check endpoint |

## Quickstart

```bash
git clone [https://github.com/Chayanrwt/askanswers.git](https://github.com/Chayanrwt/askanswers.git)
cd askanswers
python -m venv .venv
source .venv/Scripts/activate      # macOS/Linux: source .venv/bin/activate
pip install -r bot_service/src/backend/requirements.txt
cp .env.example .env
cd bot_service/src/backend
uvicorn main:app --host 0.0.0.0 --port 8000 --reload
```