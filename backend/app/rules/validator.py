"""Deterministic validator and obligation-driven boundary test matrix.

Hard Rule 2: Zero LLM calls. All checks are pure deterministic Python.
Hard Rule 3: A rule without a valid source clause (circular_id + para) fails validation.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping
from typing import Any

from pydantic import ValidationError

from app.rules.engine import evaluate
from app.schemas.obligation import Obligation
from app.schemas.reports import BoundaryFailure, ValidationCheck, ValidationResult
from app.schemas.rule import (
    ALLOWED_FIELDS,
    ALLOWED_OPERATORS,
    AllNode,
    AnyNode,
    ConditionNode,
    LeafCondition,
    NotNode,
    Rule,
)

_UNLISTED_FALLBACK_CANDIDATES: tuple[str, ...] = (
    "utility",
    "subscription",
    "other",
    "general",
    "unlisted_category",
)


def _walk_leaves(node: ConditionNode) -> list[LeafCondition]:
    if isinstance(node, LeafCondition):
        return [node]
    if isinstance(node, AllNode):
        leaves: list[LeafCondition] = []
        for child in node.all:
            leaves.extend(_walk_leaves(child))
        return leaves
    if isinstance(node, AnyNode):
        leaves = []
        for child in node.any:
            leaves.extend(_walk_leaves(child))
        return leaves
    if isinstance(node, NotNode):
        return _walk_leaves(node.not_)
    return []


def _canonical_node(node: ConditionNode) -> str:
    return json.dumps(node.model_dump(mode="json", by_alias=True), sort_keys=True)


def _check_all_conjunction_contradictions(children: list[ConditionNode], path: str) -> list[str]:
    """Detect unsatisfiable contradictions among sibling conditions in an AllNode."""
    issues: list[str] = []

    positive_sigs: set[str] = set()
    negated_sigs: set[str] = set()
    for child in children:
        if isinstance(child, NotNode):
            negated_sigs.add(_canonical_node(child.not_))
        else:
            positive_sigs.add(_canonical_node(child))

    for overlap in sorted(positive_sigs & negated_sigs):
        issues.append(f"Contradictory condition at {path}: condition and its negation both required ({overlap})")

    # Gather direct LeafConditions inside this AllNode
    leaves = [c for c in children if isinstance(c, LeafCondition)]

    # Numeric interval tracking for `amount`
    lower: float = -math.inf
    lower_inc: bool = False
    upper: float = math.inf
    upper_inc: bool = False
    amount_eq: set[float] = set()
    amount_neq: set[float] = set()

    # Discrete equality / membership tracking per field
    eq_values: dict[str, set[Any]] = {}
    neq_values: dict[str, set[Any]] = {}
    in_sets: dict[str, list[set[Any]]] = {}
    not_in_sets: dict[str, set[Any]] = {}

    for leaf in leaves:
        f = leaf.field
        op = leaf.op
        val = leaf.value

        if f == "amount":
            if op == "==":
                amount_eq.add(float(val))  # type: ignore[arg-type]
            elif op == "!=":
                amount_neq.add(float(val))  # type: ignore[arg-type]
            elif op == ">":
                v = float(val)  # type: ignore[arg-type]
                if v > lower or (v == lower and lower_inc):
                    lower, lower_inc = v, False
            elif op == ">=":
                v = float(val)  # type: ignore[arg-type]
                if v > lower:
                    lower, lower_inc = v, True
            elif op == "<":
                v = float(val)  # type: ignore[arg-type]
                if v < upper or (v == upper and upper_inc):
                    upper, upper_inc = v, False
            elif op == "<=":
                v = float(val)  # type: ignore[arg-type]
                if v < upper:
                    upper, upper_inc = v, True

        if op == "==":
            eq_values.setdefault(f, set()).add(val)
        elif op == "!=":
            neq_values.setdefault(f, set()).add(val)
        elif op == "in":
            items = set(val) if isinstance(val, list) else {val}
            if not items:
                issues.append(f"Contradictory empty 'in' list for field '{f}' at {path}")
            in_sets.setdefault(f, []).append(items)
        elif op == "not_in":
            items = set(val) if isinstance(val, list) else {val}
            not_in_sets.setdefault(f, set()).update(items)

    # Check numeric interval feasibility
    if lower > upper or (lower == upper and not (lower_inc and upper_inc)):
        issues.append(
            f"Contradictory numeric bounds on 'amount' at {path}: "
            f"lower={lower} (inc={lower_inc}), upper={upper} (inc={upper_inc})"
        )
    if len(amount_eq) > 1:
        issues.append(f"Contradictory equalities on 'amount' at {path}: {sorted(amount_eq)}")
    for eq_val in amount_eq:
        if eq_val in amount_neq:
            issues.append(f"Contradictory 'amount == {eq_val}' and 'amount != {eq_val}' at {path}")
        if eq_val < lower or (eq_val == lower and not lower_inc):
            issues.append(f"Contradictory 'amount == {eq_val}' below lower bound {lower} at {path}")
        if eq_val > upper or (eq_val == upper and not upper_inc):
            issues.append(f"Contradictory 'amount == {eq_val}' above upper bound {upper} at {path}")

    # Check discrete equality / set membership feasibility
    for field_name in set(eq_values) | set(neq_values) | set(in_sets) | set(not_in_sets):
        eqs = eq_values.get(field_name, set())
        neqs = neq_values.get(field_name, set())
        ins = in_sets.get(field_name, [])
        not_ins = not_in_sets.get(field_name, set())

        if len(eqs) > 1:
            issues.append(f"Contradictory equalities on '{field_name}' at {path}: {sorted(map(str, eqs))}")
        for v in eqs:
            if v in neqs or v in not_ins:
                issues.append(f"Contradictory '{field_name} == {v!r}' excluded by !=/not_in at {path}")
            for allowed_set in ins:
                if v not in allowed_set:
                    issues.append(f"Contradictory '{field_name} == {v!r}' not in {sorted(map(str, allowed_set))} at {path}")
        if ins:
            intersection = set.intersection(*ins) - neqs - not_ins
            if not intersection:
                issues.append(f"Contradictory set membership on '{field_name}' at {path}: empty intersection")

    return issues


def find_contradictions(node: ConditionNode, path: str = "when") -> list[str]:
    """Recursively find contradictory condition combinations in a Rule tree."""
    issues: list[str] = []
    if isinstance(node, AllNode):
        issues.extend(_check_all_conjunction_contradictions(node.all, path))
        for idx, child in enumerate(node.all):
            issues.extend(find_contradictions(child, f"{path}.all[{idx}]"))
    elif isinstance(node, AnyNode):
        for idx, child in enumerate(node.any):
            issues.extend(find_contradictions(child, f"{path}.any[{idx}]"))
    elif isinstance(node, NotNode):
        issues.extend(find_contradictions(node.not_, f"{path}.not"))
    return issues


def _extract_existing_threshold(existing_rule: Rule | None) -> float | None:
    if existing_rule is None:
        return None
    for leaf in _walk_leaves(existing_rule.when):
        if leaf.field == "amount" and isinstance(leaf.value, (int, float)) and not isinstance(leaf.value, bool):
            return float(leaf.value)
    return None


def _pick_unlisted_category(listed_categories: list[str]) -> str:
    listed = {c.lower() for c in listed_categories}
    for candidate in _UNLISTED_FALLBACK_CANDIDATES:
        if candidate not in listed:
            return candidate
    return "unlisted_category"


def _normalize_decision(rule: Rule, raw_action: str | None) -> str:
    """Normalize a single-rule evaluate() return value into REQUIRE_AFA vs NO_AFA."""
    if raw_action in ("REQUIRE_AFA", "NO_AFA"):
        return raw_action
    # If a REQUIRE_AFA rule did not match, AFA is not required; vice versa for NO_AFA.
    return "NO_AFA" if rule.then.action == "REQUIRE_AFA" else "REQUIRE_AFA"


def _expected_decision_for_obligation(
    obligation: Obligation,
    txn: dict[str, Any],
    existing_rule: Rule | None,
) -> str:
    """Derive deterministic expected AFA decision for a boundary test transaction."""
    threshold = obligation.threshold
    assert threshold is not None
    t_val = float(threshold.value)
    amount = float(txn["amount"])
    cat = str(txn["category"])
    listed = set(obligation.categories)

    effect = obligation.effect.upper()
    in_scope = (not listed) or (cat in listed)

    if in_scope:
        within_limit = (amount <= t_val) if threshold.inclusive else (amount < t_val)
        if effect == "NO_AFA":
            return "NO_AFA" if within_limit else "REQUIRE_AFA"
        if effect == "REQUIRE_AFA":
            above_limit = (amount >= t_val) if threshold.inclusive else (amount > t_val)
            return "REQUIRE_AFA" if above_limit else "NO_AFA"

    # Unlisted category falls back to existing_rule if present, otherwise inverse of exemption.
    if existing_rule is not None:
        return _normalize_decision(existing_rule, evaluate(existing_rule, txn))
    return "REQUIRE_AFA" if effect == "NO_AFA" else "NO_AFA"


def _default_txn_type(obligation: Obligation) -> str:
    trig = (obligation.trigger or "").lower()
    if "one_time" in trig:
        return "one_time"
    return "recurring"


def generate_boundary_test_cases(
    obligation: Obligation,
    existing_rule: Rule | None = None,
) -> list[tuple[str, dict[str, Any], str]]:
    """Generate boundary test cases (threshold - 1, at, + 1) across listed & unlisted categories."""
    if obligation.threshold is None:
        return []

    t_val = obligation.threshold.value
    amounts: list[int | float] = []
    for candidate in (t_val - 1, t_val, t_val + 1):
        if candidate > 0 and candidate not in amounts:
            amounts.append(candidate)

    # Also include existing rule threshold boundaries when distinct (e.g. 15000 vs 100000)
    baseline_val = _extract_existing_threshold(existing_rule)
    if baseline_val is not None and float(baseline_val) != float(t_val):
        base_num: int | float = int(baseline_val) if float(baseline_val).is_integer() else baseline_val
        for candidate in (base_num - 1, base_num, base_num + 1):
            if candidate > 0 and candidate not in amounts:
                amounts.append(candidate)

    listed_categories = list(obligation.categories)
    unlisted_category = _pick_unlisted_category(listed_categories)
    test_categories = [*listed_categories, unlisted_category]
    txn_type = _default_txn_type(obligation)

    cases: list[tuple[str, dict[str, Any], str]] = []
    for category in test_categories:
        scope_tag = "listed" if category in listed_categories else "unlisted"
        for amt in amounts:
            txn = {
                "txn_type": txn_type,
                "amount": amt,
                "category": category,
                "channel": "upi",
            }
            expected = _expected_decision_for_obligation(obligation, txn, existing_rule)
            label = f"{scope_tag}:{category}@amount={amt}"
            cases.append((label, txn, expected))

    return cases


def validate_rule(
    rule: Rule | Mapping[str, Any],
    *,
    obligation: Obligation | None = None,
    existing_rule: Rule | None = None,
) -> ValidationResult:
    """Run all deterministic validation checks and boundary matrix tests on a Rule.

    Never invokes an LLM. Returns ``ValidationResult`` with exact failing
    boundary cases (``inputs``, ``expected``, ``got``) if any check fails.
    """
    errors: list[str] = []
    warnings: list[str] = []
    checks: list[ValidationCheck] = []
    failing_cases: list[BoundaryFailure] = []

    raw_dict: dict[str, Any]
    if isinstance(rule, Rule):
        raw_dict = rule.model_dump(mode="python", by_alias=True)
    elif isinstance(rule, Mapping):
        raw_dict = dict(rule)
    else:
        return ValidationResult(
            rule_id="unknown",
            rule_version=1,
            passed=False,
            errors=[f"Expected Rule or Mapping, got {type(rule).__name__}"],
            checks=[ValidationCheck(name="schema_valid", passed=False, message="Invalid rule object type.")],
        )

    rule_id = str(raw_dict.get("rule_id") or "unknown")
    raw_ver = raw_dict.get("version")
    rule_version = raw_ver if isinstance(raw_ver, int) and raw_ver >= 1 else 1

    # 1. Source check (Hard Rule 3) — checked explicitly even if schema fails on missing source
    source_raw = raw_dict.get("source")
    source_ok = (
        isinstance(source_raw, Mapping)
        and bool(str(source_raw.get("circular_id") or "").strip())
        and bool(str(source_raw.get("para") or "").strip())
    )
    if source_ok:
        checks.append(ValidationCheck(name="source_present", passed=True, message="Source circular and paragraph present."))
    else:
        msg = "Rule missing mandatory source citation (circular_id and para)."
        errors.append(msg)
        checks.append(ValidationCheck(name="source_present", passed=False, message=msg))

    # 2. Schema validation
    validated_rule: Rule | None = None
    try:
        validated_rule = Rule.model_validate(raw_dict)
        checks.append(ValidationCheck(name="schema_valid", passed=True, message="Rule DSL schema is valid."))
    except ValidationError as exc:
        msg = f"Schema validation failed: {exc}"
        errors.append(msg)
        checks.append(ValidationCheck(name="schema_valid", passed=False, message=msg))

    if validated_rule is None:
        return ValidationResult(
            rule_id=rule_id,
            rule_version=rule_version,
            passed=False,
            errors=errors,
            warnings=warnings,
            checks=checks,
        )

    rule_id = validated_rule.rule_id
    rule_version = validated_rule.version

    # 3. Whitelist check (defense-in-depth beyond Pydantic Literal)
    leaves = _walk_leaves(validated_rule.when)
    bad_fields = [leaf.field for leaf in leaves if leaf.field not in ALLOWED_FIELDS]
    bad_ops = [leaf.op for leaf in leaves if leaf.op not in ALLOWED_OPERATORS]
    if bad_fields or bad_ops:
        msg = f"Disallowed fields={bad_fields} or operators={bad_ops}"
        errors.append(msg)
        checks.append(ValidationCheck(name="whitelist_fields", passed=False, message=msg))
    else:
        checks.append(
            ValidationCheck(
                name="whitelist_fields",
                passed=True,
                message=f"All {len(leaves)} leaf conditions use whitelisted fields and operators.",
            )
        )

    # 4. Contradiction check
    contradictions = find_contradictions(validated_rule.when)
    if contradictions:
        errors.extend(contradictions)
        checks.append(
            ValidationCheck(
                name="no_contradictions",
                passed=False,
                message="; ".join(contradictions),
                details={"contradictions": contradictions},
            )
        )
    else:
        checks.append(
            ValidationCheck(
                name="no_contradictions",
                passed=True,
                message="No contradictory conditions detected.",
            )
        )

    # 5. Obligation-driven boundary test matrix
    if obligation is not None and obligation.threshold is not None:
        cases = generate_boundary_test_cases(obligation, existing_rule=existing_rule)
        all_case_results: list[dict[str, Any]] = []
        for label, txn, expected in cases:
            got = _normalize_decision(validated_rule, evaluate(validated_rule, txn))
            passed_case = got == expected
            all_case_results.append(
                {
                    "label": label,
                    "inputs": txn,
                    "expected": expected,
                    "got": got,
                    "passed": passed_case,
                }
            )
            if not passed_case:
                failure = BoundaryFailure(label=label, inputs=txn, expected=expected, got=got)
                failing_cases.append(failure)
                errors.append(
                    f"Boundary test failed [{label}]: inputs={txn}, expected={expected}, got={got}"
                )

        if failing_cases:
            checks.append(
                ValidationCheck(
                    name="boundary_matrix",
                    passed=False,
                    message=f"{len(failing_cases)}/{len(cases)} boundary test cases failed.",
                    details={
                        "total_cases": len(cases),
                        "test_cases": all_case_results,
                        "failing_cases": [fc.model_dump() for fc in failing_cases],
                    },
                )
            )
        else:
            checks.append(
                ValidationCheck(
                    name="boundary_matrix",
                    passed=True,
                    message=f"All {len(cases)} boundary test cases passed.",
                    details={
                        "total_cases": len(cases),
                        "test_cases": all_case_results,
                    },
                )
            )
    elif obligation is not None:
        warnings.append("Obligation has no numeric threshold; boundary matrix check skipped.")

    return ValidationResult(
        rule_id=rule_id,
        rule_version=rule_version,
        passed=len(errors) == 0,
        errors=errors,
        warnings=warnings,
        checks=checks,
        failing_cases=failing_cases,
    )
