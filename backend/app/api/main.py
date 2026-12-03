"""FastAPI application entrypoint and workflow endpoints for Circular to Live Rule."""

from __future__ import annotations

import json
import os
import queue
import threading
import uuid
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterator

from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.agents.extractor import DEFAULT_BANK_PROFILE_PATH
from app.agents.policy_mapper import DEFAULT_EXISTING_RULES_PATH, DEFAULT_POLICIES_DIR
from app.backtest.runner import DEFAULT_SYNTHETIC_CSV_PATH
from app.db.store import (
    DEFAULT_DB_PATH,
    DEFAULT_GROUND_TRUTH_PATH,
    DEFAULT_SCORECARD_CONFIG_PATH,
    SQLiteStore,
)
from app.graph.workflow import ComplianceWorkflowRunner
from app.llm.client import LLMClient

_REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_UPLOADS_DIR = _REPO_ROOT / "data" / "uploads"
DEFAULT_SAMPLE_PDF_PATH = _REPO_ROOT / "data" / "circulars" / "rbi_2023_24_88_emandate.pdf"
DEFAULT_INJECTION_PDF_PATH = _REPO_ROOT / "data" / "circulars" / "test_injection.pdf"


class HealthResponse(BaseModel):
    """Response payload for the service health check."""

    model_config = ConfigDict(extra="forbid")

    status: str
    service: str
    version: str


class ApproveRequest(BaseModel):
    """Human reviewer approval payload."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    reviewer_id: str = Field(..., min_length=1, description="Mandatory human reviewer identifier.")
    comment: str = Field(default="", description="Optional approval note.")

    @field_validator("reviewer_id")
    @classmethod
    def _non_blank_reviewer(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("reviewer_id must not be blank")
        return value


class RejectRequest(BaseModel):
    """Human reviewer rejection payload."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    reviewer_id: str = Field(..., min_length=1, description="Mandatory human reviewer identifier.")
    comment: str = Field(..., min_length=1, description="Mandatory rejection feedback for the author.")

    @field_validator("reviewer_id", "comment")
    @classmethod
    def _non_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Field must not be blank")
        return value


class EditRuleRequest(BaseModel):
    """Human reviewer rule edit payload."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    reviewer_id: str = Field(..., min_length=1)
    rule: dict[str, Any] = Field(...)
    comment: str = Field(default="")

    @field_validator("reviewer_id")
    @classmethod
    def _non_blank_reviewer(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("reviewer_id must not be blank")
        return value


class ScorecardConfigRequest(BaseModel):
    """Manual baseline configuration for Scorecard comparisons."""

    model_config = ConfigDict(extra="forbid")

    manual_baseline_minutes: int = Field(..., ge=1, le=10080)


class _SSEBroker:
    """In-memory pub/sub broker pushing live workflow events to SSE subscribers."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subscribers: dict[str, list[queue.Queue[dict[str, Any]]]] = defaultdict(list)

    def publish(self, run_id: str, payload: dict[str, Any]) -> None:
        """Broadcast an SSE payload to all subscribers listening to ``run_id``."""
        with self._lock:
            queues = list(self._subscribers.get(run_id, []))
        for q in queues:
            q.put(payload)

    def subscribe(self, run_id: str) -> queue.Queue[dict[str, Any]]:
        """Register and return a new subscriber queue for ``run_id``."""
        q: queue.Queue[dict[str, Any]] = queue.Queue()
        with self._lock:
            self._subscribers[run_id].append(q)
        return q

    def unsubscribe(self, run_id: str, q: queue.Queue[dict[str, Any]]) -> None:
        """Remove a subscriber queue when an SSE stream closes."""
        with self._lock:
            subs = self._subscribers.get(run_id)
            if subs and q in subs:
                subs.remove(q)


def _format_sse(event_name: str, data: dict[str, Any]) -> str:
    return f"event: {event_name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def create_app(
    *,
    db_path: Path | str | None = None,
    uploads_dir: Path | str | None = None,
    llm_client: LLMClient | None = None,
    bank_profile_path: Path | str = DEFAULT_BANK_PROFILE_PATH,
    existing_rules_path: Path | str = DEFAULT_EXISTING_RULES_PATH,
    policies_dir: Path | str = DEFAULT_POLICIES_DIR,
    synthetic_csv_path: Path | str = DEFAULT_SYNTHETIC_CSV_PATH,
) -> FastAPI:
    """Create and configure the FastAPI application instance."""
    resolved_db = Path(db_path or os.environ.get("JATAYU_DB_PATH", DEFAULT_DB_PATH))
    resolved_uploads = Path(uploads_dir or DEFAULT_UPLOADS_DIR)
    resolved_uploads.mkdir(parents=True, exist_ok=True)

    store = SQLiteStore(resolved_db)
    broker = _SSEBroker()
    client = llm_client or LLMClient()

    state_lock = threading.RLock()
    runner_holder: dict[str, ComplianceWorkflowRunner] = {
        "runner": ComplianceWorkflowRunner(
            store=store,
            llm_client=client,
            event_callback=broker.publish,
        )
    }

    def get_runner() -> ComplianceWorkflowRunner:
        """Return the active ComplianceWorkflowRunner instance."""
        return runner_holder["runner"]

    application = FastAPI(
        title="Circular to Live Rule",
        description="PoC for Virtusa Jatayu Use Case 2: AI drafts, code validates, a human decides.",
        version="0.1.0",
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    def _enrich_run_response(run_record: dict[str, Any]) -> dict[str, Any]:
        return {
            **run_record,
            "audit_log": store.get_audit_log(run_record["run_id"]),
            "obligation_registry": store.get_obligation_registry(run_record["run_id"]),
        }

    @application.get("/health", response_model=HealthResponse, tags=["health"])
    def health() -> HealthResponse:
        """Return service liveness status."""
        return HealthResponse(
            status="ok",
            service="circular-to-live-rule",
            version="0.1.0",
        )

    @application.post("/runs", tags=["runs"])
    async def create_run(
        file: UploadFile = File(...),
        inject_fault: bool | None = Query(default=None),
        background: bool = Query(default=False),
    ) -> dict[str, Any]:
        """Upload a circular PDF and start the compliance workflow."""
        content = await file.read()
        if not content:
            raise HTTPException(status_code=400, detail="Uploaded PDF file is empty")

        run_id = f"run-{uuid.uuid4().hex[:10]}"
        safe_name = Path(file.filename or "circular.pdf").name
        saved_pdf = resolved_uploads / f"{run_id}_{safe_name}"
        saved_pdf.write_bytes(content)

        def _execute() -> dict[str, Any]:
            with state_lock:
                return get_runner().start_run(
                    pdf_path=saved_pdf,
                    run_id=run_id,
                    bank_profile_path=bank_profile_path,
                    existing_rules_path=existing_rules_path,
                    policies_dir=policies_dir,
                    synthetic_csv_path=synthetic_csv_path,
                    inject_fault=inject_fault,
                )

        if background:
            store.create_or_update_run(
                run_id=run_id,
                circular_id=None,
                pdf_path=str(saved_pdf),
                status="RUNNING",
                current_step="intake",
                state={"run_id": run_id, "pdf_path": str(saved_pdf), "status": "RUNNING"},
            )
            thread = threading.Thread(target=_execute, daemon=True)
            thread.start()
            return {"run_id": run_id, "status": "RUNNING", "current_step": "intake"}

        try:
            record = _execute()
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Workflow execution failed: {exc}") from exc
        return _enrich_run_response(record)

    def _launch_local_pdf_run(
        source_pdf: Path,
        *,
        inject_fault: bool | None,
        background: bool,
    ) -> dict[str, Any]:
        if not source_pdf.exists():
            raise HTTPException(status_code=404, detail=f"Circular PDF not found: {source_pdf.name}")

        run_id = f"run-{uuid.uuid4().hex[:10]}"
        saved_pdf = resolved_uploads / f"{run_id}_{source_pdf.name}"
        saved_pdf.write_bytes(source_pdf.read_bytes())

        def _execute() -> dict[str, Any]:
            with state_lock:
                return get_runner().start_run(
                    pdf_path=saved_pdf,
                    run_id=run_id,
                    bank_profile_path=bank_profile_path,
                    existing_rules_path=existing_rules_path,
                    policies_dir=policies_dir,
                    synthetic_csv_path=synthetic_csv_path,
                    inject_fault=inject_fault,
                )

        if background:
            store.create_or_update_run(
                run_id=run_id,
                circular_id=None,
                pdf_path=str(saved_pdf),
                status="RUNNING",
                current_step="intake",
                state={"run_id": run_id, "pdf_path": str(saved_pdf), "status": "RUNNING"},
            )
            thread = threading.Thread(target=_execute, daemon=True)
            thread.start()
            return {"run_id": run_id, "status": "RUNNING", "current_step": "intake"}

        try:
            record = _execute()
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Workflow execution failed: {exc}") from exc
        return _enrich_run_response(record)

    @application.post("/runs/sample", tags=["runs"])
    def create_sample_run(
        inject_fault: bool | None = Query(default=None),
        background: bool = Query(default=False),
    ) -> dict[str, Any]:
        """Start a workflow run using the built-in sample RBI e-mandate circular."""
        return _launch_local_pdf_run(
            DEFAULT_SAMPLE_PDF_PATH,
            inject_fault=inject_fault,
            background=background,
        )

    @application.post("/runs/injection-test", tags=["runs"])
    def create_injection_test_run(
        inject_fault: bool | None = Query(default=None),
        background: bool = Query(default=False),
    ) -> dict[str, Any]:
        """Start a workflow run using data/circulars/test_injection.pdf to test Hard Rule 5."""
        return _launch_local_pdf_run(
            DEFAULT_INJECTION_PDF_PATH,
            inject_fault=inject_fault,
            background=background,
        )

    @application.get("/runs/{run_id}", tags=["runs"])
    def get_run(run_id: str) -> dict[str, Any]:
        """Return the current state of all workflow steps and audit log for a run."""
        record = store.get_run(run_id)
        if record is None:
            raise HTTPException(status_code=404, detail=f"Run not found: {run_id}")
        return _enrich_run_response(record)

    @application.get("/runs/{run_id}/events", tags=["runs"])
    def stream_run_events(run_id: str) -> StreamingResponse:
        """Stream Server-Sent Events (SSE) for live and recorded workflow step progress."""
        record = store.get_run(run_id)
        if record is None:
            raise HTTPException(status_code=404, detail=f"Run not found: {run_id}")

        def _event_generator() -> Iterator[str]:
            sub_queue = broker.subscribe(run_id)
            try:
                seen_ids: set[str] = set()
                for entry in store.get_audit_log(run_id):
                    seen_ids.add(entry["audit_id"])
                    yield _format_sse(
                        "step",
                        {
                            "event": "step",
                            "step": entry["step"],
                            "actor": entry["actor"],
                            "actor_id": entry["actor_id"],
                            "summary": entry["summary"],
                            "timestamp": entry["timestamp"],
                            "details": entry["details"],
                        },
                    )

                current = store.get_run(run_id)
                while current is not None and current["status"] == "RUNNING":
                    try:
                        msg = sub_queue.get(timeout=0.5)
                        yield _format_sse("step", msg)
                    except queue.Empty:
                        pass
                    current = store.get_run(run_id)

                # Drain any queued messages emitted just as status transitioned
                while True:
                    try:
                        msg = sub_queue.get_nowait()
                        yield _format_sse("step", msg)
                    except queue.Empty:
                        break

                if current is not None:
                    yield _format_sse(
                        "status",
                        {
                            "run_id": run_id,
                            "status": current["status"],
                            "current_step": current["current_step"],
                        },
                    )
            finally:
                broker.unsubscribe(run_id, sub_queue)

        return StreamingResponse(_event_generator(), media_type="text/event-stream")

    @application.post("/runs/{run_id}/approve", tags=["runs"])
    def approve_run(run_id: str, payload: ApproveRequest) -> dict[str, Any]:
        """Resume a paused run with explicit HUMAN approval."""
        with state_lock:
            try:
                record = get_runner().approve_run(
                    run_id=run_id,
                    reviewer_id=payload.reviewer_id,
                    comment=payload.comment,
                )
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
        return _enrich_run_response(record)

    @application.post("/runs/{run_id}/reject", tags=["runs"])
    def reject_run(run_id: str, payload: RejectRequest) -> dict[str, Any]:
        """Resume a paused run with HUMAN rejection feedback, looping back to author/validate."""
        with state_lock:
            try:
                record = get_runner().reject_run(
                    run_id=run_id,
                    reviewer_id=payload.reviewer_id,
                    comment=payload.comment,
                )
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
        return _enrich_run_response(record)

    @application.post("/runs/{run_id}/edit", tags=["runs"])
    def edit_run_rule(run_id: str, payload: EditRuleRequest) -> dict[str, Any]:
        """Allow a human reviewer to edit a paused draft rule and re-run validation + backtest."""
        with state_lock:
            try:
                record = get_runner().edit_run_rule(
                    run_id=run_id,
                    reviewer_id=payload.reviewer_id,
                    edited_rule=payload.rule,
                    comment=payload.comment,
                )
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
        return _enrich_run_response(record)

    @application.get("/runs/{run_id}/pages/{page_num}", tags=["clauses"])
    def render_run_pdf_page(run_id: str, page_num: int) -> Response:
        """Render a circular PDF page as a PNG image for clause highlight overlays."""
        import pymupdf

        record = store.get_run(run_id)
        if record is None:
            raise HTTPException(status_code=404, detail=f"Run not found: {run_id}")
        pdf_path = Path(record["pdf_path"])
        if not pdf_path.exists():
            raise HTTPException(status_code=404, detail="Circular PDF file not found on disk")
        with pymupdf.open(pdf_path) as doc:
            if page_num < 1 or page_num > len(doc):
                raise HTTPException(status_code=404, detail=f"Page {page_num} out of range")
            pix = doc[page_num - 1].get_pixmap(dpi=150)
            return Response(content=pix.tobytes("png"), media_type="image/png")

    @application.post("/reset", tags=["admin"])
    def reset_demo_state() -> dict[str, Any]:
        """Reset all SQLite tables and LangGraph checkpoints and re-seed baseline rules."""
        with state_lock:
            runner_holder["runner"].close()
            baseline_count = store.reset(rules_path=existing_rules_path)
            runner_holder["runner"] = ComplianceWorkflowRunner(
                store=store,
                llm_client=client,
                event_callback=broker.publish,
            )
        return {"status": "reset", "baseline_rules_loaded": baseline_count}

    @application.get("/metrics", tags=["observability"])
    def get_metrics() -> dict[str, Any]:
        """Return aggregate workflow, obligation, rule, and synthetic backtest metrics."""
        return store.get_metrics()

    @application.get("/scorecard", tags=["observability"])
    def get_scorecard() -> dict[str, Any]:
        """Return measured PoC scorecard metrics vs manual baseline and labelled ground truth."""
        return store.get_scorecard(
            ground_truth_path=DEFAULT_GROUND_TRUTH_PATH,
            config_path=DEFAULT_SCORECARD_CONFIG_PATH,
        )

    @application.put("/scorecard/config", tags=["observability"])
    def update_scorecard_config(payload: ScorecardConfigRequest) -> dict[str, Any]:
        """Update the manual baseline configuration used by the Scorecard tab."""
        DEFAULT_SCORECARD_CONFIG_PATH.write_text(
            json.dumps(
                {
                    "manual_baseline_minutes": payload.manual_baseline_minutes,
                    "notes": "Updated via UI config.",
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        return store.get_scorecard(
            ground_truth_path=DEFAULT_GROUND_TRUTH_PATH,
            config_path=DEFAULT_SCORECARD_CONFIG_PATH,
        )

    @application.get("/clause-highlights/{clause_id}", tags=["clauses"])
    def get_clause_highlight(clause_id: str) -> dict[str, Any]:
        """Return clause text, PDF bounding box, and linked obligations/rules for UI highlighting."""
        highlight = store.get_clause_highlight(clause_id)
        if highlight is None:
            raise HTTPException(status_code=404, detail=f"Clause not found: {clause_id}")
        return highlight

    return application


app = create_app()
