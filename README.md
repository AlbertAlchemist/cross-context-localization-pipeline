# Cross-Context Localization & Proofreading Pipeline

> **Local FastAPI agentic workflow harness for long-document localization & proofreading with Blackboard State, cross-chunk terminology memory, and checkpoint rollback.**

长文档本地化与校对流水线：通过**上下文重叠分块**、**共享黑板记忆（Blackboard State）**、**多 Agent 协作（Localizer / Proofreader / Verifier / Repair / Reviewer）**以及**检查点回滚自修复（Checkpoint Rollback）**，解决长文档翻译中的上下文割裂与术语不统一问题。

---

## Architecture

```mermaid
flowchart LR
    R[Reader<br/>MD / PDF / JSON / Dir] --> C[Chunker<br/>Non-overlapping + Context Overlap]
    C --> L[Chunk Localizer Agent]
    L --> P[Proofreader Agent]
    P --> V{Glossary Verifier}
    V -- Pass --> M[Commit & Update Term Memory]
    V -- Fail --> RB[Restore Checkpoint Snapshot<br/>Queue Retry Guidance]
    RB -- Attempt < Max --> L
    RB -- Retries Exhausted --> RP[Repair Agent]
    RP --> V2{Re-Verify}
    V2 -- Pass --> M
    M --> DR[Document Reviewer Agent]
    DR --> W[Writer]
    L -. read/write .-> BB[(BlackboardState)]
    M -. persist terms .-> BB
```

---

## Key Engineering Highlights

- **Context-Preserving Chunking**: Splits Markdown, JSON, plain text, folders, and PDF (`pypdf`) along natural paragraph/sentence boundaries while passing only a trailing `chunk_overlap` window as context—preventing duplicated output.
- **Decoupled Multi-Agent Pipeline**: Separates `ChunkLocalizerAgent`, `ProofreaderAgent`, `GlossaryVerifierAgent`, `RepairAgent`, and `DocumentReviewerAgent` behind a clean `AgentBundle` orchestration layer (`harness.py`).
- **Pluggable `LLMProvider` Abstraction**: Runs deterministically offline with `MockHelloAgentProvider` (`AGENT_PROVIDER=mock`) or connects to any OpenAI-compatible chat endpoint (`AGENT_PROVIDER=openai`) via zero-bloat standard-library `urllib`.
- **Blackboard State & Checkpoint Rollback**: Stores canonical glossary decisions, `term_memory`, compact audit trails, and run metrics in `BlackboardState`. On glossary verification failure, speculative edits are rolled back via `snapshot()` / `restore()` and retried with structured `retry_guidance` before invoking `RepairAgent`.
- **FastAPI + Built-in UI + OpenAPI**: Provides a browser upload UI at `/`, Swagger UI at `/docs`, and programmatic endpoints (`/pipeline/upload`, `/pipeline/run`, `/health`, `/config`).
- **Tested Reliability**: Covered by `pytest` unit and API integration tests (`tests/test_state.py`, `tests/test_harness.py`, `tests/test_api.py`).

---

## Quick Start

```bash
pip install -r requirements.txt
cp .env.example .env
python main.py
```

Open:
- Upload Web UI: `http://127.0.0.1:8000/`
- Swagger UI (OpenAPI): `http://127.0.0.1:8000/docs`

Run tests:

```bash
python -m pytest -v
```

Try the bundled sample document (`samples/demo_doc.md`) via API:

```bash
curl -X POST http://127.0.0.1:8000/pipeline/run \
  -H "Content-Type: application/json" \
  -d '{"input_path": "samples/demo_doc.md", "target_locale": "ja-JP", "return_chunks": true}'
```

---

## Project Layout

```text
.
├── api.py              # FastAPI app, web upload UI, and REST endpoints
├── agents.py           # Localizer, Proofreader, GlossaryVerifier, Repair, Reviewer
├── config.py           # Runtime & provider configuration (.env loader)
├── harness.py          # LocalizationPipeline orchestration & checkpoint/rollback loop
├── hello_agent.py      # LLMProvider protocol, mock provider, OpenAI-compatible adapter
├── main.py             # Uvicorn entrypoint
├── schemas.py          # Pydantic request/response schemas
├── state.py            # BlackboardState, ChunkState, snapshot/restore, term memory
├── samples/            # Portable demo document
└── tests/              # Pytest suite (state, harness, API)
```
