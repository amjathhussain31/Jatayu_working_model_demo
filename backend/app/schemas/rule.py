"""Pydantic v2 schemas for the deterministic Rule DSL."""

from __future__ import annotations

from typing import Annotated, Literal, Union
from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    model_validator,
)

from app.schemas.common import SourceRef

ALLOWED_FIELDS: tuple[str, ...] = ("txn_type", "amount", "category", "channel")
ALLOWED_OPERATORS: tuple[str, ...] = ("==", "!=", ">", ">=", "<", "<=", "in", "not_in")

AllowedField = Literal["txn_type", "amount", "category", "channel"]
Operator = Literal["==", "!=", ">", ">=", "<", "<=", "in", "not_in"]
ActionType = Literal["REQUIRE_AFA", "NO_AFA"]
RuleStatus = Literal["DRAFT", "VALIDATED", "APPROVED"]

ScalarValue = Union[str, int, float, bool]
ConditionValue = Union[ScalarValue, list[ScalarValue]]


class LeafCondition(BaseModel):
    """Atomic predicate comparing a whitelisted transaction field against a value."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    field: AllowedField = Field(..., description="Whitelisted transaction field.")
    op: Operator = Field(..., description="Comparison operator.")
    value: ConditionValue = Field(..., description="Target literal or list of literals.")

    @model_validator(mode="after")
    def _validate_operator_value_compatibility(self) -> LeafCondition:
        if self.op in ("in", "not_in"):
            if not isinstance(self.value, list):
                raise ValueError(f"Operator '{self.op}' requires a list value")
        else:
            if isinstance(self.value, list):
                raise ValueError(f"Operator '{self.op}' requires a scalar value, not a list")

        if self.op in (">", ">=", "<", "<="):
            if isinstance(self.value, bool) or not isinstance(self.value, (int, float)):
                raise ValueError(f"Ordering operator '{self.op}' requires a numeric value")

        if self.field == "amount" and self.op in ("==", "!=", ">", ">=", "<", "<="):
            if isinstance(self.value, bool) or not isinstance(self.value, (int, float)):
                raise ValueError("Field 'amount' requires a numeric value for scalar comparisons")

        return self


class AllNode(BaseModel):
    """Logical conjunction (AND) over one or more child conditions."""

    model_config = ConfigDict(extra="forbid")

    all: list[ConditionNode] = Field(..., min_length=1, description="All child conditions must match.")


class AnyNode(BaseModel):
    """Logical disjunction (OR) over one or more child conditions."""

    model_config = ConfigDict(extra="forbid")

    any: list[ConditionNode] = Field(..., min_length=1, description="At least one child condition must match.")


class NotNode(BaseModel):
    """Logical negation (NOT) of a single child condition."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    not_: ConditionNode = Field(..., alias="not", description="Child condition to negate.")


ConditionNode = Annotated[
    Union[AllNode, AnyNode, NotNode, LeafCondition],
    Field(description="Recursive boolean condition tree node or leaf predicate."),
]

AllNode.model_rebuild()
AnyNode.model_rebuild()
NotNode.model_rebuild()


class RuleThen(BaseModel):
    """Consequent action emitted when a rule's condition tree matches."""

    model_config = ConfigDict(extra="forbid")

    action: ActionType = Field(..., description="AFA decision when the rule matches.")


class Rule(BaseModel):
    """Executable, provenance-backed AFA compliance rule."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True, str_strip_whitespace=True)

    rule_id: str = Field(..., min_length=1, description="Unique rule identifier.")
    version: int = Field(..., ge=1, description="Monotonically increasing rule version.")
    source: SourceRef = Field(..., description="Mandatory source circular and paragraph reference.")
    status: RuleStatus = Field(default="DRAFT", description="Workflow lifecycle status.")
    when: ConditionNode = Field(
        ...,
        validation_alias=AliasChoices("when", "condition"),
        description="Recursive condition tree determining when the rule fires.",
    )
    then: RuleThen = Field(..., description="Action to take when the condition tree evaluates to True.")
    description: str | None = Field(default=None, description="Optional human-readable rule summary.")
