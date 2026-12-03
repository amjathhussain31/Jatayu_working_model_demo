"""Deterministic backtest runner comparing OLD vs NEW rules on SYNTHETIC transactions.

Hard Rule 2: Pure Python, zero LLM calls.
Hard Rule 6: All transaction data is SYNTHETIC and explicitly labeled as such.
"""

from __future__ import annotations

import csv
from collections import Counter
from pathlib import Path
from typing import Any

from app.rules.engine import evaluate
from app.schemas.reports import BacktestReport, ChangedTransactionSample
from app.schemas.rule import AllNode, AnyNode, ConditionNode, LeafCondition, NotNode, Rule

_REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_SYNTHETIC_CSV_PATH = _REPO_ROOT / "data" / "transactions" / "synthetic.csv"


def _collect_amount_thresholds(node: ConditionNode) -> set[float]:
    """Collect numeric threshold values referenced on ``amount`` leaves."""
    if isinstance(node, LeafCondition):
        if node.field == "amount" and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return {float(node.value)}
        return set()
    if isinstance(node, AllNode):
        out: set[float] = set()
        for child in node.all:
            out.update(_collect_amount_thresholds(child))
        return out
    if isinstance(node, AnyNode):
        out = set()
        for child in node.any:
            out.update(_collect_amount_thresholds(child))
        return out
    if isinstance(node, NotNode):
        return _collect_amount_thresholds(node.not_)
    return set()


def _boundary_values_for_rules(old_rule: Rule, new_rule: Rule) -> set[float]:
    thresholds = _collect_amount_thresholds(old_rule.when) | _collect_amount_thresholds(new_rule.when)
    boundaries: set[float] = set()
    for t in thresholds:
        boundaries.update({t - 1.0, t, t + 1.0})
    return boundaries


def _normalize_decision(rule: Rule, raw_action: str | None) -> str:
    if raw_action in ("REQUIRE_AFA", "NO_AFA"):
        return raw_action
    return "NO_AFA" if rule.then.action == "REQUIRE_AFA" else "REQUIRE_AFA"


def _select_sample_changes(
    boundary_changes: list[ChangedTransactionSample],
    other_changes: list[ChangedTransactionSample],
    limit: int = 10,
) -> list[ChangedTransactionSample]:
    """Select up to ``limit`` changed transactions, prioritizing diverse boundary cases."""
    selected: list[ChangedTransactionSample] = []
    seen_ids: set[str] = set()
    seen_pairs: set[tuple[str, float]] = set()

    # Pass 1: one boundary example per distinct (category, amount)
    for sample in boundary_changes:
        if len(selected) >= limit:
            break
        pair = (sample.category, sample.amount)
        if pair not in seen_pairs:
            selected.append(sample)
            seen_ids.add(sample.txn_id)
            seen_pairs.add(pair)

    # Pass 2: additional boundary changes if room remains
    for sample in boundary_changes:
        if len(selected) >= limit:
            break
        if sample.txn_id not in seen_ids:
            selected.append(sample)
            seen_ids.add(sample.txn_id)

    # Pass 3: fill remaining slots with non-boundary changed transactions
    for sample in other_changes:
        if len(selected) >= limit:
            break
        if sample.txn_id not in seen_ids:
            selected.append(sample)
            seen_ids.add(sample.txn_id)

    return selected


def run_backtest(
    old_rule: Rule,
    new_rule: Rule,
    *,
    csv_path: Path | str = DEFAULT_SYNTHETIC_CSV_PATH,
    dataset_name: str = "synthetic_transactions (SYNTHETIC)",
    sample_limit: int = 10,
) -> BacktestReport:
    """Replay synthetic transactions through ``old_rule`` and ``new_rule`` and report impact.

    Args:
        old_rule: Baseline rule currently in production.
        new_rule: Candidate/validated rule to evaluate.
        csv_path: Path to the synthetic transaction CSV file.
        dataset_name: Descriptive label for the synthetic dataset.
        sample_limit: Maximum number of changed transaction examples to include (default 10).

    Returns:
        Deterministic ``BacktestReport`` explicitly labeled as ``SYNTHETIC``.
    """
    resolved_csv = Path(csv_path)
    if not resolved_csv.exists():
        raise FileNotFoundError(f"Synthetic transaction CSV not found: {resolved_csv}")

    boundary_amounts = _boundary_values_for_rules(old_rule, new_rule)

    total = 0
    matched_new = 0
    afa_before = 0
    afa_after = 0
    prompts_removed = 0
    impacted_count = 0

    category_counts: Counter[str] = Counter()
    channel_counts: Counter[str] = Counter()
    boundary_changes: list[ChangedTransactionSample] = []
    other_changes: list[ChangedTransactionSample] = []

    with resolved_csv.open("r", newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            total += 1
            amount = float(row["amount"])
            txn: dict[str, Any] = {
                "txn_type": row["txn_type"],
                "amount": amount,
                "category": row["category"],
                "channel": row["channel"],
            }

            raw_old = evaluate(old_rule, txn)
            raw_new = evaluate(new_rule, txn)
            if raw_new is not None:
                matched_new += 1

            old_action = _normalize_decision(old_rule, raw_old)
            new_action = _normalize_decision(new_rule, raw_new)

            if old_action == "REQUIRE_AFA":
                afa_before += 1
            if new_action == "REQUIRE_AFA":
                afa_after += 1

            if old_action != new_action:
                impacted_count += 1
                category_counts[row["category"]] += 1
                channel_counts[row["channel"]] += 1
                if old_action == "REQUIRE_AFA" and new_action == "NO_AFA":
                    prompts_removed += 1

                is_boundary = amount in boundary_amounts
                if is_boundary or len(other_changes) < sample_limit:
                    sample = ChangedTransactionSample(
                        txn_id=row["txn_id"],
                        timestamp=row["timestamp"],
                        txn_type=row["txn_type"],
                        amount=amount,
                        category=row["category"],
                        channel=row["channel"],
                        old_action=old_action,
                        new_action=new_action,
                        is_boundary=is_boundary,
                    )
                    if is_boundary:
                        boundary_changes.append(sample)
                    else:
                        other_changes.append(sample)

    samples = _select_sample_changes(boundary_changes, other_changes, limit=sample_limit)
    impacted_pct = round((impacted_count / total) * 100.0, 2) if total > 0 else 0.0

    return BacktestReport(
        rule_id=new_rule.rule_id,
        rule_version=new_rule.version,
        baseline_rule_id=old_rule.rule_id,
        baseline_rule_version=old_rule.version,
        dataset_name=dataset_name,
        data_label="SYNTHETIC",
        is_synthetic=True,
        total_transactions=total,
        matched_count=matched_new,
        afa_required_before=afa_before,
        afa_required_after=afa_after,
        prompts_removed=prompts_removed,
        require_afa_count=afa_after,
        no_afa_count=total - afa_after,
        impacted_count=impacted_count,
        impacted_pct=impacted_pct,
        breakdown_by_category=dict(sorted(category_counts.items())),
        breakdown_by_channel=dict(sorted(channel_counts.items())),
        sample_impacted_txn_ids=[s.txn_id for s in samples],
        sample_changed_transactions=samples,
    )
