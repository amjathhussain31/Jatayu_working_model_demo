# Circular to Live Rule

**PoC for Virtusa Jatayu Use Case 2** — turning regulatory circulars (RBI e-mandate AFA thresholds) into deterministic, source-cited compliance rules.

**Core Principle:** *AI drafts. Code validates. A human decides.*

> **SYNTHETIC DATA NOTICE:** All transaction datasets (`data/transactions/synthetic.csv`) and backtest metrics in this PoC are **100% SYNTHETIC**.

## Setup in 5 Commands

```bash
# 1. Clone the repository
git clone <repo-url> && cd Jatayu_working_model_demo

# 2. Create environment config (no API key required for cached demo mode)
cp .env.example .env

# 3. Run the deterministic test suite and frontend build
make test

# 4. Launch the full stack in cached fault-injection demo mode (DEMO_MODE=cached, INJECT_FAULT=true)
make demo

# 5. Open the UI in your browser
# Frontend: http://localhost:5173   |   Backend API & Swagger: http://localhost:8000/docs
```

To run against a live LLM provider instead of the disk cache, set `LLM_MODEL` and your provider key (e.g. `OPENAI_API_KEY` or `GEMINI_API_KEY`) in `.env` and run:

```bash
make live
```

*(Note: On Windows without `make`, run `docker compose up --build` directly or start `uvicorn` in `backend/` and `npm run dev` in `frontend/`.)*

## Key Guarantees (Hard Rules)

1. **Draft-Only AI**: LLMs run at `temperature=0` through [client.py](backend/app/llm/client.py) (LiteLLM + JSON schema validation + 2 retries + prompt-hash disk cache + `DEMO_MODE=cached`).
2. **Deterministic Code Controls**: Rule evaluation ([engine.py](backend/app/rules/engine.py)), boundary validation ([validator.py](backend/app/rules/validator.py)), and 50,000-row backtesting ([runner.py](backend/app/backtest/runner.py)) use pure Python with zero LLM calls.
3. **Mandatory Provenance**: Every rule must carry a `circular_id` and `para`, linked to PDF bounding boxes ([parser.py](backend/app/ingest/parser.py)).
4. **Human Approval Gate**: The main LangGraph workflow ([workflow.py](backend/app/graph/workflow.py)) pauses via `interrupt` with a SQLite checkpointer; only an explicit human `approve` resume with a `reviewer_id` writes `APPROVED` to `rule_versions` and the append-only `audit_log`.
5. **Prompt-Injection Defense**: Circular text is treated strictly as untrusted data and scanned for instruction-like text at intake ([generate_injection_pdf.py](backend/app/ingest/generate_injection_pdf.py)).

## Documentation

- System architecture & sequence flow: [docs/architecture.md](docs/architecture.md)
- Synthetic transaction dataset details: [data/transactions/README.md](data/transactions/README.md)
