"""Tests for deterministic rule validator, boundary matrix, INJECT_FAULT, and LangGraph loop."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from app.agents.extractor import extract_obligations, load_bank_profile
from app.agents.policy_mapper import load_existing_rules
from app.agents.rule_author import author_rule
from app.graph.author_validate_loop import run_author_validate_loop
from app.ingest.parser import parse_circular_pdf
from app.llm.client import LLMClient
from app.rules.validator import validate_rule
from app.schemas.obligation import Obligation
from app.schemas.rule import Rule

REPO_ROOT = Path(__file__).resolve().parents[2]
EXISTING_RULES_PATH = REPO_ROOT / "data" / "rules" / "existing_rules.json"
REAL_CIRCULAR_PDF = REPO_ROOT / "data" / "circulars" / "rbi_2023_24_88_emandate.pdf"
BANK_PROFILE_PATH = REPO_ROOT / "data" / "bank_profile.json"


def _sample_obligation() -> Obligation:
    return Obligation.model_validate(
        {
            "obligation_id": "OB-002",
            "source": {
                "circular_id": "RBI/2023-2024/88",
                "para": "2",
                "clause_id": "RBI-2023-2024-88-p1-para-2",
            },
            "quote": "Increase limit from Rs 15,000 to Rs 1,00,000 for mutual funds, insurance premiums, and credit card bill payments.",
            "applies_to_bank": True,
            "applicability_reason": "NBFC offering e-mandates and mutual fund distribution.",
            "trigger": "e_mandate_recurring",
            "threshold": {"field": "amount", "value": 100000, "inclusive": True},
            "categories": ["mutual_fund", "insurance_premium", "credit_card_bill"],
            "effect": "NO_AFA",
            "effective_date": "2023-12-12",
            "confidence": 0.98,
            "supported": True,
        }
    )


def _valid_v3_rule_dict() -> dict[str, Any]:
    return {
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


def test_rule_without_source_fails_validation() -> None:
    raw = _valid_v3_rule_dict()
    del raw["source"]
    result = validate_rule(raw)
    assert result.passed is False
    assert any(not c.passed and c.name == "source_present" for c in result.checks)
    assert any("source" in err.lower() for err in result.errors)


def test_rule_with_non_whitelisted_field_and_contradictions_fails() -> None:
    bad_field = _valid_v3_rule_dict()
    bad_field["when"] = {"field": "customer_age", "op": ">", "value": 18}
    res_field = validate_rule(bad_field)
    assert res_field.passed is False

    contradictory = _valid_v3_rule_dict()
    contradictory["when"] = {
        "all": [
            {"field": "amount", "op": ">", "value": 100000},
            {"field": "amount", "op": "<=", "value": 15000},
        ]
    }
    res_contra = validate_rule(contradictory)
    assert res_contra.passed is False
    assert any(not c.passed and c.name == "no_contradictions" for c in res_contra.checks)


def test_boundary_matrix_passes_valid_rule_and_catches_faults() -> None:
    ob = _sample_obligation()
    baseline = load_existing_rules(EXISTING_RULES_PATH)[0]

    # Valid rule passes full boundary matrix
    valid_rule = Rule.model_validate(_valid_v3_rule_dict())
    res_ok = validate_rule(valid_rule, obligation=ob, existing_rule=baseline)
    assert res_ok.passed is True
    assert res_ok.failing_cases == []

    # Fault A: applies 1,00,000 limit to all categories -> fails on unlisted category
    fault_all_cats = Rule.model_validate(
        {
            **_valid_v3_rule_dict(),
            "when": {
                "all": [
                    {"field": "txn_type", "op": "==", "value": "recurring"},
                    {"field": "amount", "op": ">", "value": 100000},
                ]
            },
        }
    )
    res_all_cats = validate_rule(fault_all_cats, obligation=ob, existing_rule=baseline)
    assert res_all_cats.passed is False
    assert len(res_all_cats.failing_cases) > 0
    unlisted_failures = [fc for fc in res_all_cats.failing_cases if fc.inputs["category"] == "utility"]
    assert len(unlisted_failures) > 0
    assert unlisted_failures[0].expected == "REQUIRE_AFA"
    assert unlisted_failures[0].got == "NO_AFA"

    # Fault B: uses >= 100000 at boundary -> fails at amount == 100000 for listed categories
    fault_gte = Rule.model_validate(
        {
            **_valid_v3_rule_dict(),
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
                                    {"field": "amount", "op": ">=", "value": 100000},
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
        }
    )
    res_gte = validate_rule(fault_gte, obligation=ob, existing_rule=baseline)
    assert res_gte.passed is False
    at_100k = [fc for fc in res_gte.failing_cases if fc.inputs["amount"] == 100000]
    assert len(at_100k) == 3
    assert all(fc.expected == "NO_AFA" and fc.got == "REQUIRE_AFA" for fc in at_100k)


def test_author_validate_loop_with_inject_fault_fails_first_passes_second(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("INJECT_FAULT", "true")
    ob = _sample_obligation()
    baseline = load_existing_rules(EXISTING_RULES_PATH)[0]
    valid_json = json.dumps(_valid_v3_rule_dict())

    seen_prompts: list[str] = []

    def fake_completion(**kwargs: Any) -> dict[str, Any]:
        seen_prompts.append(kwargs["messages"][-1]["content"])
        return {"choices": [{"message": {"content": valid_json}}]}

    client = LLMClient(cache_dir=tmp_path, demo_mode="", completion_fn=fake_completion)
    final_state = run_author_validate_loop(ob, baseline, llm_client=client)

    assert final_state["iteration"] == 2
    assert final_state["status"] == "VALIDATED"
    assert final_state["draft_rule"] is not None
    assert final_state["draft_rule"].status == "VALIDATED"
    assert final_state["validation_result"] is not None
    assert final_state["validation_result"].passed is True

    # Verify iteration logs capture attempt 1 failure (with fault) and attempt 2 pass
    logs = final_state["logs"]
    assert len(logs) == 4
    assert logs[0]["phase"] == "author" and logs[0]["iteration"] == 1 and logs[0]["fault_injected"] is True
    assert logs[1]["phase"] == "validator" and logs[1]["iteration"] == 1 and logs[1]["passed"] is False
    assert len(logs[1]["failing_cases"]) > 0
    assert logs[2]["phase"] == "author" and logs[2]["iteration"] == 2 and logs[2]["fault_injected"] is False
    assert logs[3]["phase"] == "validator" and logs[3]["iteration"] == 2 and logs[3]["passed"] is True

    # Second prompt to author must include exact failure feedback from attempt 1
    assert "Boundary test failed" in seen_prompts[1]


def test_author_validate_loop_stops_after_max_three_iterations(tmp_path: Path) -> None:
    ob = _sample_obligation()
    baseline = load_existing_rules(EXISTING_RULES_PATH)[0]

    always_wrong = json.dumps(
        {
            **_valid_v3_rule_dict(),
            "when": {
                "all": [
                    {"field": "txn_type", "op": "==", "value": "recurring"},
                    {"field": "amount", "op": ">", "value": 100000},
                ]
            },
        }
    )

    def fake_completion(**_: Any) -> dict[str, Any]:
        return {"choices": [{"message": {"content": always_wrong}}]}

    client = LLMClient(cache_dir=tmp_path, demo_mode="", completion_fn=fake_completion)
    final_state = run_author_validate_loop(
        ob,
        baseline,
        max_iterations=3,
        inject_fault=False,
        llm_client=client,
    )

    assert final_state["iteration"] == 3
    assert final_state["status"] == "FAILED"
    assert final_state["draft_rule"] is not None
    assert final_state["draft_rule"].status == "DRAFT"
    assert len(final_state["logs"]) == 6


def test_author_validate_loop_cached_demo_mode_with_inject_fault() -> None:
    clauses = parse_circular_pdf(REAL_CIRCULAR_PDF)
    profile = load_bank_profile(BANK_PROFILE_PATH)
    obligations = extract_obligations(clauses, profile, llm_client=LLMClient(demo_mode="cached"))
    ob2 = next(o for o in obligations if o.obligation_id == "OB-002")
    baseline = load_existing_rules(EXISTING_RULES_PATH)[0]

    final_state = run_author_validate_loop(
        ob2,
        baseline,
        inject_fault=True,
        llm_client=LLMClient(demo_mode="cached"),
    )
    assert final_state["iteration"] == 2
    assert final_state["status"] == "VALIDATED"
    assert final_state["draft_rule"] is not None
    assert final_state["draft_rule"].status == "VALIDATED"
