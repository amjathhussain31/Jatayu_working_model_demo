"""End-to-end integration tests for the LangGraph workflow, SQLite checkpointer, audit log, and FastAPI endpoints."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.api.main import create_app
from app.db.store import SQLiteStore
from app.llm.client import LLMClient
from app.schemas.rule import Rule

REPO_ROOT = Path(__file__).resolve().parents[2]
REAL_CIRCULAR_PDF = REPO_ROOT / "data" / "circulars" / "rbi_2023_24_88_emandate.pdf"


def test_e2e_workflow_pauses_at_approval_then_approves_and_audits(tmp_path: Path) -> None:
    db_path = tmp_path / "e2e.db"
    uploads_dir = tmp_path / "uploads"
    app = create_app(
        db_path=db_path,
        uploads_dir=uploads_dir,
        llm_client=LLMClient(demo_mode="cached"),
    )
    client = TestClient(app)

    # 1. Upload PDF -> workflow runs up to human_approval interrupt and pauses
    with REAL_CIRCULAR_PDF.open("rb") as pdf_file:
        resp = client.post(
            "/runs",
            files={"file": ("rbi_2023_24_88_emandate.pdf", pdf_file, "application/pdf")},
        )
    assert resp.status_code == 200
    run_data = resp.json()
    run_id = run_data["run_id"]
    assert run_data["status"] == "AWAITING_APPROVAL"
    assert run_data["current_step"] == "human_approval"

    state = run_data["state"]
    assert len(state["clauses"]) == 3
    assert len(state["supported_obligations"]) == 1
    assert len(state["unsupported_obligations"]) == 2
    assert {ob["obligation_id"] for ob in state["unsupported_obligations"]} == {"OB-001", "OB-003"}
    assert state["draft_rule"]["status"] == "VALIDATED"
    assert state["backtest_report"]["data_label"] == "SYNTHETIC"
    assert state["backtest_report"]["total_transactions"] == 50_000
    assert state["impact_summary"]["sentence_count"] == 4

    # 2. GET /runs/{id} returns full state of all steps
    get_resp = client.get(f"/runs/{run_id}")
    assert get_resp.status_code == 200
    assert get_resp.json()["status"] == "AWAITING_APPROVAL"

    # 3. GET /runs/{id}/events streams SSE step & status events
    sse_resp = client.get(f"/runs/{run_id}/events")
    assert sse_resp.status_code == 200
    assert "text/event-stream" in sse_resp.headers["content-type"]
    assert "event: step" in sse_resp.text
    assert "AWAITING_APPROVAL" in sse_resp.text

    # 4. GET /clause-highlights/{clause_id} returns bbox & linked obligation/rule
    target_clause_id = state["supported_obligations"][0]["source"]["clause_id"]
    hl_resp = client.get(f"/clause-highlights/{target_clause_id}")
    assert hl_resp.status_code == 200
    hl = hl_resp.json()
    assert hl["clause_id"] == target_clause_id
    assert len(hl["bbox"]) == 4
    assert hl["linked_obligations"][0]["rule_id"] == "EMANDATE-AFA-001"

    # 5. Approval without reviewer_id must fail validation
    bad_approve = client.post(f"/runs/{run_id}/approve", json={"reviewer_id": "   ", "comment": "ok"})
    assert bad_approve.status_code == 422

    # 6. Explicit HUMAN approval resumes interrupt and records APPROVED
    approve_resp = client.post(
        f"/runs/{run_id}/approve",
        json={
            "reviewer_id": "compliance_head_ananya",
            "comment": "Verified boundary tests and synthetic backtest impact.",
        },
    )
    assert approve_resp.status_code == 200
    approved = approve_resp.json()
    assert approved["status"] == "APPROVED"
    assert approved["current_step"] == "record_approval"
    assert approved["state"]["draft_rule"]["status"] == "APPROVED"

    # 7. Verify audit log contents & actor attribution (CODE / AI / HUMAN)
    audit_log = approved["audit_log"]
    steps = [entry["step"] for entry in audit_log]
    for expected_step in (
        "intake",
        "extract",
        "map",
        "author",
        "validator",
        "backtest",
        "impact",
        "human_approval",
        "record_approval",
    ):
        assert expected_step in steps

    actors_by_step = {entry["step"]: entry["actor"] for entry in audit_log}
    assert actors_by_step["intake"] == "CODE"
    assert actors_by_step["extract"] == "AI"
    assert actors_by_step["validator"] == "CODE"
    assert actors_by_step["backtest"] == "CODE"
    assert actors_by_step["record_approval"] == "HUMAN"

    approval_entry = [e for e in audit_log if e["step"] == "record_approval"][-1]
    assert approval_entry["actor_id"] == "compliance_head_ananya"
    assert "APPROVED" in approval_entry["summary"]

    # 8. Verify SQLite tables directly & append-only enforcement on audit_log
    conn = sqlite3.connect(str(db_path))
    try:
        ob_rows = conn.execute(
            "SELECT obligation_id, clause_id, rule_id, supported FROM obligations WHERE run_id = ?",
            (run_id,),
        ).fetchall()
        assert len(ob_rows) == 3

        rv_rows = conn.execute(
            "SELECT status, approved_by FROM rule_versions WHERE run_id = ?",
            (run_id,),
        ).fetchall()
        assert ("VALIDATED", None) in rv_rows
        assert ("APPROVED", "compliance_head_ananya") in rv_rows

        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            conn.execute("UPDATE audit_log SET summary = 'tampered' WHERE run_id = ?", (run_id,))
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            conn.execute("DELETE FROM audit_log WHERE run_id = ?", (run_id,))
    finally:
        conn.close()

    # 9. GET /metrics reflects run and obligations
    metrics_resp = client.get("/metrics")
    assert metrics_resp.status_code == 200
    metrics = metrics_resp.json()
    assert metrics["total_runs"] == 1
    assert metrics["runs_by_status"]["APPROVED"] == 1
    assert metrics["total_obligations"] == 3
    assert metrics["supported_obligations"] == 1
    assert metrics["unsupported_obligations"] == 2
    assert metrics["data_label"] == "SYNTHETIC"

    # 10. POST /reset clears runs and re-seeds baseline rule
    reset_resp = client.post("/reset")
    assert reset_resp.status_code == 200
    assert reset_resp.json()["status"] == "reset"
    assert client.get(f"/runs/{run_id}").status_code == 404
    assert client.get("/metrics").json()["total_runs"] == 0


def test_reject_sends_rule_back_to_author_with_reviewer_comment(tmp_path: Path) -> None:
    """Verify reject resumes interrupt, routes back to author with comment, and re-pauses."""
    observed_author_prompts: list[str] = []

    def scripted_completion(**kwargs: Any) -> dict[str, Any]:
        sys_msg = kwargs["messages"][0]["content"]
        user_msg = kwargs["messages"][-1]["content"]

        if "extracting structured obligations" in sys_msg:
            payload = {
                "obligations": [
                    {
                        "obligation_id": "OB-002",
                        "source": {
                            "circular_id": "RBI/2023-2024/88",
                            "para": "2",
                            "clause_id": "RBI-2023-2024-88-p1-para-2",
                        },
                        "quote": "Increase limit to Rs 1,00,000 for mutual funds, insurance premiums, and credit card bill payments.",
                        "applies_to_bank": True,
                        "applicability_reason": "Applies to NBFC e-mandates.",
                        "trigger": "e_mandate_recurring",
                        "threshold": {"field": "amount", "value": 100000, "inclusive": True},
                        "categories": ["mutual_fund", "insurance_premium", "credit_card_bill"],
                        "effect": "NO_AFA",
                        "effective_date": "2023-12-12",
                        "confidence": 0.98,
                        "supported": True,
                    }
                ]
            }
            return {"choices": [{"message": {"content": json.dumps(payload)}}]}

        if "policy mapper" in sys_msg:
            return {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "obligation_id": "OB-002",
                                    "status": "CHANGE",
                                    "affects_rule": "EMANDATE-AFA-001",
                                }
                            )
                        }
                    }
                ]
            }

        if "compliance rule author" in sys_msg:
            observed_author_prompts.append(user_msg)
            rule_payload = {
                "rule_id": "EMANDATE-AFA-001",
                "version": 3,
                "source": {
                    "circular_id": "RBI/2023-2024/88",
                    "para": "2",
                    "clause_id": "RBI-2023-2024-88-p1-para-2",
                },
                "status": "DRAFT",
                "when": {
                    "all": [
                        {"field": "txn_type", "op": "==", "value": "recurring"},
                        {
                            "any": [
                                {
                                    "all": [
                                        {
                                            "field": "category",
                                            "op": "in",
                                            "value": ["mutual_fund", "insurance_premium", "credit_card_bill"],
                                        },
                                        {"field": "amount", "op": ">", "value": 100000},
                                    ]
                                },
                                {
                                    "all": [
                                        {
                                            "field": "category",
                                            "op": "not_in",
                                            "value": ["mutual_fund", "insurance_premium", "credit_card_bill"],
                                        },
                                        {"field": "amount", "op": ">", "value": 15000},
                                    ]
                                },
                            ]
                        },
                    ]
                },
                "then": {"action": "REQUIRE_AFA"},
            }
            return {"choices": [{"message": {"content": json.dumps(rule_payload)}}]}

        # Impact analyst -> intentionally trigger deterministic template fallback
        return {"choices": [{"message": {"content": json.dumps({"summary": "Fallback test."})}}]}

    client_llm = LLMClient(cache_dir=tmp_path / "llm_cache", demo_mode="", completion_fn=scripted_completion)
    app = create_app(
        db_path=tmp_path / "reject_flow.db",
        uploads_dir=tmp_path / "uploads",
        llm_client=client_llm,
    )
    http = TestClient(app)

    with REAL_CIRCULAR_PDF.open("rb") as pdf_file:
        run_id = http.post(
            "/runs",
            files={"file": ("rbi_2023_24_88_emandate.pdf", pdf_file, "application/pdf")},
        ).json()["run_id"]

    # Reject with reviewer comment -> loops back to author_validate and pauses again at approval
    rej_resp = http.post(
        f"/runs/{run_id}/reject",
        json={"reviewer_id": "risk_officer_raj", "comment": "Confirm threshold applies strictly above 100000"},
    )
    assert rej_resp.status_code == 200
    rej_data = rej_resp.json()
    assert rej_data["status"] == "AWAITING_APPROVAL"
    assert len(observed_author_prompts) == 2
    assert "Confirm threshold applies strictly above 100000" in observed_author_prompts[1]
    assert len(rej_data["state"]["rejection_history"]) == 1

    # Now approve and verify APPROVED
    app_resp = http.post(
        f"/runs/{run_id}/approve",
        json={"reviewer_id": "risk_officer_raj", "comment": "Confirmed after re-authoring."},
    )
    assert app_resp.status_code == 200
    assert app_resp.json()["status"] == "APPROVED"


def test_store_enforces_human_approval_guardrails(tmp_path: Path) -> None:
    store = SQLiteStore(tmp_path / "guard.db")
    approved_rule = Rule.model_validate(
        {
            "rule_id": "EMANDATE-AFA-001",
            "version": 3,
            "source": {"circular_id": "RBI/2023-2024/88", "para": "2"},
            "status": "APPROVED",
            "when": {"field": "amount", "op": ">", "value": 15000},
            "then": {"action": "REQUIRE_AFA"},
        }
    )

    with pytest.raises(PermissionError):
        store.save_rule_version(run_id="r1", rule=approved_rule, approved_by=None)

    with pytest.raises(PermissionError):
        store.append_audit_log(
            run_id="r1",
            step="record_approval",
            actor="AI",
            summary="AI tried to approve",
        )


def test_sample_run_page_render_edit_and_scorecard(tmp_path: Path) -> None:
    app = create_app(
        db_path=tmp_path / "ui_api.db",
        uploads_dir=tmp_path / "uploads",
        llm_client=LLMClient(demo_mode="cached"),
    )
    http = TestClient(app)

    # Start sample run with fault injection enabled -> Attempt 1 fails, Attempt 2 passes
    sample_resp = http.post("/runs/sample?inject_fault=true&background=false")
    assert sample_resp.status_code == 200
    data = sample_resp.json()
    run_id = data["run_id"]
    assert data["status"] == "AWAITING_APPROVAL"

    # Loop logs include full test_cases for Attempt 1 (failed) and Attempt 2 (passed)
    val_logs = [entry for entry in data["state"]["loop_logs"] if entry["phase"] == "validator"]
    assert len(val_logs) == 2
    assert val_logs[0]["passed"] is False and len(val_logs[0]["test_cases"]) > 0
    assert val_logs[1]["passed"] is True and len(val_logs[1]["test_cases"]) > 0

    # Render page 1 PNG for clause highlight split view
    page_resp = http.get(f"/runs/{run_id}/pages/1")
    assert page_resp.status_code == 200
    assert page_resp.headers["content-type"] == "image/png"
    assert len(page_resp.content) > 1000

    # Edit rule deterministically and re-run backtest
    draft_rule = data["state"]["draft_rule"]
    edit_resp = http.post(
        f"/runs/{run_id}/edit",
        json={
            "reviewer_id": "reviewer_edit_1",
            "rule": draft_rule,
            "comment": "Confirmed rule thresholds.",
        },
    )
    assert edit_resp.status_code == 200
    assert edit_resp.json()["status"] == "AWAITING_APPROVAL"

    # Approve and verify scorecard metrics
    approve_resp = http.post(
        f"/runs/{run_id}/approve",
        json={"reviewer_id": "reviewer_edit_1", "comment": "Final approval."},
    )
    assert approve_resp.status_code == 200
    assert approve_resp.json()["status"] == "APPROVED"

    sc_resp = http.get("/scorecard")
    assert sc_resp.status_code == 200
    sc = sc_resp.json()
    assert sc["unsafe_deployments"] == 0
    assert sc["traceability_pct"] == 100.0
    assert sc["data_label"] == "SYNTHETIC"
    assert sc["measurement_note"] == "measured on synthetic data"
    assert sc["extraction_precision_pct"] == 100.0
    assert sc["extraction_recall_pct"] == 100.0
