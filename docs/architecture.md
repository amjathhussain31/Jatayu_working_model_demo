# Architecture — Circular to Live Rule

**Principle:** *AI drafts. Code validates. A human decides.*

## System & Workflow Diagram

```mermaid
flowchart TD
    UI["React + Vite + TypeScript UI<br/>(10-Step Tracker, Boundary Lab, Split PDF View, Scorecard)"]
    API["FastAPI Backend<br/>(/runs, /runs/{id}/events SSE, /approve, /reject, /edit, /scorecard)"]
    DB[("SQLite Store & LangGraph Checkpointer<br/>runs · clauses · obligations · rule_versions · audit_log")]

    UI -->|REST + Multipart PDF| API
    API -->|SSE live step events| UI
    API <--> DB

    subgraph Workflow["LangGraph Main Compliance Workflow (SQLite Checkpointed)"]
        Intake["1-2. Intake (CODE)<br/>PyMuPDF Parser + BBox + Heuristic Injection Detector"]
        Extract["3. Extract (AI)<br/>Obligation Extractor + Bank Profile"]
        Unsup["Unsupported List<br/>(Skip Authoring)"]
        Map["4. Map (AI + Local RAG)<br/>Policy Embedding Index + existing_rules.json"]

        subgraph Loop["5-6. Author / Validate Subgraph (Max 3 Iterations)"]
            Author["Author (AI)<br/>Rule DSL JSON Draft<br/>(+ deterministic INJECT_FAULT)"]
            Validate["Validate (CODE)<br/>Schema · Source · Whitelist · Contradictions · Boundary Matrix"]
            Author --> Validate
            Validate -->|"Fail: exact failing cases"| Author
        end

        Backtest["7. Backtest (CODE)<br/>Replay 50,000 SYNTHETIC txns (Old vs New Rule)"]
        Impact["8. Impact (AI + Code Verify)<br/>4-Sentence Summary + Number Verification"]
        ApproveGate["9. Human Approval Gate (HUMAN)<br/>LangGraph interrupt() Pause"]
        Record["10. Record Approval (HUMAN)<br/>APPROVED Rule + Append-Only Audit Log"]

        Intake --> Extract
        Extract -->|"supported=false"| Unsup
        Extract -->|"supported=true"| Map
        Map --> Author
        Validate -->|"Pass: VALIDATED"| Backtest
        Backtest --> Impact
        Impact --> ApproveGate
        ApproveGate -->|"Reject + reviewer comment"| Author
        ApproveGate -->|"Approve + reviewer_id"| Record
    end

    API --> Workflow
```

## Component Responsibilities

| Layer | Module | Actor | Deterministic / AI | Responsibility |
| --- | --- | --- | --- | --- |
| **Ingest** | `backend/app/ingest/parser.py` | `CODE` | Deterministic (PyMuPDF) | Extracts numbered clauses, page numbers, `[x0, y0, x1, y1]` bounding boxes, and detects suspicious instruction-like text. |
| **LLM Wrapper** | `backend/app/llm/client.py` | `AI` | LiteLLM (`temp=0`) | Enforces JSON-mode Pydantic validation, max 2 retries, SHA-256 prompt disk cache (`data/llm_cache/`), and `DEMO_MODE=cached`. |
| **Extractor** | `backend/app/agents/extractor.py` | `AI` | LLM + Pydantic | Extracts `Obligation` objects against `data/bank_profile.json`, quotes verbatim clauses, and flags non-DSL clauses as `supported=false`. |
| **Policy Mapper** | `backend/app/agents/policy_mapper.py` | `AI` | Local RAG + LLM | Indexes `data/policies/*.md` with local Blake2b embeddings and maps each supported obligation (`NEW`, `CHANGE`, `COVERED`). |
| **Rule Author** | `backend/app/agents/rule_author.py` | `AI` | LLM + Code Guardrail | Drafts `Rule` DSL JSON (`DRAFT`) with mandatory source citation; supports deterministic `INJECT_FAULT=true` on attempt 1. |
| **Rule Engine & Validator** | `backend/app/rules/engine.py`, `validator.py` | `CODE` | Pure Python | Evaluates rules (`evaluate`, `explain`), checks schema/source/whitelist/contradictions, and runs the obligation boundary test matrix. |
| **Backtest Runner** | `backend/app/backtest/runner.py` | `CODE` | Pure Python | Replays 50,000 `SYNTHETIC` rows in `data/transactions/synthetic.csv` through old vs new rules, capturing boundary changes. |
| **Impact Analyst** | `backend/app/agents/impact_analyst.py` | `AI` + `CODE` | LLM + Verifier | Generates a 4-sentence summary and verifies every number exists in `BacktestReport`, falling back to a template if not. |
| **Orchestration & Persistence** | `backend/app/graph/workflow.py`, `backend/app/db/store.py` | `CODE` / `HUMAN` | LangGraph + SQLite | Checkpoints state across `interrupt()`, tracks the `obligation -> clause -> rule` registry, and enforces an append-only `audit_log`. |
| **Frontend** | `frontend/src/` | `HUMAN` | React + Vite + TS | Live SSE 10-step tracker, split PDF clause highlight view, Boundary Test Lab (`Attempt 1/2`), Recharts backtest charts, approval gate, and Scorecard. |
