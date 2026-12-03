"""Unit tests for the pure-Python Rule DSL evaluator and explainer."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.rules.engine import RuleEngine, evaluate, explain
from app.schemas import Rule


def _make_rule(when: dict, action: str = "REQUIRE_AFA", rule_id: str = "r-test") -> Rule:
    return Rule.model_validate(
        {
            "rule_id": rule_id,
            "version": 1,
            "source": {"circular_id": "RBI/2023-24/88", "para": "2", "clause_id": "c-001"},
            "status": "VALIDATED",
            "when": when,
            "then": {"action": action},
        }
    )


class TestBoundaryConditions:
    """Boundary tests for RBI e-mandate AFA threshold values."""

    @pytest.mark.parametrize(
        ("amount", "expected_action"),
        [
            (14999.99, None),
            (15000, None),
            (15000.0, None),
            (Decimal("15000.00"), None),
            (15000.01, "REQUIRE_AFA"),
            (15001, "REQUIRE_AFA"),
            (100000, "REQUIRE_AFA"),
        ],
    )
    def test_strict_greater_than_15000_boundary(self, amount: int | float | Decimal, expected_action: str | None) -> None:
        rule = _make_rule(
            {
                "all": [
                    {"field": "txn_type", "op": "==", "value": "e_mandate"},
                    {"field": "amount", "op": ">", "value": 15000},
                ]
            },
            action="REQUIRE_AFA",
        )
        txn = {"txn_type": "e_mandate", "amount": amount, "category": "general", "channel": "card"}
        assert evaluate(rule, txn) == expected_action

    @pytest.mark.parametrize(
        ("amount", "expected_action"),
        [
            (14999.99, "NO_AFA"),
            (15000, "NO_AFA"),
            (15000.01, None),
            (25000, None),
        ],
    )
    def test_less_than_or_equal_15000_boundary(self, amount: int | float, expected_action: str | None) -> None:
        rule = _make_rule(
            {
                "all": [
                    {"field": "txn_type", "op": "==", "value": "e_mandate"},
                    {"field": "amount", "op": "<=", "value": 15000},
                ]
            },
            action="NO_AFA",
        )
        txn = {"txn_type": "e_mandate", "amount": amount, "category": "general", "channel": "upi"}
        assert evaluate(rule, txn) == expected_action

    @pytest.mark.parametrize(
        ("amount", "expected_action"),
        [
            (99999.99, "NO_AFA"),
            (100000, "NO_AFA"),
            (100000.01, None),
        ],
    )
    def test_100000_special_category_boundary(self, amount: int | float, expected_action: str | None) -> None:
        rule = _make_rule(
            {
                "all": [
                    {"field": "txn_type", "op": "==", "value": "e_mandate"},
                    {"field": "category", "op": "in", "value": ["mutual_fund", "insurance", "credit_card"]},
                    {"field": "amount", "op": "<=", "value": 100000},
                ]
            },
            action="NO_AFA",
        )
        txn = {"txn_type": "e_mandate", "amount": amount, "category": "mutual_fund", "channel": "upi"}
        assert evaluate(rule, txn) == expected_action

    def test_greater_than_or_equal_and_strict_less_than_boundaries(self) -> None:
        rule_gte = _make_rule({"field": "amount", "op": ">=", "value": 15000}, action="REQUIRE_AFA")
        assert evaluate(rule_gte, {"amount": 15000}) == "REQUIRE_AFA"
        assert evaluate(rule_gte, {"amount": 14999.99}) is None

        rule_lt = _make_rule({"field": "amount", "op": "<", "value": 15000}, action="NO_AFA")
        assert evaluate(rule_lt, {"amount": 15000}) is None
        assert evaluate(rule_lt, {"amount": 14999.99}) == "NO_AFA"


class TestOperatorsAndTreeLogic:
    """Tests for all supported operators, boolean tree combinators, and edge cases."""

    def test_all_operators(self) -> None:
        assert evaluate(_make_rule({"field": "txn_type", "op": "==", "value": "e_mandate"}), {"txn_type": "e_mandate"}) == "REQUIRE_AFA"
        assert evaluate(_make_rule({"field": "txn_type", "op": "!=", "value": "one_time"}), {"txn_type": "e_mandate"}) == "REQUIRE_AFA"
        assert evaluate(_make_rule({"field": "channel", "op": "in", "value": ["upi", "card"]}), {"channel": "card"}) == "REQUIRE_AFA"
        assert evaluate(_make_rule({"field": "channel", "op": "not_in", "value": ["cash", "cheque"]}), {"channel": "upi"}) == "REQUIRE_AFA"
        assert evaluate(_make_rule({"field": "channel", "op": "not_in", "value": ["cash", "cheque"]}), {"channel": "cash"}) is None

    def test_nested_all_any_not_tree(self) -> None:
        rule = _make_rule(
            {
                "all": [
                    {"field": "txn_type", "op": "==", "value": "e_mandate"},
                    {
                        "any": [
                            {"field": "amount", "op": ">", "value": 100000},
                            {
                                "all": [
                                    {"field": "amount", "op": ">", "value": 15000},
                                    {"not": {"field": "category", "op": "in", "value": ["mutual_fund", "insurance"]}},
                                ]
                            },
                        ]
                    },
                ]
            },
            action="REQUIRE_AFA",
        )

        # Mutual fund at 50,000 -> exempt (does not require AFA)
        assert (
            evaluate(rule, {"txn_type": "e_mandate", "amount": 50000, "category": "mutual_fund", "channel": "upi"})
            is None
        )
        # Mutual fund at 150,000 -> exceeds 1,00,000 -> requires AFA
        assert (
            evaluate(rule, {"txn_type": "e_mandate", "amount": 150000, "category": "mutual_fund", "channel": "upi"})
            == "REQUIRE_AFA"
        )
        # General utility at 20,000 -> exceeds 15,000 and not in exempt categories -> requires AFA
        assert (
            evaluate(rule, {"txn_type": "e_mandate", "amount": 20000, "category": "utility", "channel": "card"})
            == "REQUIRE_AFA"
        )

    def test_missing_fields_and_invalid_runtime_types_do_not_crash(self) -> None:
        rule = _make_rule({"field": "amount", "op": ">", "value": 15000})
        assert evaluate(rule, {}) is None
        assert evaluate(rule, {"amount": None}) is None
        assert evaluate(rule, {"amount": "20000"}) is None
        assert evaluate(rule, {"amount": True}) is None

        not_in_rule = _make_rule({"field": "channel", "op": "not_in", "value": ["cash"]})
        assert evaluate(not_in_rule, {}) is None

    def test_default_action_and_engine_class(self) -> None:
        rule = _make_rule({"field": "amount", "op": ">", "value": 15000}, action="REQUIRE_AFA")
        engine = RuleEngine()
        assert engine.evaluate(rule, {"amount": 15000}, default_action="NO_AFA") == "NO_AFA"
        assert engine.evaluate(rule, {"amount": 16000}, default_action="NO_AFA") == "REQUIRE_AFA"


class TestExplain:
    """Tests for RuleEngine.explain() and explain()."""

    def test_explain_reports_fired_and_failed_conditions(self) -> None:
        rule = _make_rule(
            {
                "all": [
                    {"field": "txn_type", "op": "==", "value": "e_mandate"},
                    {"field": "amount", "op": ">", "value": 15000},
                    {"not": {"field": "channel", "op": "==", "value": "cash"}},
                ]
            },
            action="REQUIRE_AFA",
            rule_id="emandate_afa_v1",
        )
        txn = {"txn_type": "e_mandate", "amount": 20000, "channel": "upi", "category": "retail"}
        result = explain(rule, txn)

        assert result.rule_id == "emandate_afa_v1"
        assert result.matched is True
        assert result.action == "REQUIRE_AFA"
        # Two matching leaves (txn_type, amount) + one satisfied NOT node
        assert len(result.fired_conditions) == 3
        fired_paths = {c.path for c in result.fired_conditions}
        assert "when.all[0]" in fired_paths
        assert "when.all[1]" in fired_paths
        assert "when.all[2]" in fired_paths
        # The negated inner leaf evaluated to False
        assert len(result.failed_conditions) == 1
        assert result.failed_conditions[0].field == "channel"
        assert result.failed_conditions[0].matched is False

    def test_explain_at_exact_threshold_shows_failed_condition(self) -> None:
        rule = _make_rule(
            {
                "all": [
                    {"field": "txn_type", "op": "==", "value": "e_mandate"},
                    {"field": "amount", "op": ">", "value": 15000},
                ]
            },
            action="REQUIRE_AFA",
        )
        txn = {"txn_type": "e_mandate", "amount": 15000}
        result = RuleEngine.explain(rule, txn)

        assert result.matched is False
        assert result.action is None
        assert len(result.fired_conditions) == 1
        assert result.fired_conditions[0].field == "txn_type"
        assert len(result.failed_conditions) == 1
        assert result.failed_conditions[0].field == "amount"
        assert result.failed_conditions[0].actual == 15000
        assert result.failed_conditions[0].expected == 15000
