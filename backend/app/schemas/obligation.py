"""Schemas for obligations extracted from circular clauses."""

from __future__ import annotations

from datetime import date
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.common import ObligationSource


class Threshold(BaseModel):
    """Quantitative threshold specified in a regulatory obligation."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    field: str = Field(..., min_length=1, description="Field to which the threshold applies.")
    value: int | float = Field(..., description="Numeric threshold boundary value.")
    inclusive: bool = Field(
        default=True,
        description="Whether the boundary value itself is included in the threshold.",
    )

    @field_validator("value")
    @classmethod
    def _reject_bool_value(cls, v: int | float) -> int | float:
        if isinstance(v, bool):
            raise ValueError("threshold value must be numeric, not bool")
        return v


class Obligation(BaseModel):
    """Structured regulatory obligation drafted from an untrusted circular clause."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    obligation_id: str = Field(..., min_length=1, description="Unique identifier for this obligation.")
    source: ObligationSource = Field(..., description="Source circular, paragraph, and clause citation.")
    quote: str | None = Field(
        default=None,
        description="Exact verbatim quote from the source clause supporting this obligation.",
    )
    applies_to_bank: bool = Field(..., description="Whether this obligation applies to the bank.")
    applicability_reason: str = Field(
        default="",
        description="Explanation of why the obligation does or does not apply.",
    )
    trigger: str | None = Field(
        default=None,
        description="Transaction or event trigger (e.g., e_mandate).",
    )
    threshold: Threshold | None = Field(
        default=None,
        description="Optional numeric threshold associated with the obligation.",
    )
    categories: list[str] = Field(
        default_factory=list,
        description="Merchant or transaction categories referenced by the obligation.",
    )
    effect: str = Field(..., min_length=1, description="Regulatory effect (e.g., REQUIRE_AFA or NO_AFA).")
    effective_date: date | None = Field(
        default=None,
        description="Effective date of the obligation, if specified.",
    )
    confidence: float = Field(
        ...,
        ge=0.0,
        le=1.0,
        description="Extraction confidence score between 0.0 and 1.0.",
    )
    supported: bool = Field(
        default=True,
        description="Whether the obligation can be expressed in the deterministic Rule DSL.",
    )
    unsupported_reason: str | None = Field(
        default=None,
        description="Reason why the obligation is unsupported if supported is False.",
    )
