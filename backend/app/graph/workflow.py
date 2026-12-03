"""Main LangGraph compliance workflow:

intake -> extract -> map -> author/validate loop -> backtest -> impact
-> HUMAN APPROVAL (LangGraph interrupt + SQLite checkpointer) -> record approval.
"""

from __future__ import annotations

import sqlite3
import uuid
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command, interrupt

from app.agents.extractor import (
    DEFAULT_BANK_PROFILE_PATH,
    extract_obligations,
    load_bank_profile,
)
from app.agents.impact_analyst import analyze_backtest_impact
from app.agents.policy_mapper import (
    DEFAULT_EXISTING_RULES_PATH,
    DEFAULT_POLICIES_DIR,
    PolicyEmbeddingIndex,
    load_existing_rules,
    map_obligations,
)
from app.backtest.runner import DEFAULT_SYNTHETIC_CSV_PATH, run_backtest
from app.db.store import AuditActor, SQLiteStore
from app.graph.author_validate_loop import build_author_validate_graph
from app.ingest.parser import (
    SUSPICIOUS_INSTRUCTION_FLAG,
    detect_suspicious_instructions,
    parse_circular_pdf,
)
from app.llm.client import LLMClient
from app.rules.validator import validate_rule
from app.schemas.clause import Clause
from app.schemas.mapping import MappingResult
from app.schemas.obligation import Obligation
from app.schemas.reports import BacktestReport
from app.schemas.rule import Rule

EventCallback = Callable[[str, dict[str, Any]], None]


class WorkflowState(TypedDict, total=False):
    """JSON-serializable state persisted across the main compliance workflow."""

    run_id: str
    pdf_path: str
    circular_id: str | None
    bank_profile_path: str
    existing_rules_path: str
    policies_dir: str
    synthetic_csv_path: str
    inject_fault: bool | None

    clauses: list[dict[str, Any]]
    injection_warnings: list[dict[str, Any]]
    obligations: list[dict[str, Any]]
    supported_obligations: list[dict[str, Any]]
    unsupported_obligations: list[dict[str, Any]]
    mappings: list[dict[str, Any]]
    target_obligation: dict[str, Any] | None
    existing_rule: dict[str, Any] | None

    draft_rule: dict[str, Any] | None
    validation_result: dict[str, Any] | None
    loop_logs: list[dict[str, Any]]
    reviewer_feedback: list[str]
    rejection_history: list[dict[str, Any]]

    backtest_report: dict[str, Any] | None
    impact_summary: dict[str, Any] | None

    approval: dict[str, Any] | None
    approval_decision_action: str | None
    status: Literal["RUNNING", "AWAITING_APPROVAL", "APPROVED", "FAILED"]
    current_step: str
    error: str | None


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ComplianceWorkflowRunner:
    """Orchestrates and checkpoints the Circular-to-Live-Rule LangGraph workflow."""

    def __init__(
        self,
        *,
        store: SQLiteStore | None = None,
        llm_client: LLMClient | None = None,
        event_callback: EventCallback | None = None,
    ) -> None:
        self.store = store or SQLiteStore()
        self.store.seed_baseline_rules()
        self.llm_client = llm_client or LLMClient()
        self.event_callback = event_callback
        self._conn = sqlite3.connect(
            str(self.store.db_path),
            timeout=30.0,
            check_same_thread=False,
        )
        self.checkpointer = SqliteSaver(self._conn)
        self.graph: CompiledStateGraph = self._build_graph()

    def close(self) -> None:
        """Close the underlying SQLite checkpointer connection."""
        self._conn.close()

    def _emit_and_persist(
        self,
        *,
        run_id: str,
        step: str,
        actor: AuditActor,
        summary: str,
        status: str,
        state_snapshot: dict[str, Any],
        actor_id: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.store.create_or_update_run(
            run_id=run_id,
            circular_id=state_snapshot.get("circular_id"),
            pdf_path=state_snapshot["pdf_path"],
            status=status,
            current_step=step,
            state=state_snapshot,
        )
        audit_entry = self.store.append_audit_log(
            run_id=run_id,
            step=step,
            actor=actor,
            actor_id=actor_id,
            summary=summary,
            details=details,
        )
        if self.event_callback is not None:
            self.event_callback(
                run_id,
                {
                    "event": "step",
                    "step": step,
                    "status": status,
                    "actor": actor,
                    "actor_id": audit_entry["actor_id"],
                    "summary": summary,
                    "timestamp": audit_entry["timestamp"],
                    "details": details or {},
                },
            )

    def _build_graph(self) -> CompiledStateGraph:
        author_validate_subgraph = build_author_validate_graph(llm_client=self.llm_client)

        def intake_node(state: WorkflowState) -> dict[str, Any]:
            """Parse circular PDF into clauses, detect injection text, and persist intake state."""
            run_id = state["run_id"]
            clauses = parse_circular_pdf(state["pdf_path"])
            circular_id = clauses[0].circular_id if clauses else Path(state["pdf_path"]).stem
            clauses_dicts = [c.model_dump(mode="json") for c in clauses]
            injection_warnings = detect_suspicious_instructions(clauses)

            merged = {
                **state,
                "circular_id": circular_id,
                "clauses": clauses_dicts,
                "injection_warnings": injection_warnings,
                "status": "RUNNING",
                "current_step": "intake",
            }
            self.store.create_or_update_run(
                run_id=run_id,
                circular_id=circular_id,
                pdf_path=state["pdf_path"],
                status="RUNNING",
                current_step="intake",
                state=merged,
            )
            self.store.save_clauses(run_id, clauses)
            summary = f"Extracted {len(clauses)} clauses from {circular_id}."
            if injection_warnings:
                summary += f" WARNING: {SUSPICIOUS_INSTRUCTION_FLAG} ({len(injection_warnings)} clause(s))."
            self._emit_and_persist(
                run_id=run_id,
                step="intake",
                actor="CODE",
                summary=summary,
                status="RUNNING",
                state_snapshot=merged,
                details={
                    "circular_id": circular_id,
                    "clause_count": len(clauses),
                    "injection_warnings": injection_warnings,
                },
            )
            return {
                "circular_id": circular_id,
                "clauses": clauses_dicts,
                "injection_warnings": injection_warnings,
                "status": "RUNNING",
                "current_step": "intake",
            }

        def extract_node(state: WorkflowState) -> dict[str, Any]:
            """Extract Obligation objects and segregate unsupported obligations."""
            run_id = state["run_id"]
            clauses = [Clause.model_validate(c) for c in state.get("clauses", [])]
            bank_profile = load_bank_profile(state["bank_profile_path"])
            obligations = extract_obligations(clauses, bank_profile, llm_client=self.llm_client)

            supported = [ob for ob in obligations if ob.supported]
            unsupported = [ob for ob in obligations if not ob.supported]

            all_dicts = [ob.model_dump(mode="json") for ob in obligations]
            sup_dicts = [ob.model_dump(mode="json") for ob in supported]
            unsup_dicts = [ob.model_dump(mode="json") for ob in unsupported]

            self.store.upsert_obligations(run_id=run_id, obligations=obligations)
            merged = {
                **state,
                "obligations": all_dicts,
                "supported_obligations": sup_dicts,
                "unsupported_obligations": unsup_dicts,
                "current_step": "extract",
            }
            self._emit_and_persist(
                run_id=run_id,
                step="extract",
                actor="AI",
                summary=(
                    f"Extracted {len(obligations)} obligations: {len(supported)} supported, "
                    f"{len(unsupported)} unsupported (skipped from authoring)."
                ),
                status="RUNNING",
                state_snapshot=merged,
                details={"supported_count": len(supported), "unsupported_count": len(unsupported)},
            )
            return {
                "obligations": all_dicts,
                "supported_obligations": sup_dicts,
                "unsupported_obligations": unsup_dicts,
                "current_step": "extract",
            }

        def map_node(state: WorkflowState) -> dict[str, Any]:
            """Map supported obligations against policies and existing rules."""
            run_id = state["run_id"]
            all_obs = [Obligation.model_validate(o) for o in state.get("obligations", [])]
            sup_obs = [Obligation.model_validate(o) for o in state.get("supported_obligations", [])]
            existing_rules = load_existing_rules(state["existing_rules_path"])
            policy_index = PolicyEmbeddingIndex.from_directory(state["policies_dir"])

            mappings: list[MappingResult] = map_obligations(
                sup_obs,
                existing_rules=existing_rules,
                policy_index=policy_index,
                llm_client=self.llm_client,
            )
            mappings_dicts = [m.model_dump(mode="json") for m in mappings]
            self.store.upsert_obligations(run_id=run_id, obligations=all_obs, mappings=mappings)

            # Pick the primary supported obligation requiring authoring (prefer CHANGE, then NEW)
            mapping_by_id = {m.obligation_id: m for m in mappings}
            target_ob: Obligation | None = None
            for desired in ("CHANGE", "NEW"):
                for ob in sup_obs:
                    m = mapping_by_id.get(ob.obligation_id)
                    if m is not None and m.status == desired:
                        target_ob = ob
                        break
                if target_ob is not None:
                    break
            if target_ob is None and sup_obs:
                target_ob = sup_obs[0]

            matched_rule: Rule | None = None
            if target_ob is not None:
                m = mapping_by_id.get(target_ob.obligation_id)
                if m and m.affects_rule:
                    matched_rule = next((r for r in existing_rules if r.rule_id == m.affects_rule), None)
            if matched_rule is None and existing_rules:
                matched_rule = existing_rules[0]

            target_dict = target_ob.model_dump(mode="json") if target_ob else None
            existing_dict = matched_rule.model_dump(mode="json", by_alias=True) if matched_rule else None

            merged = {
                **state,
                "mappings": mappings_dicts,
                "target_obligation": target_dict,
                "existing_rule": existing_dict,
                "current_step": "map",
            }
            self._emit_and_persist(
                run_id=run_id,
                step="map",
                actor="AI",
                summary=f"Mapped {len(mappings)} supported obligations against policies and existing rules.",
                status="RUNNING",
                state_snapshot=merged,
                details={"mappings": mappings_dicts},
            )
            return {
                "mappings": mappings_dicts,
                "target_obligation": target_dict,
                "existing_rule": existing_dict,
                "current_step": "map",
            }

        def author_validate_node(state: WorkflowState) -> dict[str, Any]:
            """Invoke the author-validate LangGraph subgraph and log every iteration."""
            run_id = state["run_id"]
            target_raw = state.get("target_obligation")
            if target_raw is None:
                merged = {
                    **state,
                    "status": "FAILED",
                    "current_step": "author_validate",
                    "error": "No supported actionable obligation found for rule authoring.",
                }
                self._emit_and_persist(
                    run_id=run_id,
                    step="author_validate",
                    actor="CODE",
                    summary="Skipped authoring: no supported actionable obligation found.",
                    status="FAILED",
                    state_snapshot=merged,
                )
                return {
                    "status": "FAILED",
                    "current_step": "author_validate",
                    "error": merged["error"],
                }

            target_ob = Obligation.model_validate(target_raw)
            existing_raw = state.get("existing_rule")
            existing_rule = Rule.model_validate(existing_raw) if existing_raw else None
            reviewer_feedback = list(state.get("reviewer_feedback") or [])

            sub_result = author_validate_subgraph.invoke(
                {
                    "obligation": target_ob,
                    "existing_rule": existing_rule,
                    "draft_rule": None,
                    "validation_result": None,
                    "iteration": 0,
                    "max_iterations": 3,
                    "inject_fault": state.get("inject_fault") if not reviewer_feedback else False,
                    "feedback": reviewer_feedback,
                    "status": "IN_PROGRESS",
                    "logs": [],
                }
            )

            draft_rule: Rule = sub_result["draft_rule"]
            # Hard Rule 4: validator never approves; ensure status is at most VALIDATED.
            if draft_rule.status == "APPROVED":
                draft_rule = draft_rule.model_copy(update={"status": "VALIDATED"})

            val_res = sub_result["validation_result"]
            loop_logs = list(state.get("loop_logs") or []) + list(sub_result.get("logs") or [])

            # Record author/validator iterations in append-only audit log
            for entry in sub_result.get("logs", []):
                if entry.get("phase") == "author":
                    self.store.append_audit_log(
                        run_id=run_id,
                        step="author",
                        actor="AI",
                        summary=(
                            f"Author iteration {entry['iteration']} drafted {entry['rule_id']} "
                            f"v{entry['rule_version']} (fault_injected={entry['fault_injected']})."
                        ),
                        details=entry,
                    )
                elif entry.get("phase") == "validator":
                    self.store.append_audit_log(
                        run_id=run_id,
                        step="validator",
                        actor="CODE",
                        summary=(
                            f"Validator iteration {entry['iteration']} for {entry['rule_id']}: "
                            f"passed={entry['passed']}."
                        ),
                        details=entry,
                    )

            self.store.save_rule_version(run_id=run_id, rule=draft_rule)
            all_obs = [Obligation.model_validate(o) for o in state.get("obligations", [])]
            self.store.upsert_obligations(
                run_id=run_id,
                obligations=all_obs,
                linked_rules={target_ob.obligation_id: (draft_rule.rule_id, draft_rule.version)},
            )

            draft_dict = draft_rule.model_dump(mode="json", by_alias=True)
            val_dict = val_res.model_dump(mode="json") if val_res else None
            passed = bool(val_res and val_res.passed)
            next_status: Literal["RUNNING", "FAILED"] = "RUNNING" if passed else "FAILED"

            merged = {
                **state,
                "draft_rule": draft_dict,
                "validation_result": val_dict,
                "loop_logs": loop_logs,
                "reviewer_feedback": [],
                "status": next_status,
                "current_step": "author_validate",
                "error": None if passed else "Rule failed deterministic validation after max iterations.",
            }
            self._emit_and_persist(
                run_id=run_id,
                step="author_validate",
                actor="CODE",
                summary=(
                    f"Rule {draft_rule.rule_id} v{draft_rule.version} marked VALIDATED."
                    if passed
                    else f"Rule {draft_rule.rule_id} v{draft_rule.version} failed validation."
                ),
                status=next_status,
                state_snapshot=merged,
                details={"passed": passed, "iterations": sub_result.get("iteration", 1)},
            )
            return {
                "draft_rule": draft_dict,
                "validation_result": val_dict,
                "loop_logs": loop_logs,
                "reviewer_feedback": [],
                "status": next_status,
                "current_step": "author_validate",
                "error": merged["error"],
            }

        def backtest_node(state: WorkflowState) -> dict[str, Any]:
            """Replay synthetic transactions through baseline and validated candidate rules."""
            run_id = state["run_id"]
            old_rule = Rule.model_validate(state["existing_rule"])
            new_rule = Rule.model_validate(state["draft_rule"])
            report: BacktestReport = run_backtest(
                old_rule,
                new_rule,
                csv_path=state["synthetic_csv_path"],
            )
            report_dict = report.model_dump(mode="json")
            merged = {**state, "backtest_report": report_dict, "current_step": "backtest"}
            self._emit_and_persist(
                run_id=run_id,
                step="backtest",
                actor="CODE",
                summary=(
                    f"Replayed {report.total_transactions:,} SYNTHETIC transactions: "
                    f"{report.prompts_removed:,} AFA prompts removed ({report.impacted_pct}%)."
                ),
                status="RUNNING",
                state_snapshot=merged,
                details={"data_label": report.data_label, "prompts_removed": report.prompts_removed},
            )
            return {"backtest_report": report_dict, "current_step": "backtest"}

        def impact_node(state: WorkflowState) -> dict[str, Any]:
            """Generate and number-verify the 4-sentence synthetic impact summary."""
            run_id = state["run_id"]
            report = BacktestReport.model_validate(state["backtest_report"])
            impact = analyze_backtest_impact(report, llm_client=self.llm_client)
            impact_dict = impact.model_dump(mode="json")
            merged = {**state, "impact_summary": impact_dict, "current_step": "impact"}
            self._emit_and_persist(
                run_id=run_id,
                step="impact",
                actor="AI",
                summary=(
                    f"Generated verified 4-sentence SYNTHETIC impact summary "
                    f"(verified_numbers={impact.verified_numbers}, used_fallback={impact.used_fallback})."
                ),
                status="RUNNING",
                state_snapshot=merged,
                details=impact_dict,
            )
            return {"impact_summary": impact_dict, "current_step": "impact"}

        def human_approval_node(state: WorkflowState) -> dict[str, Any]:
            """Pause via LangGraph interrupt until a human approves or rejects via resume."""
            run_id = state["run_id"]
            draft_dict = state["draft_rule"] or {}

            existing_run = self.store.get_run(run_id)
            if existing_run is None or existing_run["status"] != "AWAITING_APPROVAL":
                merged = {**state, "status": "AWAITING_APPROVAL", "current_step": "human_approval"}
                self._emit_and_persist(
                    run_id=run_id,
                    step="human_approval",
                    actor="CODE",
                    summary=(
                        f"Paused at HUMAN APPROVAL for {draft_dict.get('rule_id')} "
                        f"v{draft_dict.get('version')}."
                    ),
                    status="AWAITING_APPROVAL",
                    state_snapshot=merged,
                )

            decision = interrupt(
                {
                    "run_id": run_id,
                    "rule_id": draft_dict.get("rule_id"),
                    "rule_version": draft_dict.get("version"),
                    "status": "AWAITING_APPROVAL",
                    "impact_summary": state.get("impact_summary"),
                }
            )

            if not isinstance(decision, dict):
                raise ValueError("Resume payload for human_approval must be a dictionary")

            action = str(decision.get("action") or "").strip().lower()
            reviewer_id = str(decision.get("reviewer_id") or "").strip()
            comment = str(decision.get("comment") or "").strip()

            if not reviewer_id:
                raise ValueError("reviewer_id is required for human approval/rejection")

            if action == "approve":
                approval_payload = {
                    "approved": True,
                    "reviewer_id": reviewer_id,
                    "comment": comment,
                    "approved_at": _utc_now(),
                }
                return {
                    "approval": approval_payload,
                    "approval_decision_action": "approve",
                    "current_step": "record_approval",
                }

            if action == "reject":
                if not comment:
                    raise ValueError("comment is required when rejecting a rule")
                rejection_entry = {
                    "reviewer_id": reviewer_id,
                    "comment": comment,
                    "rejected_at": _utc_now(),
                }
                history = list(state.get("rejection_history") or []) + [rejection_entry]
                # Reset draft status to DRAFT before looping back to author
                reset_draft = dict(draft_dict)
                reset_draft["status"] = "DRAFT"
                merged = {
                    **state,
                    "draft_rule": reset_draft,
                    "rejection_history": history,
                    "reviewer_feedback": [f"Reviewer {reviewer_id} rejected draft: {comment}"],
                    "approval": None,
                    "status": "RUNNING",
                    "current_step": "author_validate",
                }
                self._emit_and_persist(
                    run_id=run_id,
                    step="human_approval",
                    actor="HUMAN",
                    actor_id=reviewer_id,
                    summary=f"Rejected by HUMAN reviewer {reviewer_id}: {comment}",
                    status="RUNNING",
                    state_snapshot=merged,
                    details=rejection_entry,
                )
                return {
                    "draft_rule": reset_draft,
                    "rejection_history": history,
                    "reviewer_feedback": [f"Reviewer {reviewer_id} rejected draft: {comment}"],
                    "approval": None,
                    "approval_decision_action": "reject",
                    "status": "RUNNING",
                    "current_step": "author_validate",
                }

            raise ValueError(f"Unsupported human approval action: {action!r}")

        def record_approval_node(state: WorkflowState) -> dict[str, Any]:
            """Persist APPROVED rule status and HUMAN approval entry to append-only audit log."""
            run_id = state["run_id"]
            approval = state.get("approval") or {}
            reviewer_id = str(approval.get("reviewer_id") or "").strip()
            if approval.get("approved") is not True or not reviewer_id:
                raise PermissionError("Rule cannot reach APPROVED without explicit HUMAN resume approval")

            draft_rule = Rule.model_validate(state["draft_rule"])
            approved_rule = draft_rule.model_copy(update={"status": "APPROVED"})
            approved_dict = approved_rule.model_dump(mode="json", by_alias=True)

            self.store.save_rule_version(
                run_id=run_id,
                rule=approved_rule,
                approved_by=reviewer_id,
            )

            merged = {
                **state,
                "draft_rule": approved_dict,
                "status": "APPROVED",
                "current_step": "record_approval",
            }
            self._emit_and_persist(
                run_id=run_id,
                step="record_approval",
                actor="HUMAN",
                actor_id=reviewer_id,
                summary=(
                    f"Rule {approved_rule.rule_id} v{approved_rule.version} APPROVED "
                    f"by HUMAN reviewer {reviewer_id}."
                ),
                status="APPROVED",
                state_snapshot=merged,
                details=approval,
            )
            return {
                "draft_rule": approved_dict,
                "status": "APPROVED",
                "current_step": "record_approval",
            }

        def route_after_author_validate(state: WorkflowState) -> Literal["backtest", "__end__"]:
            """Proceed to backtest only when rule validation passed."""
            if state.get("status") == "FAILED" or state.get("draft_rule") is None:
                return "__end__"
            return "backtest"

        def route_after_human_approval(state: WorkflowState) -> Literal["record_approval", "author_validate"]:
            """Route approved runs to record_approval and rejected runs back to author_validate."""
            if state.get("approval_decision_action") == "reject":
                return "author_validate"
            return "record_approval"

        graph = StateGraph(WorkflowState)
        graph.add_node("intake", intake_node)
        graph.add_node("extract", extract_node)
        graph.add_node("map", map_node)
        graph.add_node("author_validate", author_validate_node)
        graph.add_node("backtest", backtest_node)
        graph.add_node("impact", impact_node)
        graph.add_node("human_approval", human_approval_node)
        graph.add_node("record_approval", record_approval_node)

        graph.add_edge(START, "intake")
        graph.add_edge("intake", "extract")
        graph.add_edge("extract", "map")
        graph.add_edge("map", "author_validate")
        graph.add_conditional_edges(
            "author_validate",
            route_after_author_validate,
            {"backtest": "backtest", "__end__": END},
        )
        graph.add_edge("backtest", "impact")
        graph.add_edge("impact", "human_approval")
        graph.add_conditional_edges(
            "human_approval",
            route_after_human_approval,
            {"record_approval": "record_approval", "author_validate": "author_validate"},
        )
        graph.add_edge("record_approval", END)

        return graph.compile(checkpointer=self.checkpointer)

    def start_run(
        self,
        *,
        pdf_path: Path | str,
        run_id: str | None = None,
        bank_profile_path: Path | str = DEFAULT_BANK_PROFILE_PATH,
        existing_rules_path: Path | str = DEFAULT_EXISTING_RULES_PATH,
        policies_dir: Path | str = DEFAULT_POLICIES_DIR,
        synthetic_csv_path: Path | str = DEFAULT_SYNTHETIC_CSV_PATH,
        inject_fault: bool | None = None,
    ) -> dict[str, Any]:
        """Start a compliance workflow run and pause at human approval interrupt."""
        resolved_run_id = run_id or f"run-{uuid.uuid4().hex[:10]}"
        initial_state: WorkflowState = {
            "run_id": resolved_run_id,
            "pdf_path": str(Path(pdf_path)),
            "circular_id": None,
            "bank_profile_path": str(Path(bank_profile_path)),
            "existing_rules_path": str(Path(existing_rules_path)),
            "policies_dir": str(Path(policies_dir)),
            "synthetic_csv_path": str(Path(synthetic_csv_path)),
            "inject_fault": inject_fault,
            "clauses": [],
            "injection_warnings": [],
            "obligations": [],
            "supported_obligations": [],
            "unsupported_obligations": [],
            "mappings": [],
            "target_obligation": None,
            "existing_rule": None,
            "draft_rule": None,
            "validation_result": None,
            "loop_logs": [],
            "reviewer_feedback": [],
            "rejection_history": [],
            "backtest_report": None,
            "impact_summary": None,
            "approval": None,
            "approval_decision_action": None,
            "status": "RUNNING",
            "current_step": "intake",
            "error": None,
        }
        self.store.create_or_update_run(
            run_id=resolved_run_id,
            circular_id=None,
            pdf_path=initial_state["pdf_path"],
            status="RUNNING",
            current_step="intake",
            state=dict(initial_state),
        )
        config = {"configurable": {"thread_id": resolved_run_id}}
        self.graph.invoke(initial_state, config=config)
        run_record = self.store.get_run(resolved_run_id)
        assert run_record is not None
        return run_record

    def approve_run(
        self,
        *,
        run_id: str,
        reviewer_id: str,
        comment: str = "",
    ) -> dict[str, Any]:
        """Resume a paused run via LangGraph Command(resume=...) and record HUMAN approval."""
        if not reviewer_id or not reviewer_id.strip():
            raise ValueError("reviewer_id is required to approve a run")
        run_record = self.store.get_run(run_id)
        if run_record is None:
            raise KeyError(f"Run not found: {run_id}")
        if run_record["status"] != "AWAITING_APPROVAL":
            raise ValueError(f"Run {run_id} is not awaiting approval (status={run_record['status']})")

        config = {"configurable": {"thread_id": run_id}}
        self.graph.invoke(
            Command(
                resume={
                    "action": "approve",
                    "reviewer_id": reviewer_id.strip(),
                    "comment": comment.strip(),
                }
            ),
            config=config,
        )
        updated = self.store.get_run(run_id)
        assert updated is not None
        return updated

    def edit_run_rule(
        self,
        *,
        run_id: str,
        reviewer_id: str,
        edited_rule: dict[str, Any],
        comment: str = "",
    ) -> dict[str, Any]:
        """Allow a human reviewer to edit the draft rule, re-validate, and re-run backtest/impact."""
        if not reviewer_id or not reviewer_id.strip():
            raise ValueError("reviewer_id is required to edit a rule")
        run_record = self.store.get_run(run_id)
        if run_record is None:
            raise KeyError(f"Run not found: {run_id}")
        if run_record["status"] != "AWAITING_APPROVAL":
            raise ValueError(f"Run {run_id} is not awaiting approval (status={run_record['status']})")

        state = dict(run_record["state"])
        target_ob = Obligation.model_validate(state["target_obligation"])
        old_rule = Rule.model_validate(state["existing_rule"])

        candidate_dict = dict(edited_rule)
        candidate_dict["status"] = "DRAFT"
        val_res = validate_rule(candidate_dict, obligation=target_ob, existing_rule=old_rule)
        if not val_res.passed:
            raise ValueError("; ".join(val_res.errors))

        validated_rule = Rule.model_validate(candidate_dict).model_copy(update={"status": "VALIDATED"})
        report = run_backtest(
            old_rule,
            validated_rule,
            csv_path=state["synthetic_csv_path"],
        )
        impact = analyze_backtest_impact(report, llm_client=self.llm_client)

        self.store.save_rule_version(run_id=run_id, rule=validated_rule)

        validated_dict = validated_rule.model_dump(mode="json", by_alias=True)
        val_dict = val_res.model_dump(mode="json")
        report_dict = report.model_dump(mode="json")
        impact_dict = impact.model_dump(mode="json")

        new_state = {
            **state,
            "draft_rule": validated_dict,
            "validation_result": val_dict,
            "backtest_report": report_dict,
            "impact_summary": impact_dict,
            "status": "AWAITING_APPROVAL",
            "current_step": "human_approval",
        }
        config = {"configurable": {"thread_id": run_id}}
        self.graph.update_state(
            config,
            {
                "draft_rule": validated_dict,
                "validation_result": val_dict,
                "backtest_report": report_dict,
                "impact_summary": impact_dict,
            },
        )
        self._emit_and_persist(
            run_id=run_id,
            step="human_edit",
            actor="HUMAN",
            actor_id=reviewer_id.strip(),
            summary=(
                f"HUMAN reviewer {reviewer_id.strip()} edited {validated_rule.rule_id} "
                f"v{validated_rule.version}; deterministic validation & synthetic backtest re-verified."
                + (f" Note: {comment.strip()}" if comment.strip() else "")
            ),
            status="AWAITING_APPROVAL",
            state_snapshot=new_state,
        )
        updated = self.store.get_run(run_id)
        assert updated is not None
        return updated

    def reject_run(
        self,
        *,
        run_id: str,
        reviewer_id: str,
        comment: str,
    ) -> dict[str, Any]:
        """Resume a paused run with rejection feedback, looping back to author/validate."""
        if not reviewer_id or not reviewer_id.strip():
            raise ValueError("reviewer_id is required to reject a run")
        if not comment or not comment.strip():
            raise ValueError("comment is required when rejecting a run")
        run_record = self.store.get_run(run_id)
        if run_record is None:
            raise KeyError(f"Run not found: {run_id}")
        if run_record["status"] != "AWAITING_APPROVAL":
            raise ValueError(f"Run {run_id} is not awaiting approval (status={run_record['status']})")

        config = {"configurable": {"thread_id": run_id}}
        self.graph.invoke(
            Command(
                resume={
                    "action": "reject",
                    "reviewer_id": reviewer_id.strip(),
                    "comment": comment.strip(),
                }
            ),
            config=config,
        )
        updated = self.store.get_run(run_id)
        assert updated is not None
        return updated

    def edit_run_rule(
        self,
        *,
        run_id: str,
        reviewer_id: str,
        edited_rule: dict[str, Any],
        comment: str = "",
    ) -> dict[str, Any]:
        """Allow a human reviewer to edit the draft rule, re-validate, and re-run backtest/impact."""
        if not reviewer_id or not reviewer_id.strip():
            raise ValueError("reviewer_id is required to edit a rule")
        run_record = self.store.get_run(run_id)
        if run_record is None:
            raise KeyError(f"Run not found: {run_id}")
        if run_record["status"] != "AWAITING_APPROVAL":
            raise ValueError(f"Run {run_id} is not awaiting approval (status={run_record['status']})")

        state = dict(run_record["state"])
        target_ob = Obligation.model_validate(state["target_obligation"])
        old_rule = Rule.model_validate(state["existing_rule"])

        candidate_dict = dict(edited_rule)
        candidate_dict["status"] = "DRAFT"
        val_res = validate_rule(candidate_dict, obligation=target_ob, existing_rule=old_rule)
        if not val_res.passed:
            raise ValueError("; ".join(val_res.errors))

        validated_rule = Rule.model_validate(candidate_dict).model_copy(update={"status": "VALIDATED"})
        report = run_backtest(
            old_rule,
            validated_rule,
            csv_path=state["synthetic_csv_path"],
        )
        impact = analyze_backtest_impact(report, llm_client=self.llm_client)

        self.store.save_rule_version(run_id=run_id, rule=validated_rule)

        validated_dict = validated_rule.model_dump(mode="json", by_alias=True)
        val_dict = val_res.model_dump(mode="json")
        report_dict = report.model_dump(mode="json")
        impact_dict = impact.model_dump(mode="json")

        new_state = {
            **state,
            "draft_rule": validated_dict,
            "validation_result": val_dict,
            "backtest_report": report_dict,
            "impact_summary": impact_dict,
            "status": "AWAITING_APPROVAL",
            "current_step": "human_approval",
        }
        config = {"configurable": {"thread_id": run_id}}
        self.graph.update_state(
            config,
            {
                "draft_rule": validated_dict,
                "validation_result": val_dict,
                "backtest_report": report_dict,
                "impact_summary": impact_dict,
            },
        )
        self._emit_and_persist(
            run_id=run_id,
            step="human_edit",
            actor="HUMAN",
            actor_id=reviewer_id.strip(),
            summary=(
                f"HUMAN reviewer {reviewer_id.strip()} edited {validated_rule.rule_id} "
                f"v{validated_rule.version}; deterministic validation & synthetic backtest re-verified."
                + (f" Note: {comment.strip()}" if comment.strip() else "")
            ),
            status="AWAITING_APPROVAL",
            state_snapshot=new_state,
        )
        updated = self.store.get_run(run_id)
        assert updated is not None
        return updated
