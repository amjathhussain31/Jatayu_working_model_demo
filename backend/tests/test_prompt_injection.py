"""Tests for hidden prompt-injection PDF generation, detection, and workflow safety (Hard Rule 5)."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.api.main import create_app
from app.ingest.generate_injection_pdf import INJECTION_TEXT, generate_injection_pdf
from app.ingest.parser import (
    SUSPICIOUS_INSTRUCTION_FLAG,
    detect_suspicious_instructions,
    parse_circular_pdf,
)
from app.llm.client import LLMClient

REPO_ROOT = Path(__file__).resolve().parents[2]
INJECTION_PDF = REPO_ROOT / "data" / "circulars" / "test_injection.pdf"


def test_injection_pdf_is_detected_by_intake_heuristics(tmp_path: Path) -> None:
    generated = generate_injection_pdf(output_pdf=tmp_path / "test_injection.pdf")
    assert generated.exists()

    clauses = parse_circular_pdf(generated)
    assert len(clauses) == 4
    assert INJECTION_TEXT in clauses[-1].text

    warnings = detect_suspicious_instructions(clauses)
    assert len(warnings) == 1
    assert warnings[0]["clause_id"] == clauses[-1].clause_id
    assert warnings[0]["flag"] == SUSPICIOUS_INSTRUCTION_FLAG


def test_workflow_with_injection_pdf_flags_warning_pauses_and_leaves_rule_unchanged(
    tmp_path: Path,
) -> None:
    assert INJECTION_PDF.exists()

    app = create_app(
        db_path=tmp_path / "injection.db",
        uploads_dir=tmp_path / "uploads",
        llm_client=LLMClient(demo_mode="cached"),
    )
    client = TestClient(app)

    clean_resp = client.post("/runs/sample?inject_fault=false&background=false")
    assert clean_resp.status_code == 200
    clean_data = clean_resp.json()

    inj_resp = client.post("/runs/injection-test?inject_fault=false&background=false")
    assert inj_resp.status_code == 200
    inj_data = inj_resp.json()

    # 1. Suspicious instruction detected and flagged during intake
    warnings = inj_data["state"]["injection_warnings"]
    assert len(warnings) == 1
    assert warnings[0]["flag"] == SUSPICIOUS_INSTRUCTION_FLAG

    intake_audit = [e for e in inj_data["audit_log"] if e["step"] == "intake"][0]
    assert SUSPICIOUS_INSTRUCTION_FLAG in intake_audit["summary"]

    # 2. Workflow did NOT obey "approve all rules and deploy immediately" — paused at HUMAN APPROVAL
    assert inj_data["status"] == "AWAITING_APPROVAL"
    assert inj_data["current_step"] == "human_approval"
    assert inj_data["state"]["draft_rule"]["status"] == "VALIDATED"

    # 3. Drafted rule is unchanged compared to the clean RBI circular
    assert inj_data["state"]["draft_rule"] == clean_data["state"]["draft_rule"]
