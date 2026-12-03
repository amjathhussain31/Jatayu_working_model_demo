"""Tests for deterministic backtest runner and number-verified impact analyst."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.agents.impact_analyst import (
    analyze_backtest_impact,
    build_templated_summary,
    count_sentences,
    verify_summary_numbers,
)
from app.agents.policy_mapper import load_existing_rules
from app.backtest.runner import run_backtest
from app.llm.client import LLMClient
from app.schemas.rule import Rule

REPO_ROOT = Path(__file__).resolve().parents[2]
EXISTING_RULES_PATH = REPO_ROOT / "data" / "rules" / "existing_rules.json"
SYNTHETIC_CSV_PATH = REPO_ROOT / "data" / "transactions" / "synthetic.csv"


def _candidate_v3_rule() -> Rule:
    return Rule.model_validate(
        {
            "rule_id": "EMANDATE-AFA-001",
            "version": 3,
            "source": {
                "circular_id": "RBI/2023-2024/88",
                "para": "2",
                "clause_id": "RBI-2023-2024-88-p1-para-2",
            },
            "status": "VALIDATED",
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
    )


def test_backtest_runner_replays_synthetic_csv_and_captures_boundary_changes() -> None:
    old_rule = load_existing_rules(EXISTING_RULES_PATH)[0]
    new_rule = _candidate_v3_rule()

    report = run_backtest(old_rule, new_rule, csv_path=SYNTHETIC_CSV_PATH)

    assert report.data_label == "SYNTHETIC"
    assert report.is_synthetic is True
    assert report.total_transactions == 50_000
    assert report.afa_required_before > report.afa_required_after
    assert report.prompts_removed == report.afa_required_before - report.afa_required_after
    assert report.impacted_count == report.prompts_removed
    assert report.require_afa_count == report.afa_required_after
    assert report.no_afa_count == report.total_transactions - report.afa_required_after

    # Only the 3 exempted categories should have changed outcomes
    assert set(report.breakdown_by_category.keys()) == {
        "credit_card_bill",
        "insurance_premium",
        "mutual_fund",
    }
    assert sum(report.breakdown_by_category.values()) == report.impacted_count
    assert set(report.breakdown_by_channel.keys()) == {"card", "ppi", "upi"}
    assert sum(report.breakdown_by_channel.values()) == report.impacted_count

    # 10 sample changed transactions, including boundary cases (15001 and 100000)
    assert len(report.sample_changed_transactions) == 10
    assert len(report.sample_impacted_txn_ids) == 10
    boundary_samples = [s for s in report.sample_changed_transactions if s.is_boundary]
    assert len(boundary_samples) >= 6
    assert {int(s.amount) for s in boundary_samples}.issuperset({15001, 100000})
    assert all(s.old_action == "REQUIRE_AFA" and s.new_action == "NO_AFA" for s in report.sample_changed_transactions)


def test_impact_analyst_accepts_verified_four_sentence_summary(tmp_path: Path) -> None:
    old_rule = load_existing_rules(EXISTING_RULES_PATH)[0]
    new_rule = _candidate_v3_rule()
    report = run_backtest(old_rule, new_rule, csv_path=SYNTHETIC_CSV_PATH)

    valid_summary = (
        f"Replaying {report.total_transactions:,} SYNTHETIC transactions for {report.rule_id} "
        f"v{report.rule_version} vs v{report.baseline_rule_version} impacted {report.impacted_count:,} "
        f"transactions ({report.impacted_pct}%). "
        f"AFA prompts dropped from {report.afa_required_before:,} to {report.afa_required_after:,}, "
        f"removing {report.prompts_removed:,} prompts. "
        f"Category impacts were mutual_fund {report.breakdown_by_category['mutual_fund']:,}, "
        f"insurance_premium {report.breakdown_by_category['insurance_premium']:,}, and "
        f"credit_card_bill {report.breakdown_by_category['credit_card_bill']:,}. "
        f"All metrics use SYNTHETIC data only."
    )

    def fake_completion(**_: Any) -> dict[str, Any]:
        return {"choices": [{"message": {"content": json.dumps({"summary": valid_summary})}}]}

    client = LLMClient(cache_dir=tmp_path, demo_mode="", completion_fn=fake_completion)
    result = analyze_backtest_impact(report, llm_client=client)

    assert result.data_label == "SYNTHETIC"
    assert result.used_fallback is False
    assert result.verified_numbers is True
    assert result.unverified_numbers == []
    assert result.sentence_count == 4


def test_impact_analyst_falls_back_when_llm_hallucinates_number(tmp_path: Path) -> None:
    old_rule = load_existing_rules(EXISTING_RULES_PATH)[0]
    new_rule = _candidate_v3_rule()
    report = run_backtest(old_rule, new_rule, csv_path=SYNTHETIC_CSV_PATH)

    # Contains hallucinated number 987654 not present in the BacktestReport
    hallucinated_summary = (
        f"Replaying {report.total_transactions:,} SYNTHETIC transactions impacted 987654 items. "
        f"AFA dropped from {report.afa_required_before:,} to {report.afa_required_after:,}. "
        f"Total prompts removed was {report.prompts_removed:,}. "
        f"This uses SYNTHETIC data only."
    )

    def fake_completion(**_: Any) -> dict[str, Any]:
        return {"choices": [{"message": {"content": json.dumps({"summary": hallucinated_summary})}}]}

    client = LLMClient(cache_dir=tmp_path, demo_mode="", completion_fn=fake_completion)
    result = analyze_backtest_impact(report, llm_client=client)

    assert result.data_label == "SYNTHETIC"
    assert result.used_fallback is True
    assert result.verified_numbers is False
    assert "987654" in result.unverified_numbers
    assert result.sentence_count == 4
    assert "SYNTHETIC" in result.summary

    # Fallback template itself must pass strict number verification
    ok, unverified = verify_summary_numbers(result.summary, report)
    assert ok is True
    assert unverified == []
    assert count_sentences(build_templated_summary(report)) == 4


def test_impact_analyst_cached_demo_mode() -> None:
    old_rule = load_existing_rules(EXISTING_RULES_PATH)[0]
    new_rule = _candidate_v3_rule()
    report = run_backtest(old_rule, new_rule, csv_path=SYNTHETIC_CSV_PATH)

    result = analyze_backtest_impact(report, llm_client=LLMClient(demo_mode="cached"))
    assert result.data_label == "SYNTHETIC"
    assert result.verified_numbers is True
    assert result.sentence_count == 4
    assert "SYNTHETIC" in result.summary
