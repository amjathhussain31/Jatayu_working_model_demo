"""Schemas for deterministic validation, synthetic backtesting, and audit logging."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.common import SourceRef
from app.schemas.rule import RuleStatus


class ValidationCheck(BaseModel):
    """Result of an individual deterministic validation check."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(..., min_length=1, description="Check identifier.")
    passed: bool = Field(..., description="Whether this check passed.")
    message: str = Field(..., min_length=1, description="Human-readable check outcome.")
    details: dict[str, Any] = Field(default_factory=dict, description="Optional structured check details.")


class BoundaryFailure(BaseModel):
    """Exact failing test case captured during deterministic boundary validation."""

    model_config = ConfigDict(extra="forbid")

    label: str = Field(..., min_length=1, description="Human-readable case label.")
    inputs: dict[str, Any] = Field(..., description="Transaction dict passed to the rule engine.")
    expected: str = Field(..., description="Expected AFA decision derived from the obligation.")
    got: str = Field(..., description="Actual AFA decision produced by the candidate rule.")


class ValidationResult(BaseModel):
    """Aggregate deterministic validation result for a draft or candidate rule."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    rule_id: str = Field(..., min_length=1, description="ID of the validated rule.")
    rule_version: int = Field(..., ge=1, description="Version of the validated rule.")
    passed: bool = Field(..., description="True only if all required validation checks passed.")
    errors: list[str] = Field(default_factory=list, description="Blocking validation errors.")
    warnings: list[str] = Field(default_factory=list, description="Non-blocking validation warnings.")
    checks: list[ValidationCheck] = Field(default_factory=list, description="Per-check breakdown.")
    failing_cases: list[BoundaryFailure] = Field(
        default_factory=list,
        description="Boundary test cases that failed validation (inputs, expected, got).",
    )
    validated_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        description="UTC timestamp when validation ran.",
    )


class ChangedTransactionSample(BaseModel):
    """Single synthetic transaction whose AFA outcome changed under the candidate rule."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    txn_id: str = Field(..., min_length=1)
    timestamp: str = Field(..., min_length=1)
    txn_type: str = Field(..., min_length=1)
    amount: float = Field(..., ge=0)
    category: str = Field(..., min_length=1)
    channel: str = Field(..., min_length=1)
    old_action: str = Field(..., min_length=1)
    new_action: str = Field(..., min_length=1)
    is_boundary: bool = Field(default=False)


class BacktestReport(BaseModel):
    """Deterministic backtest summary over synthetic transactions."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    rule_id: str = Field(..., min_length=1, description="ID of the candidate rule.")
    rule_version: int = Field(..., ge=1, description="Version of the candidate rule.")
    baseline_rule_id: str | None = Field(
        default=None,
        description="Optional baseline rule ID compared against the candidate.",
    )
    baseline_rule_version: int | None = Field(
        default=None,
        ge=1,
        description="Optional version of the baseline rule.",
    )
    dataset_name: str = Field(
        default="synthetic_transactions",
        min_length=1,
        description="Name of the synthetic transaction dataset.",
    )
    data_label: Literal["SYNTHETIC"] = Field(
        default="SYNTHETIC",
        description="Explicit indicator that all backtested transaction data is synthetic.",
    )
    is_synthetic: bool = Field(
        default=True,
        description="Explicit boolean flag marking backtested data as synthetic.",
    )
    total_transactions: int = Field(..., ge=0, description="Total synthetic transactions evaluated.")
    matched_count: int = Field(default=0, ge=0, description="Transactions matching the candidate rule.")
    afa_required_before: int = Field(
        default=0,
        ge=0,
        description="Transactions requiring AFA under the baseline (old) rule.",
    )
    afa_required_after: int = Field(
        default=0,
        ge=0,
        description="Transactions requiring AFA under the candidate (new) rule.",
    )
    prompts_removed: int = Field(
        default=0,
        ge=0,
        description="Number of AFA prompts removed (old=REQUIRE_AFA -> new=NO_AFA).",
    )
    require_afa_count: int = Field(default=0, ge=0, description="Transactions resulting in REQUIRE_AFA.")
    no_afa_count: int = Field(default=0, ge=0, description="Transactions resulting in NO_AFA.")
    impacted_count: int = Field(
        default=0,
        ge=0,
        description="Transactions whose outcome changed relative to the baseline rule.",
    )
    impacted_pct: float = Field(
        default=0.0,
        ge=0.0,
        le=100.0,
        description="Percentage of transactions whose outcome changed relative to baseline.",
    )
    breakdown_by_category: dict[str, int] = Field(
        default_factory=dict,
        description="Count of impacted transactions grouped by merchant category.",
    )
    breakdown_by_channel: dict[str, int] = Field(
        default_factory=dict,
        description="Count of impacted transactions grouped by payment channel.",
    )
    sample_impacted_txn_ids: list[str] = Field(
        default_factory=list,
        description="Sample synthetic transaction IDs affected by the rule change.",
    )
    sample_changed_transactions: list[ChangedTransactionSample] = Field(
        default_factory=list,
        description="Up to 10 sample transactions whose outcome changed, including boundary cases.",
    )
    generated_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        description="UTC timestamp when the backtest report was generated.",
    )


ActorType = Literal["HUMAN", "SYSTEM", "LLM"]


class AuditRecord(BaseModel):
    """Immutable audit log entry for workflow state transitions and approvals."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    audit_id: str = Field(..., min_length=1, description="Unique audit entry identifier.")
    run_id: str | None = Field(default=None, description="Optional workflow run identifier.")
    rule_id: str = Field(..., min_length=1, description="Target rule identifier.")
    rule_version: int = Field(..., ge=1, description="Target rule version.")
    action: str = Field(..., min_length=1, description="Action recorded (e.g., DRAFT_CREATED, VALIDATED, APPROVED).")
    actor_type: ActorType = Field(..., description="Actor kind performing the action.")
    actor_id: str = Field(..., min_length=1, description="Identifier of the actor (e.g., reviewer username or agent).")
    from_status: RuleStatus | None = Field(default=None, description="Previous rule status.")
    to_status: RuleStatus | None = Field(default=None, description="New rule status after the action.")
    reason: str | None = Field(default=None, description="Optional rationale or review note.")
    source: SourceRef | None = Field(default=None, description="Associated circular source reference.")
    timestamp: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        description="UTC timestamp of the audit event.",
    )
    metadata: dict[str, Any] = Field(default_factory=dict, description="Additional structured audit metadata.")

    @model_validator(mode="after")
    def _enforce_human_approval(self) -> AuditRecord:
        if (self.to_status == "APPROVED" or self.action.upper() == "APPROVED") and self.actor_type != "HUMAN":
            raise ValueError("APPROVED status can only be recorded by a HUMAN actor")
        return self
