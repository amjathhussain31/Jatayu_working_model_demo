"""Tests for baseline rules, mock internal policies, and synthetic transaction data."""

from __future__ import annotations

import csv
import json
from pathlib import Path

from app.backtest.generate_data import (
    CATEGORIES,
    CHANNELS,
    CSV_COLUMNS,
    DEFAULT_NUM_ROWS,
    EDGE_CASE_AMOUNTS,
    TXN_TYPES,
    generate_transactions,
)
from app.rules.engine import evaluate
from app.schemas import Rule

REPO_ROOT = Path(__file__).resolve().parents[2]
EXISTING_RULES_PATH = REPO_ROOT / "data" / "rules" / "existing_rules.json"
POLICIES_DIR = REPO_ROOT / "data" / "policies"
SYNTHETIC_CSV_PATH = REPO_ROOT / "data" / "transactions" / "synthetic.csv"
TRANSACTIONS_README_PATH = REPO_ROOT / "data" / "transactions" / "README.md"


def test_existing_rules_json_baseline_rule() -> None:
    assert EXISTING_RULES_PATH.exists()
    raw = json.loads(EXISTING_RULES_PATH.read_text(encoding="utf-8"))
    assert isinstance(raw, list) and len(raw) == 1

    rule = Rule.model_validate(raw[0])
    assert rule.rule_id == "EMANDATE-AFA-001"
    assert rule.version == 2
    assert rule.status == "APPROVED"
    assert rule.source.circular_id == "RBI/2022-23/73"
    assert rule.then.action == "REQUIRE_AFA"

    # No category exceptions: every category behaves identically at 15000 vs 15001
    for category in CATEGORIES:
        assert evaluate(rule, {"txn_type": "recurring", "amount": 15000, "category": category, "channel": "upi"}) is None
        assert (
            evaluate(rule, {"txn_type": "recurring", "amount": 15001, "category": category, "channel": "upi"})
            == "REQUIRE_AFA"
        )
        assert (
            evaluate(rule, {"txn_type": "one_time", "amount": 50000, "category": category, "channel": "card"}) is None
        )


def test_mock_policies_and_transactions_readme_exist() -> None:
    policy_files = sorted(POLICIES_DIR.glob("*.md"))
    assert len(policy_files) == 3

    combined_text = "\n".join(p.read_text(encoding="utf-8").lower() for p in policy_files)
    assert "recurring" in combined_text
    assert "afa" in combined_text
    assert "notification" in combined_text

    assert TRANSACTIONS_README_PATH.exists()
    assert "synthetic" in TRANSACTIONS_README_PATH.read_text(encoding="utf-8").lower()


def test_synthetic_csv_row_count_columns_and_edge_cases() -> None:
    assert SYNTHETIC_CSV_PATH.exists()

    seen_pairs: set[tuple[str, int]] = set()
    seen_recurring_pairs: set[tuple[str, int]] = set()
    row_count = 0

    with SYNTHETIC_CSV_PATH.open("r", newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        assert tuple(reader.fieldnames or ()) == CSV_COLUMNS

        for row in reader:
            row_count += 1
            assert row["txn_type"] in TXN_TYPES
            assert row["category"] in CATEGORIES
            assert row["channel"] in CHANNELS

            amount = float(row["amount"])
            assert amount > 0

            if amount.is_integer() and int(amount) in EDGE_CASE_AMOUNTS:
                pair = (row["category"], int(amount))
                seen_pairs.add(pair)
                if row["txn_type"] == "recurring":
                    seen_recurring_pairs.add(pair)

    assert row_count == DEFAULT_NUM_ROWS

    expected_pairs = {(category, amount) for category in CATEGORIES for amount in EDGE_CASE_AMOUNTS}
    assert expected_pairs.issubset(seen_pairs)
    assert expected_pairs.issubset(seen_recurring_pairs)


def test_generate_transactions_is_deterministic() -> None:
    first = generate_transactions(num_rows=200, seed=42)
    second = generate_transactions(num_rows=200, seed=42)
    assert first == second
    assert len(first) == 200
