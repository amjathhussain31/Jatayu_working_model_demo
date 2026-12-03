"""Unit tests for the LiteLLM structured output wrapper, retries, disk cache, and DEMO_MODE."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel, ConfigDict

from app.llm.client import (
    CacheMissError,
    LLMClient,
    StructuredOutputError,
    compute_prompt_hash,
)


class _DemoOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    answer: str
    score: int


def test_llm_client_enforces_temp_zero_retries_and_caches(tmp_path: Path) -> None:
    calls: list[dict[str, Any]] = []

    def fake_completion(**kwargs: Any) -> dict[str, Any]:
        calls.append(kwargs)
        attempt = len(calls)
        if attempt == 1:
            return {"choices": [{"message": {"content": "not valid json"}}]}
        if attempt == 2:
            # Valid JSON, fails Pydantic validation (score must be int)
            return {"choices": [{"message": {"content": '{"answer": "ok", "score": "bad"}'}}]}
        return {"choices": [{"message": {"content": '{"answer": "ok", "score": 7}'}}]}

    client = LLMClient(
        model="gpt-4o-mini",
        cache_dir=tmp_path,
        demo_mode="",
        completion_fn=fake_completion,
    )

    result = client.complete_structured(
        system_prompt="Extract answer.",
        user_prompt="Hello world",
        response_model=_DemoOutput,
    )
    assert result == _DemoOutput(answer="ok", score=7)
    assert len(calls) == 3
    assert all(c["temperature"] == 0 for c in calls)
    assert all(c["response_format"] == {"type": "json_object"} for c in calls)

    # Second identical call hits disk cache without calling completion_fn
    second = client.complete_structured(
        system_prompt="Extract answer.",
        user_prompt="Hello world",
        response_model=_DemoOutput,
    )
    assert second == result
    assert len(calls) == 3


def test_llm_client_fails_after_max_two_retries(tmp_path: Path) -> None:
    calls = 0

    def always_bad(**_: Any) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        return {"choices": [{"message": {"content": '{"answer": "missing_score"}'}}]}

    client = LLMClient(
        model="gpt-4o-mini",
        cache_dir=tmp_path,
        demo_mode="",
        completion_fn=always_bad,
    )

    with pytest.raises(StructuredOutputError):
        client.complete_structured(
            system_prompt="Extract answer.",
            user_prompt="Bad run",
            response_model=_DemoOutput,
        )
    # 1 initial attempt + 2 retries = 3 total
    assert calls == 3


def test_demo_mode_cached_only_reads_disk_cache(tmp_path: Path) -> None:
    def forbidden_completion(**_: Any) -> Any:
        raise AssertionError("Network completion must never be called in DEMO_MODE=cached")

    client = LLMClient(
        model="gpt-4o-mini",
        cache_dir=tmp_path,
        demo_mode="cached",
        completion_fn=forbidden_completion,
    )

    # Miss raises CacheMissError without calling completion
    with pytest.raises(CacheMissError):
        client.complete_structured(
            system_prompt="Sys",
            user_prompt="Uncached",
            response_model=_DemoOutput,
        )

    # Seed cache and verify cached read succeeds with zero completion calls
    prompt_hash = compute_prompt_hash(
        model="gpt-4o-mini",
        system_prompt="Sys",
        user_prompt="Cached",
        response_model=_DemoOutput,
    )
    client.write_cache(
        prompt_hash=prompt_hash,
        response_model=_DemoOutput,
        model_instance=_DemoOutput(answer="from_cache", score=99),
    )

    loaded = client.complete_structured(
        system_prompt="Sys",
        user_prompt="Cached",
        response_model=_DemoOutput,
    )
    assert loaded == _DemoOutput(answer="from_cache", score=99)
