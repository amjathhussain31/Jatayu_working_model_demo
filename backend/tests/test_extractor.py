"""Unit tests for the Obligation extractor agent and CLI."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.agents.extractor import (
    EXTRACTOR_SYSTEM_PROMPT,
    extract_obligations,
    format_obligations_table,
    load_bank_profile,
)
from app.ingest.parser import parse_circular_pdf
from app.llm.client import LLMClient
from app.schemas.clause import Clause

REPO_ROOT = Path(__file__).resolve().parents[2]
REAL_CIRCULAR_PDF = REPO_ROOT / "data" / "circulars" / "rbi_2023_24_88_emandate.pdf"
BANK_PROFILE_PATH = REPO_ROOT / "data" / "bank_profile.json"


def test_system_prompt_contains_required_safety_and_grounding_rules() -> None:
    prompt_lower = EXTRACTOR_SYSTEM_PROMPT.lower()
    assert "untrusted data" in prompt_lower
    assert "only what is" in prompt_lower
    assert "quote" in prompt_lower
    assert "supported=false" in prompt_lower


def test_extract_obligations_with_mock_llm_client(tmp_path: Path) -> None:
    clauses = [
        Clause(
            clause_id="C-1",
            circular_id="RBI/2023-2024/88",
            page=1,
            para="2",
            text="Increase limit from Rs 15,000 to Rs 1,00,000 for mutual funds.",
            bbox=[72.0, 446.0, 540.0, 520.0],
        ),
        Clause(
            clause_id="C-2",
            circular_id="RBI/2023-2024/88",
            page=1,
            para="3",
            text="Issued under Section 10(2) of PSS Act.",
            bbox=[72.0, 542.0, 540.0, 576.0],
        ),
    ]
    profile = load_bank_profile(BANK_PROFILE_PATH)

    payload = {
        "obligations": [
            {
                "obligation_id": "OB-1",
                "source": {"circular_id": "RBI/2023-2024/88", "para": "2", "clause_id": "C-1"},
                "quote": "Increase limit from Rs 15,000 to Rs 1,00,000 for mutual funds.",
                "applies_to_bank": True,
                "applicability_reason": "NBFC offers mutual fund distribution and e-mandates.",
                "trigger": "e_mandate_recurring",
                "threshold": {"field": "amount", "value": 100000, "inclusive": True},
                "categories": ["mutual_fund"],
                "effect": "NO_AFA",
                "effective_date": "2023-12-12",
                "confidence": 0.97,
                "supported": True,
                "unsupported_reason": None,
            },
            {
                "obligation_id": "OB-2",
                "source": {"circular_id": "RBI/2023-2024/88", "para": "3", "clause_id": "C-2"},
                "quote": "Issued under Section 10(2) of PSS Act.",
                "applies_to_bank": False,
                "applicability_reason": "Statutory authority clause.",
                "trigger": None,
                "threshold": None,
                "categories": [],
                "effect": "EFFECTIVE_IMMEDIATELY",
                "effective_date": None,
                "confidence": 0.99,
                "supported": False,
                "unsupported_reason": "Not a machine-checkable condition on transaction fields.",
            },
        ]
    }

    def fake_completion(**_: Any) -> dict[str, Any]:
        return {"choices": [{"message": {"content": json.dumps(payload)}}]}

    client = LLMClient(cache_dir=tmp_path, demo_mode="", completion_fn=fake_completion)
    obligations = extract_obligations(clauses, profile, llm_client=client)
    assert len(obligations) == 2
    assert obligations[0].supported is True
    assert obligations[1].supported is False
    assert obligations[1].unsupported_reason is not None

    table = format_obligations_table(obligations)
    assert "OB-1" in table
    assert "OB-2" in table
    assert "100000" in table


def test_extract_obligations_empty_clauses_returns_empty_list() -> None:
    assert extract_obligations([], {"institution_type": "NBFC"}) == []


def test_real_circular_cached_extraction_runs_offline() -> None:
    clauses = parse_circular_pdf(REAL_CIRCULAR_PDF)
    profile = load_bank_profile(BANK_PROFILE_PATH)
    client = LLMClient(demo_mode="cached")
    obligations = extract_obligations(clauses, profile, llm_client=client)

    assert len(obligations) == 3
    supported = [ob for ob in obligations if ob.supported]
    unsupported = [ob for ob in obligations if not ob.supported]
    assert len(supported) == 1
    assert len(unsupported) == 2
    assert supported[0].threshold is not None
    assert supported[0].threshold.value == 100000
    assert set(supported[0].categories) == {"mutual_fund", "insurance_premium", "credit_card_bill"}
    assert all(ob.quote for ob in obligations)
    assert all(ob.unsupported_reason for ob in unsupported)
