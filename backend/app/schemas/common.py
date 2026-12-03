"""Shared schema primitives and source provenance models."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator


class SourceRef(BaseModel):
    """Source citation pointing to a specific circular and paragraph.

    Every obligation and rule must carry a valid source reference for
    regulatory traceability.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    circular_id: str = Field(..., min_length=1, description="Identifier of the source RBI circular.")
    para: str = Field(..., min_length=1, description="Paragraph reference within the circular.")
    clause_id: str | None = Field(
        default=None,
        description="Optional extracted clause identifier linking back to Clause.",
    )

    @field_validator("clause_id")
    @classmethod
    def _validate_optional_clause_id(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("clause_id cannot be blank when provided")
        return value


class ObligationSource(SourceRef):
    """Required source provenance for an extracted Obligation, including clause_id."""

    clause_id: str = Field(..., min_length=1, description="Identifier of the extracted Clause.")
