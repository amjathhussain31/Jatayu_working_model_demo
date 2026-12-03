"""LangGraph subgraph implementing the Author -> Validate -> Retry loop."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Literal, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from app.agents.rule_author import author_rule, is_fault_injection_enabled
from app.llm.client import LLMClient
from app.rules.validator import validate_rule
from app.schemas.obligation import Obligation
from app.schemas.reports import ValidationResult
from app.schemas.rule import Rule

logger = logging.getLogger(__name__)

DEFAULT_MAX_ITERATIONS = 3


class AuthorValidateState(TypedDict, total=False):
    """State passed through the author -> validator LangGraph subgraph."""

    obligation: Obligation
    existing_rule: Rule | None
    draft_rule: Rule | None
    validation_result: ValidationResult | None
    iteration: int
    max_iterations: int
    inject_fault: bool | None
    feedback: list[str]
    status: Literal["IN_PROGRESS", "RETRY", "VALIDATED", "FAILED"]
    logs: list[dict[str, Any]]


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def build_author_validate_graph(
    *,
    llm_client: LLMClient | None = None,
) -> CompiledStateGraph:
    """Build and compile the LangGraph subgraph: author -> validator -> retry/END.

    Args:
        llm_client: Optional shared ``LLMClient`` used by the author node.

    Returns:
        Compiled LangGraph subgraph ready for invocation or composition.
    """

    def author_node(state: AuthorValidateState) -> dict[str, Any]:
        """Draft or revise a Rule DSL candidate from the obligation and prior feedback."""
        next_iter = int(state.get("iteration", 0)) + 1
        feedback = list(state.get("feedback") or [])
        inject_flag = state.get("inject_fault")
        fault_will_inject = (
            next_iter == 1
            and not feedback
            and is_fault_injection_enabled(inject_flag)
        )

        draft = author_rule(
            obligation=state["obligation"],
            existing_rule=state.get("existing_rule"),
            iteration=next_iter,
            validation_feedback=feedback,
            inject_fault=inject_flag,
            llm_client=llm_client,
        )

        logs = list(state.get("logs") or [])
        log_entry = {
            "timestamp": _utc_now(),
            "iteration": next_iter,
            "phase": "author",
            "rule_id": draft.rule_id,
            "rule_version": draft.version,
            "rule_status": draft.status,
            "fault_injected": fault_will_inject,
            "feedback_count": len(feedback),
        }
        logs.append(log_entry)
        logger.info("Author iteration %d produced %s v%d (fault_injected=%s)", next_iter, draft.rule_id, draft.version, fault_will_inject)

        return {
            "draft_rule": draft,
            "iteration": next_iter,
            "status": "IN_PROGRESS",
            "logs": logs,
        }

    def validator_node(state: AuthorValidateState) -> dict[str, Any]:
        """Run deterministic schema, source, contradiction, and boundary matrix checks."""
        draft = state["draft_rule"]
        assert draft is not None
        iteration = int(state.get("iteration", 1))
        max_iters = int(state.get("max_iterations", DEFAULT_MAX_ITERATIONS))

        result = validate_rule(
            draft,
            obligation=state["obligation"],
            existing_rule=state.get("existing_rule"),
        )

        logs = list(state.get("logs") or [])
        if result.passed:
            validated_rule = draft.model_copy(update={"status": "VALIDATED"})
            new_status: Literal["VALIDATED", "RETRY", "FAILED"] = "VALIDATED"
            next_feedback: list[str] = []
        else:
            validated_rule = draft.model_copy(update={"status": "DRAFT"})
            new_status = "RETRY" if iteration < max_iters else "FAILED"
            next_feedback = list(result.errors)

        boundary_check = next((c for c in result.checks if c.name == "boundary_matrix"), None)
        test_cases = boundary_check.details.get("test_cases", []) if boundary_check else []

        log_entry = {
            "timestamp": _utc_now(),
            "iteration": iteration,
            "phase": "validator",
            "rule_id": result.rule_id,
            "rule_version": result.rule_version,
            "draft_rule": validated_rule.model_dump(mode="json", by_alias=True),
            "passed": result.passed,
            "loop_status": new_status,
            "errors": list(result.errors),
            "failing_cases": [fc.model_dump() for fc in result.failing_cases],
            "test_cases": test_cases,
        }
        logs.append(log_entry)
        logger.info(
            "Validator iteration %d: passed=%s loop_status=%s failures=%d",
            iteration,
            result.passed,
            new_status,
            len(result.failing_cases),
        )

        return {
            "draft_rule": validated_rule,
            "validation_result": result,
            "feedback": next_feedback,
            "status": new_status,
            "logs": logs,
        }

    def route_after_validation(state: AuthorValidateState) -> Literal["author", "__end__"]:
        """Route back to author if validation failed under max_iterations, else end."""
        result = state.get("validation_result")
        iteration = int(state.get("iteration", 1))
        max_iters = int(state.get("max_iterations", DEFAULT_MAX_ITERATIONS))
        if result is not None and result.passed:
            return "__end__"
        if iteration < max_iters:
            return "author"
        return "__end__"

    graph = StateGraph(AuthorValidateState)
    graph.add_node("author", author_node)
    graph.add_node("validator", validator_node)
    graph.add_edge(START, "author")
    graph.add_edge("author", "validator")
    graph.add_conditional_edges(
        "validator",
        route_after_validation,
        {"author": "author", "__end__": END},
    )
    return graph.compile()


def run_author_validate_loop(
    obligation: Obligation,
    existing_rule: Rule | None = None,
    *,
    max_iterations: int = DEFAULT_MAX_ITERATIONS,
    inject_fault: bool | None = None,
    llm_client: LLMClient | None = None,
) -> AuthorValidateState:
    """Execute the author-validate LangGraph loop for a single Obligation."""
    app = build_author_validate_graph(llm_client=llm_client)
    initial_state: AuthorValidateState = {
        "obligation": obligation,
        "existing_rule": existing_rule,
        "draft_rule": None,
        "validation_result": None,
        "iteration": 0,
        "max_iterations": max_iterations,
        "inject_fault": inject_fault,
        "feedback": [],
        "status": "IN_PROGRESS",
        "logs": [],
    }
    return app.invoke(initial_state)  # type: ignore[return-value]
