"""Unit tests for Pydantic v2 domain schemas."""

from __future__ import annotations

from datetime import date

import pytest
from pydantic import ValidationError

from app.schemas import (
    AuditRecord,
    BacktestReport,
    Clause,
    MappingResult,
    Obligation,
    Rule,
    SourceRef,
    ValidationCheck,
    ValidationResult,
)


def test_clause_valid_and_invalid() -> None:
    clause = Clause(
        clause_id="c-001",
        circular_id="RBI/2023-24/88",
        page=1,
        para="2",
        text="The limit for execution of e-mandates without AFA is enhanced to Rs 1,00,000.",
    )
    assert clause.page == 1
    assert clause.para == "2"

    with pytest.raises(ValidationError):
        Clause(clause_id="c-001", circular_id="RBI/2023-24/88", page=0, para="2", text="bad page")

    with pytest.raises(ValidationError):
        Clause(clause_id="c-001", circular_id="RBI/2023-24/88", page=1, para=" ", text="blank para")


def test_obligation_valid_and_confidence_bounds() -> None:
    ob = Obligation(
        obligation_id="ob-001",
        source={"circular_id": "RBI/2023-24/88", "para": "2", "clause_id": "c-001"},
        applies_to_bank=True,
        applicability_reason="Applies to all Scheduled Commercial Banks.",
        trigger="e_mandate",
        threshold={"field": "amount", "value": 100000, "inclusive": True},
        categories=["mutual_fund", "insurance", "credit_card"],
        effect="NO_AFA",
        effective_date="2023-12-08",
        confidence=0.95,
        supported=True,
    )
    assert ob.effective_date == date(2023, 12, 8)
    assert ob.threshold is not None
    assert ob.threshold.value == 100000

    with pytest.raises(ValidationError):
        Obligation(
            obligation_id="ob-002",
            source={"circular_id": "RBI/2023-24/88", "para": "2", "clause_id": "c-001"},
            applies_to_bank=True,
            effect="REQUIRE_AFA",
            confidence=1.2,
        )

    with pytest.raises(ValidationError):
        Obligation(
            obligation_id="ob-003",
            source={"circular_id": "RBI/2023-24/88", "para": "2"},  # missing clause_id
            applies_to_bank=True,
            effect="REQUIRE_AFA",
            confidence=0.8,
        )


def test_mapping_result() -> None:
    m_new = MappingResult(obligation_id="ob-001", status="NEW", affects_rule=None)
    assert m_new.status == "NEW"

    m_change = MappingResult(obligation_id="ob-002", status="CHANGE", affects_rule="emandate_afa_v1")
    assert m_change.affects_rule == "emandate_afa_v1"

    with pytest.raises(ValidationError):
        MappingResult(obligation_id="ob-003", status="INVALID")


def test_rule_dsl_recursive_tree_and_roundtrip() -> None:
    payload = {
        "rule_id": "emandate_afa_special_cat",
        "version": 2,
        "source": {"circular_id": "RBI/2023-24/88", "para": "2", "clause_id": "c-001"},
        "status": "DRAFT",
        "when": {
            "all": [
                {"field": "txn_type", "op": "==", "value": "e_mandate"},
                {
                    "any": [
                        {"field": "amount", "op": ">", "value": 100000},
                        {"not": {"field": "category", "op": "in", "value": ["mutual_fund", "insurance"]}},
                    ]
                },
                {"field": "channel", "op": "not_in", "value": ["cash", "cheque"]},
            ]
        },
        "then": {"action": "REQUIRE_AFA"},
    }
    rule = Rule.model_validate(payload)
    assert rule.rule_id == "emandate_afa_special_cat"
    assert rule.status == "DRAFT"
    assert rule.then.action == "REQUIRE_AFA"

    dumped = rule.model_dump(by_alias=True)
    reloaded = Rule.model_validate(dumped)
    assert reloaded == rule


def test_rule_dsl_enforces_whitelist_operators_and_source() -> None:
    base_source = {"circular_id": "RBI/2023-24/88", "para": "2"}

    # Non-whitelisted field rejected
    with pytest.raises(ValidationError):
        Rule.model_validate(
            {
                "rule_id": "r1",
                "version": 1,
                "source": base_source,
                "when": {"field": "customer_tier", "op": "==", "value": "vip"},
                "then": {"action": "NO_AFA"},
            }
        )

    # Unsupported operator rejected
    with pytest.raises(ValidationError):
        Rule.model_validate(
            {
                "rule_id": "r1",
                "version": 1,
                "source": base_source,
                "when": {"field": "category", "op": "contains", "value": "fund"},
                "then": {"action": "NO_AFA"},
            }
        )

    # Missing source rejected (Hard Rule 3)
    with pytest.raises(ValidationError):
        Rule.model_validate(
            {
                "rule_id": "r1",
                "version": 1,
                "when": {"field": "amount", "op": ">", "value": 15000},
                "then": {"action": "REQUIRE_AFA"},
            }
        )

    # Invalid action rejected
    with pytest.raises(ValidationError):
        Rule.model_validate(
            {
                "rule_id": "r1",
                "version": 1,
                "source": base_source,
                "when": {"field": "amount", "op": ">", "value": 15000},
                "then": {"action": "BLOCK"},
            }
        )

    # Invalid status rejected
    with pytest.raises(ValidationError):
        Rule.model_validate(
            {
                "rule_id": "r1",
                "version": 1,
                "source": base_source,
                "status": "LIVE",
                "when": {"field": "amount", "op": ">", "value": 15000},
                "then": {"action": "REQUIRE_AFA"},
            }
        )

    # Ordering op with bool or string rejected
    with pytest.raises(ValidationError):
        Rule.model_validate(
            {
                "rule_id": "r1",
                "version": 1,
                "source": base_source,
                "when": {"field": "amount", "op": ">", "value": True},
                "then": {"action": "REQUIRE_AFA"},
            }
        )

    # `in` with scalar rejected
    with pytest.raises(ValidationError):
        Rule.model_validate(
            {
                "rule_id": "r1",
                "version": 1,
                "source": base_source,
                "when": {"field": "channel", "op": "in", "value": "upi"},
                "then": {"action": "REQUIRE_AFA"},
            }
        )


def test_validation_backtest_and_audit_schemas() -> None:
    vr = ValidationResult(
        rule_id="r1",
        rule_version=1,
        passed=True,
        checks=[ValidationCheck(name="source_present", passed=True, message="Source clause verified.")],
    )
    assert vr.passed is True

    br = BacktestReport(
        rule_id="r1",
        rule_version=2,
        baseline_rule_id="r1_v1",
        total_transactions=100,
        matched_count=40,
        require_afa_count=40,
        no_afa_count=60,
        impacted_count=12,
        impacted_pct=12.0,
        breakdown_by_category={"mutual_fund": 10, "insurance": 2},
        breakdown_by_channel={"card": 8, "upi": 4},
        sample_impacted_txn_ids=["txn-001", "txn-007"],
    )
    assert br.data_label == "SYNTHETIC"

    # Human approval succeeds
    audit_human = AuditRecord(
        audit_id="aud-1",
        rule_id="r1",
        rule_version=2,
        action="APPROVED",
        actor_type="HUMAN",
        actor_id="compliance_officer_1",
        from_status="VALIDATED",
        to_status="APPROVED",
        source=SourceRef(circular_id="RBI/2023-24/88", para="2"),
    )
    assert audit_human.to_status == "APPROVED"

    # Non-human approval is blocked by schema validation (Hard Rule 4)
    with pytest.raises(ValidationError):
        AuditRecord(
            audit_id="aud-2",
            rule_id="r1",
            rule_version=2,
            action="APPROVED",
            actor_type="LLM",
            actor_id="gpt",
            from_status="VALIDATED",
            to_status="APPROVED",
        )
