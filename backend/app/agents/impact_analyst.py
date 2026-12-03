"""Impact Analyst agent turning a BacktestReport into a verified 4-sentence summary."""

from __future__ import annotations

import json
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.llm.client import LLMClient
from app.schemas.reports import BacktestReport

IMPACT_ANALYST_SYSTEM_PROMPT = """You are a compliance impact analyst summarizing a deterministic backtest report for human reviewers.

STRICT RULES:
1. Write EXACTLY 4 plain-English sentences.
2. Explicitly state that all metrics come from SYNTHETIC transaction data.
3. ONLY use numbers that appear directly in the provided BacktestReport JSON (never round differently, compute new totals, or introduce external numbers like years, sample sizes, or thresholds not in the report metrics).
4. Respond with JSON matching `{"summary": "<4 sentences>"}`."""

_NUMBER_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9_])(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?![A-Za-z0-9_])")
_SENTENCE_SPLIT_RE = re.compile(r"[.!?]+(?:\s+|$)")


class _SummaryLLMOutput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    summary: str = Field(..., min_length=1)


class ImpactSummary(BaseModel):
    """Verified 4-sentence impact summary paired with verification metadata."""

    model_config = ConfigDict(extra="forbid")

    summary: str
    data_label: Literal["SYNTHETIC"] = "SYNTHETIC"
    used_fallback: bool
    verified_numbers: bool
    unverified_numbers: list[str] = Field(default_factory=list)
    sentence_count: int


def collect_report_numbers(report: BacktestReport) -> set[float]:
    """Extract all authoritative numeric values from a BacktestReport."""
    nums: set[float] = {
        float(report.rule_version),
        float(report.total_transactions),
        float(report.matched_count),
        float(report.afa_required_before),
        float(report.afa_required_after),
        float(report.prompts_removed),
        float(report.require_afa_count),
        float(report.no_afa_count),
        float(report.impacted_count),
        float(report.impacted_pct),
    }
    if report.baseline_rule_version is not None:
        nums.add(float(report.baseline_rule_version))
    for count in report.breakdown_by_category.values():
        nums.add(float(count))
    for count in report.breakdown_by_channel.values():
        nums.add(float(count))
    for sample in report.sample_changed_transactions:
        nums.add(float(sample.amount))
    return nums


def extract_numbers_from_summary(summary: str, report: BacktestReport) -> list[str]:
    """Extract numeric tokens from summary text after masking report ID strings."""
    cleaned = summary
    identifiers: list[str] = [report.rule_id, report.dataset_name]
    if report.baseline_rule_id:
        identifiers.append(report.baseline_rule_id)
    identifiers.extend(report.sample_impacted_txn_ids)
    for ident in sorted(set(identifiers), key=len, reverse=True):
        if ident:
            cleaned = cleaned.replace(ident, " ")
    return [match.group(0) for match in _NUMBER_TOKEN_RE.finditer(cleaned)]


def verify_summary_numbers(summary: str, report: BacktestReport) -> tuple[bool, list[str]]:
    """Verify every numeric token in ``summary`` exists in ``report``."""
    allowed = collect_report_numbers(report)
    tokens = extract_numbers_from_summary(summary, report)
    unverified: list[str] = []

    for token in tokens:
        val = float(token.replace(",", ""))
        if not any(abs(val - ref) < 1e-9 for ref in allowed):
            unverified.append(token)

    return len(unverified) == 0, unverified


def count_sentences(text: str) -> int:
    """Count non-empty sentences while preserving decimal numbers."""
    parts = [part.strip() for part in _SENTENCE_SPLIT_RE.split(text.strip()) if part.strip()]
    return len(parts)


def build_templated_summary(report: BacktestReport) -> str:
    """Build a deterministic 4-sentence summary using only exact numbers from ``report``."""
    baseline_desc = (
        f"{report.baseline_rule_id} v{report.baseline_rule_version}"
        if report.baseline_rule_id and report.baseline_rule_version is not None
        else (report.baseline_rule_id or "baseline")
    )
    pct_str = str(report.impacted_pct)

    s1 = (
        f"Backtesting {report.rule_id} v{report.rule_version} against {baseline_desc} across "
        f"{report.total_transactions:,} SYNTHETIC transactions impacted {report.impacted_count:,} "
        f"transactions ({pct_str}%)."
    )
    s2 = (
        f"Transactions requiring AFA shifted from {report.afa_required_before:,} before to "
        f"{report.afa_required_after:,} after, resulting in {report.prompts_removed:,} AFA prompts removed."
    )

    if report.breakdown_by_category:
        cat_text = ", ".join(f"{cat}: {cnt:,}" for cat, cnt in sorted(report.breakdown_by_category.items()))
    else:
        cat_text = "none"

    if report.breakdown_by_channel:
        chan_text = ", ".join(f"{ch}: {cnt:,}" for ch, cnt in sorted(report.breakdown_by_channel.items()))
    else:
        chan_text = "none"

    s3 = f"Impacted transactions by category were {cat_text}, and by channel were {chan_text}."
    s4 = (
        "All figures are based strictly on SYNTHETIC transaction data and await explicit human "
        "compliance approval before production activation."
    )
    return f"{s1} {s2} {s3} {s4}"


def build_analyst_user_prompt(report: BacktestReport) -> str:
    """Build deterministic user prompt from a BacktestReport."""
    payload = report.model_dump(mode="json", exclude={"generated_at"})
    return (
        "Summarize this SYNTHETIC BacktestReport in exactly 4 plain-English sentences using only "
        "numbers present in the report:\n\n"
        f"{json.dumps(payload, indent=2, ensure_ascii=False)}"
    )


def analyze_backtest_impact(
    report: BacktestReport,
    *,
    llm_client: LLMClient | None = None,
) -> ImpactSummary:
    """Generate and verify a 4-sentence plain-English summary of a BacktestReport.

    Verifies every number in the LLM output appears in ``report``, that the
    summary contains 4 sentences, and that it explicitly marks the data as
    ``SYNTHETIC``. Falls back to a deterministic template if verification fails.
    """
    client = llm_client or LLMClient()
    user_prompt = build_analyst_user_prompt(report)
    llm_out = client.complete_structured(
        system_prompt=IMPACT_ANALYST_SYSTEM_PROMPT,
        user_prompt=user_prompt,
        response_model=_SummaryLLMOutput,
    )
    candidate = llm_out.summary.strip()
    numbers_ok, unverified = verify_summary_numbers(candidate, report)
    sentences = count_sentences(candidate)
    has_synthetic_label = "synthetic" in candidate.lower()

    if numbers_ok and sentences == 4 and has_synthetic_label:
        return ImpactSummary(
            summary=candidate,
            data_label="SYNTHETIC",
            used_fallback=False,
            verified_numbers=True,
            unverified_numbers=[],
            sentence_count=sentences,
        )

    fallback = build_templated_summary(report)
    return ImpactSummary(
        summary=fallback,
        data_label="SYNTHETIC",
        used_fallback=True,
        verified_numbers=numbers_ok,
        unverified_numbers=unverified,
        sentence_count=count_sentences(fallback),
    )
