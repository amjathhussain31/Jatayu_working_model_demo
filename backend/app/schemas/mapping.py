"""Schema for mapping obligations against existing bank policy and rules."""

from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, ConfigDict, Field

MappingStatus = Literal["NEW", "CHANGE", "COVERED"]


class MappingResult(BaseModel):
    """Result of comparing an extracted obligation against existing rules."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    obligation_id: str = Field(..., min_length=1, description="ID of the mapped obligation.")
    status: MappingStatus = Field(..., description="Whether the obligation is NEW, CHANGE, or COVERED.")
    affects_rule: str | None = Field(
        default=None,
        description="ID of the existing rule affected or covered by this obligation, if any.",
    )
