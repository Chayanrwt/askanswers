# AskAnswers — System Architecture & Retrieval Design

## 1. Two-Tier LLM Routing
- **Gatekeeper (`Claude 3.5 Haiku`):** Classifies intent (`retrieval: true/false`), generates concise thread titles on turn 1, and decomposes complex questions into parallel search sub-queries.
- **Fallback Safety Override:** If the Gatekeeper returns `retrieval: false`, the backend executes a lightweight raw-query check against the Knowledge Base and overrides to `true` if relevant documents exist.
- **Generator (`Claude 3.7 Sonnet`, `temperature=0.0`):** Synthesizes grounded answers strictly from the top 8 reranked chunks over synchronous JSON (`/converse`) or real-time SSE (`/converse/stream`).

## 2. Custom Multi-Signal Reranker (`conversation/manager.py`)
Candidate chunks (up to 50 deduplicated via MD5 hash after filtering `< 0.22` semantic score) are normalized (`_clean_text`) and scored via:

`Rerank Score = (5.0 * Semantic) + (0.7 * BM25Okapi) + (1.2 * Title Match) + (0.6 * Query Density) + Regex Boosts - Length Penalty`

- **Regex Boosts:** `+2.0` for timestamps (`HH:MM`), `+1.0` for measurements (`kg`, `cm`, `lb`) and uppercase policy/department codes.
- **Length Penalty:** Caps at `4.0` (`token_count / 300`) so concise policy rows outrank verbose paragraphs.

## 3. Zero-Hallucination Citation Pipeline
Retrieved chunks are injected into the prompt with bracket indices (`[1]..[8]`). After generation, `_extract_used_chunks()` parses cited indices, resolves them to verified Knowledge Base permalink metadata, strips raw brackets from prose (`_remove_citations()`), and appends a formatted `## Sources` section.