"""Pure-Python deterministic Rule DSL evaluator and explainer.

No LLM calls, network calls, or side effects occur in this module.
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.rule import (
    ActionType,
    AllNode,
    AnyNode,
    ConditionNode,
    LeafCondition,
    NotNode,
    Rule,
)

_MISSING = object()


class ConditionTrace(BaseModel):
    """Evaluation trace for a single node or leaf in a Rule condition tree."""

    model_config = ConfigDict(extra="forbid")

    node_type: Literal["all", "any", "not", "leaf"]
    path: str
    matched: bool
    expression: str
    field: str | None = None
    op: str | None = None
    expected: Any = None
    actual: Any = None
    missing_field: bool = False
    children: list[ConditionTrace] = Field(default_factory=list)


class RuleExplanation(BaseModel):
    """Detailed explanation of evaluating a Rule against a single transaction."""

    model_config = ConfigDict(extra="forbid")

    rule_id: str
    rule_version: int
    matched: bool
    action: ActionType | None = None
    fired_conditions: list[ConditionTrace] = Field(
        default_factory=list,
        description="Leaf conditions (and satisfied NOT nodes) that evaluated to True.",
    )
    failed_conditions: list[ConditionTrace] = Field(
        default_factory=list,
        description="Leaf conditions that evaluated to False.",
    )
    fired_expressions: list[str] = Field(
        default_factory=list,
        description="Human-readable expressions for conditions that fired.",
    )
    tree: ConditionTrace


def _is_number(value: Any) -> bool:
    """Return True if value is a real numeric type (excluding bool)."""
    return isinstance(value, (int, float, Decimal)) and not isinstance(value, bool)


def _eval_leaf(leaf: LeafCondition, transaction: Mapping[str, Any]) -> tuple[bool, Any, bool]:
    """Evaluate a leaf predicate against a transaction mapping.

    Returns (matched, actual_value_or_None, missing_field).
    """
    if leaf.field not in transaction or transaction[leaf.field] is None:
        return False, None, True

    actual = transaction[leaf.field]
    expected = leaf.value
    op = leaf.op

    if op == "==":
        if isinstance(actual, bool) != isinstance(expected, bool):
            return False, actual, False
        if _is_number(actual) and _is_number(expected):
            return float(actual) == float(expected), actual, False
        return actual == expected, actual, False

    if op == "!=":
        if isinstance(actual, bool) != isinstance(expected, bool):
            return True, actual, False
        if _is_number(actual) and _is_number(expected):
            return float(actual) != float(expected), actual, False
        return actual != expected, actual, False

    if op in (">", ">=", "<", "<="):
        if not (_is_number(actual) and _is_number(expected)):
            return False, actual, False
        lhs = float(actual)
        rhs = float(expected)
        if op == ">":
            return lhs > rhs, actual, False
        if op == ">=":
            return lhs >= rhs, actual, False
        if op == "<":
            return lhs < rhs, actual, False
        return lhs <= rhs, actual, False

    if op in ("in", "not_in"):
        if not isinstance(expected, list):
            return False, actual, False
        if isinstance(actual, (list, dict, set)):
            return False, actual, False
        contained = any(
            (
                (float(actual) == float(item))
                if (_is_number(actual) and _is_number(item))
                else (isinstance(actual, bool) == isinstance(item, bool) and actual == item)
            )
            for item in expected
        )
        return (contained if op == "in" else not contained), actual, False

    raise ValueError(f"Unsupported operator: {op}")


def _evaluate_node(
    node: ConditionNode,
    transaction: Mapping[str, Any],
    path: str,
    fired: list[ConditionTrace],
    failed: list[ConditionTrace],
) -> ConditionTrace:
    """Recursively evaluate a ConditionNode and collect trace information."""
    if isinstance(node, LeafCondition):
        matched, actual, missing = _eval_leaf(node, transaction)
        expr = f"{node.field} {node.op} {node.value!r}"
        trace = ConditionTrace(
            node_type="leaf",
            path=path,
            matched=matched,
            expression=expr,
            field=node.field,
            op=node.op,
            expected=node.value,
            actual=actual,
            missing_field=missing,
        )
        if matched:
            fired.append(trace)
        else:
            failed.append(trace)
        return trace

    if isinstance(node, AllNode):
        children = [
            _evaluate_node(child, transaction, f"{path}.all[{idx}]", fired, failed)
            for idx, child in enumerate(node.all)
        ]
        matched = all(child.matched for child in children)
        return ConditionTrace(
            node_type="all",
            path=path,
            matched=matched,
            expression=f"ALL({len(children)} conditions)",
            children=children,
        )

    if isinstance(node, AnyNode):
        children = [
            _evaluate_node(child, transaction, f"{path}.any[{idx}]", fired, failed)
            for idx, child in enumerate(node.any)
        ]
        matched = any(child.matched for child in children)
        return ConditionTrace(
            node_type="any",
            path=path,
            matched=matched,
            expression=f"ANY({len(children)} conditions)",
            children=children,
        )

    if isinstance(node, NotNode):
        child_trace = _evaluate_node(node.not_, transaction, f"{path}.not", fired, failed)
        matched = not child_trace.matched
        trace = ConditionTrace(
            node_type="not",
            path=path,
            matched=matched,
            expression=f"NOT ({child_trace.expression})",
            children=[child_trace],
        )
        if matched:
            fired.append(trace)
        return trace

    raise TypeError(f"Unsupported condition node type: {type(node)!r}")


def explain(rule: Rule, transaction: Mapping[str, Any]) -> RuleExplanation:
    """Evaluate a Rule against a transaction dict and return a full explanation.

    Args:
        rule: Validated Rule DSL instance.
        transaction: Transaction attributes keyed by whitelisted field names.

    Returns:
        RuleExplanation containing match status, action (if matched), fired and
        failed condition traces, and the full evaluation tree.
    """
    fired: list[ConditionTrace] = []
    failed: list[ConditionTrace] = []
    tree = _evaluate_node(rule.when, transaction, "when", fired, failed)
    action: ActionType | None = rule.then.action if tree.matched else None
    return RuleExplanation(
        rule_id=rule.rule_id,
        rule_version=rule.version,
        matched=tree.matched,
        action=action,
        fired_conditions=fired,
        failed_conditions=failed,
        fired_expressions=[item.expression for item in fired],
        tree=tree,
    )


def _eval_bool(node: ConditionNode, transaction: Mapping[str, Any]) -> bool:
    """Fast pure-Python boolean evaluator without allocating trace objects."""
    if isinstance(node, LeafCondition):
        matched, _, _ = _eval_leaf(node, transaction)
        return matched
    if isinstance(node, AllNode):
        return all(_eval_bool(child, transaction) for child in node.all)
    if isinstance(node, AnyNode):
        return any(_eval_bool(child, transaction) for child in node.any)
    if isinstance(node, NotNode):
        return not _eval_bool(node.not_, transaction)
    raise TypeError(f"Unsupported condition node type: {type(node)!r}")


def evaluate(
    rule: Rule,
    transaction: Mapping[str, Any],
    *,
    default_action: ActionType | None = None,
) -> ActionType | None:
    """Evaluate a Rule against a transaction dict and return the resulting action.

    Args:
        rule: Validated Rule DSL instance.
        transaction: Transaction attributes keyed by whitelisted field names.
        default_action: Optional fallback action when the rule does not match.

    Returns:
        The rule's consequent action if its condition tree matches, otherwise
        ``default_action`` (defaults to ``None``).
    """
    if _eval_bool(rule.when, transaction):
        return rule.then.action
    return default_action


class RuleEngine:
    """Stateless wrapper around the deterministic rule evaluation functions."""

    @staticmethod
    def evaluate(
        rule: Rule,
        transaction: Mapping[str, Any],
        *,
        default_action: ActionType | None = None,
    ) -> ActionType | None:
        """Evaluate a single rule against a transaction."""
        return evaluate(rule, transaction, default_action=default_action)

    @staticmethod
    def explain(rule: Rule, transaction: Mapping[str, Any]) -> RuleExplanation:
        """Return a detailed condition-firing explanation for a transaction."""
        return explain(rule, transaction)
