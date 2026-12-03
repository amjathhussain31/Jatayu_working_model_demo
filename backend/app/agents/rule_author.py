"""Rule Author agent that drafts Rule DSL objects from validated Obligations."""

from __future__ import annotations

import json
import os
from typing import Any

from app.llm.client import LLMClient
from app.schemas.obligation import Obligation
from app.schemas.rule import (
    AllNode,
    AnyNode,
    ConditionNode,
    LeafCondition,
    NotNode,
    Rule,
)

AUTHOR_SYSTEM_PROMPT = """You are a compliance rule author translating a regulatory Obligation into the deterministic Rule DSL JSON schema.

RULES:
1. Allowed fields ONLY: `txn_type`, `amount`, `category`, `channel`.
2. Allowed operators ONLY: `==`, `!=`, `>`, `>=`, `<`, `<=`, `in`, `not_in`.
3. Allowed actions ONLY: `REQUIRE_AFA`, `NO_AFA`.
4. Recursive condition tree nodes: `all` (list), `any` (list), `not` (single node), or leaf `{field, op, value}`.
5. Always set `status` to `"DRAFT"` and copy `source` (`circular_id`, `para`, `clause_id`) from the Obligation.
6. If an `existing_rule` is provided and the obligation modifies thresholds for specific categories (e.g. raising an AFA-free limit from 15,000 to 1,00,000 for listed categories), preserve the existing threshold (e.g. > 15000) for all unlisted categories using `not_in` + `any`, and increment `version` by 1.
7. Pay close attention to inclusive vs exclusive thresholds: if `NO_AFA` applies up to `100000` inclusive (`<= 100000`), then `REQUIRE_AFA` triggers strictly above `100000` (`amount > 100000`), NOT `>= 100000`.
8. If `validation_feedback` is provided from a prior failed validation, fix every reported error and failing boundary case."""


def is_fault_injection_enabled(override: bool | None = None) -> bool:
    """Return True if deterministic INJECT_FAULT mode is enabled."""
    if override is not None:
        return override
    return os.environ.get("INJECT_FAULT", "").strip().lower() in ("1", "true", "yes")


def _flip_boundary_op(node: ConditionNode) -> ConditionNode:
    """Recursively flip strict `>` / `<` operators to `>=` / `<=` on `amount` leaves."""
    if isinstance(node, LeafCondition):
        if node.field == "amount":
            if node.op == ">":
                return node.model_copy(update={"op": ">="})
            if node.op == "<":
                return node.model_copy(update={"op": "<="})
            if node.op == "<=":
                return node.model_copy(update={"op": "<"})
        return node
    if isinstance(node, AllNode):
        return AllNode(all=[_flip_boundary_op(c) for c in node.all])
    if isinstance(node, AnyNode):
        return AnyNode(any=[_flip_boundary_op(c) for c in node.any])
    if isinstance(node, NotNode):
        return NotNode(not_=_flip_boundary_op(node.not_))
    return node


def inject_rule_fault(rule: Rule, obligation: Obligation) -> Rule:
    """Deterministically inject a fault into the FIRST draft for demo/testing.

    Applies the obligation's threshold across ALL categories (dropping category
    specificity) and/or uses ``>=`` at the boundary instead of strict ``>``.
    This mutation is done purely in Python code, never via prompting.
    """
    if obligation.threshold is not None and obligation.threshold.field == "amount":
        threshold_val = obligation.threshold.value
        if rule.then.action == "REQUIRE_AFA":
            faulty_when: ConditionNode = AllNode(
                all=[
                    LeafCondition(field="txn_type", op="==", value="recurring"),
                    LeafCondition(field="amount", op=">=", value=threshold_val),
                ]
            )
        else:
            faulty_when = AllNode(
                all=[
                    LeafCondition(field="txn_type", op="==", value="recurring"),
                    LeafCondition(field="amount", op="<", value=threshold_val),
                ]
            )
        return rule.model_copy(update={"when": faulty_when, "status": "DRAFT"})

    return rule.model_copy(update={"when": _flip_boundary_op(rule.when), "status": "DRAFT"})


def build_author_user_prompt(
    obligation: Obligation,
    existing_rule: Rule | None = None,
    validation_feedback: list[str] | None = None,
) -> str:
    """Build deterministic user prompt for drafting or revising a Rule."""
    payload: dict[str, Any] = {
        "obligation": obligation.model_dump(mode="json"),
        "existing_rule": existing_rule.model_dump(mode="json", by_alias=True) if existing_rule else None,
        "validation_feedback": validation_feedback or [],
    }
    return (
        "Draft a valid Rule DSL JSON object for this obligation (fixing any validation_feedback if present).\n\n"
        f"{json.dumps(payload, indent=2, ensure_ascii=False)}"
    )


def author_rule(
    obligation: Obligation,
    existing_rule: Rule | None = None,
    *,
    iteration: int = 1,
    validation_feedback: list[str] | None = None,
    inject_fault: bool | None = None,
    llm_client: LLMClient | None = None,
) -> Rule:
    """Draft a ``DRAFT`` Rule from an Obligation and optional existing Rule.

    Args:
        obligation: Supported Obligation to translate into the Rule DSL.
        existing_rule: Optional existing baseline rule being modified.
        iteration: 1-based authoring attempt counter in the validation loop.
        validation_feedback: Errors and failing boundary cases from previous attempt.
        inject_fault: Optional override for ``INJECT_FAULT`` env flag. When True and
            ``iteration == 1``, deterministically injects a fault into the first draft.
        llm_client: Optional pre-configured ``LLMClient`` instance.

    Returns:
        A ``Rule`` in ``DRAFT`` status with mandatory ``source`` populated.
    """
    client = llm_client or LLMClient()
    user_prompt = build_author_user_prompt(
        obligation=obligation,
        existing_rule=existing_rule,
        validation_feedback=validation_feedback,
    )
    drafted = client.complete_structured(
        system_prompt=AUTHOR_SYSTEM_PROMPT,
        user_prompt=user_prompt,
        response_model=Rule,
    )

    # Enforce Hard Rules 1 & 3 deterministically: always DRAFT and carry obligation source.
    drafted = drafted.model_copy(
        update={
            "status": "DRAFT",
            "source": obligation.source,
        }
    )

    if iteration == 1 and not validation_feedback and is_fault_injection_enabled(inject_fault):
        drafted = inject_rule_fault(drafted, obligation)

    return drafted
