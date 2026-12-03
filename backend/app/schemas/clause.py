"""Schema for extracted circular clauses."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator


class Clause(BaseModel):
    """A single paragraph or clause extracted from a regulatory circular PDF."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    clause_id: str = Field(..., min_length=1, description="Unique identifier for this clause.")
    circular_id: str = Field(..., min_length=1, description="Identifier of the parent circular.")
    page: int = Field(..., ge=1, description="1-based page number in the source PDF.")
    para: str = Field(..., min_length=1, description="Paragraph number or label in the circular.")
    text: str = Field(..., min_length=1, description="Verbatim text of the clause.")
    bbox: list[float] | None = Field(
        default=None,
        description="Optional [x0, y0, x1, y1] bounding box in PDF points for UI highlighting.",
    )

    @field_validator("bbox")
    @classmethod
    def _validate_bbox(cls, value: list[float] | None) -> list[float] | None:
        if value is not None and len(value) != 4:
            raise ValueError("bbox must contain exactly 4 coordinates [x0, y0, x1, y1]")
        return value
