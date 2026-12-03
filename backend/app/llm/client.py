"""Single LiteLLM wrapper enforcing temperature=0, Pydantic JSON validation, retries, and disk caching."""

from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, TypeVar

from dotenv import load_dotenv
from pydantic import BaseModel, ValidationError

os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")

load_dotenv()

T = TypeVar("T", bound=BaseModel)

_REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_CACHE_DIR = _REPO_ROOT / "data" / "llm_cache"
DEFAULT_MODEL = os.environ.get("LLM_MODEL", "gpt-4o-mini")


class LLMClientError(RuntimeError):
    """Base error raised by the LLM wrapper."""


class CacheMissError(LLMClientError):
    """Raised in DEMO_MODE=cached when no disk cache entry exists for a prompt hash."""


class StructuredOutputError(LLMClientError):
    """Raised when LLM output fails JSON parsing or Pydantic validation after retries."""


def compute_prompt_hash(
    *,
    model: str,
    system_prompt: str,
    user_prompt: str,
    response_model: type[BaseModel],
) -> str:
    """Compute a deterministic SHA-256 cache key for a structured LLM prompt."""
    canonical_payload = {
        "model": model,
        "temperature": 0,
        "system_prompt": system_prompt,
        "user_prompt": user_prompt,
        "schema_name": response_model.__name__,
        "schema": response_model.model_json_schema(),
    }
    encoded = json.dumps(canonical_payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _extract_json_text(raw_content: str) -> str:
    """Strip optional markdown code fences around a JSON response."""
    stripped = raw_content.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        return "\n".join(lines).strip()
    return stripped


def _extract_message_content(response: Any) -> str:
    """Extract text content from a LiteLLM ModelResponse or dict-like response."""
    if isinstance(response, str):
        return response
    if isinstance(response, dict):
        choices = response.get("choices", [])
        if choices:
            message = choices[0].get("message", {})
            content = message.get("content")
            if isinstance(content, str):
                return content
    choices = getattr(response, "choices", None)
    if choices:
        message = getattr(choices[0], "message", None)
        content = getattr(message, "content", None)
        if isinstance(content, str):
            return content
    raise StructuredOutputError(f"Unable to extract text content from LLM response: {response!r}")


class LLMClient:
    """Wrapper around LiteLLM with temperature=0, Pydantic JSON validation, retries, and disk cache."""

    TEMPERATURE: float = 0.0
    MAX_RETRIES: int = 2

    def __init__(
        self,
        *,
        model: str | None = None,
        cache_dir: Path | str | None = None,
        demo_mode: str | None = None,
        max_retries: int = MAX_RETRIES,
        completion_fn: Callable[..., Any] | None = None,
    ) -> None:
        """Initialize the structured LLM client.

        Args:
            model: LiteLLM model identifier (defaults to ``LLM_MODEL`` env var or ``gpt-4o-mini``).
            cache_dir: Directory storing prompt-hashed JSON responses.
            demo_mode: Override for ``DEMO_MODE`` env var; ``"cached"`` forbids network calls.
            max_retries: Maximum number of retries on JSON/schema validation failure (default 2).
            completion_fn: Optional completion callable for dependency injection in tests.
        """
        self.model = model or os.environ.get("LLM_MODEL", DEFAULT_MODEL)
        env_cache = os.environ.get("LLM_CACHE_DIR")
        self.cache_dir = Path(cache_dir or env_cache or DEFAULT_CACHE_DIR)
        self.demo_mode = (
            demo_mode if demo_mode is not None else os.environ.get("DEMO_MODE", "")
        ).strip().lower()
        self.max_retries = min(max_retries, self.MAX_RETRIES) if max_retries >= 0 else 0
        self._completion_fn = completion_fn

    @property
    def is_cached_only(self) -> bool:
        """Return True when DEMO_MODE=cached is active."""
        return self.demo_mode == "cached"

    def cache_path_for(self, prompt_hash: str) -> Path:
        """Return the disk cache file path for a prompt hash."""
        return self.cache_dir / f"{prompt_hash}.json"

    def read_cache(self, prompt_hash: str, response_model: type[T]) -> T | None:
        """Load and validate a cached response if present on disk."""
        path = self.cache_path_for(prompt_hash)
        if not path.exists():
            return None
        payload = json.loads(path.read_text(encoding="utf-8"))
        data = payload.get("response", payload)
        return response_model.model_validate(data)

    def write_cache(
        self,
        *,
        prompt_hash: str,
        response_model: type[BaseModel],
        model_instance: BaseModel,
    ) -> Path:
        """Persist a validated Pydantic response to the disk cache."""
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        path = self.cache_path_for(prompt_hash)
        envelope = {
            "prompt_hash": prompt_hash,
            "model": self.model,
            "temperature": self.TEMPERATURE,
            "schema_name": response_model.__name__,
            "cached_at": datetime.now(timezone.utc).isoformat(),
            "response": model_instance.model_dump(mode="json"),
        }
        path.write_text(json.dumps(envelope, indent=2, ensure_ascii=False), encoding="utf-8")
        return path

    def _call_completion(self, messages: list[dict[str, str]]) -> Any:
        fn = self._completion_fn
        if fn is None:
            try:
                import litellm
            except ImportError as exc:  # pragma: no cover
                raise LLMClientError("litellm is not installed in the current environment") from exc
            fn = litellm.completion

        return fn(
            model=self.model,
            messages=messages,
            temperature=0,
            response_format={"type": "json_object"},
        )

    def complete_structured(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        response_model: type[T],
    ) -> T:
        """Invoke the LLM (or disk cache) and return a validated Pydantic model.

        Always uses ``temperature=0`` and JSON-mode output. Reads from disk cache
        if available. In ``DEMO_MODE=cached``, only reads the disk cache and
        raises ``CacheMissError`` on a miss without making any network call.
        Retries up to ``max_retries`` (max 2) times if JSON parsing or Pydantic
        validation fails.
        """
        prompt_hash = compute_prompt_hash(
            model=self.model,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            response_model=response_model,
        )

        cached = self.read_cache(prompt_hash, response_model)
        if cached is not None:
            return cached

        if self.is_cached_only:
            raise CacheMissError(
                f"DEMO_MODE=cached is enabled and no cache entry was found at {self.cache_path_for(prompt_hash)}"
            )

        schema_json = json.dumps(response_model.model_json_schema(), indent=2, ensure_ascii=False)
        messages: list[dict[str, str]] = [
            {
                "role": "system",
                "content": (
                    f"{system_prompt}\n\n"
                    "Respond ONLY with a single valid JSON object conforming strictly to this JSON Schema:\n"
                    f"{schema_json}"
                ),
            },
            {"role": "user", "content": user_prompt},
        ]

        last_error: Exception | None = None
        total_attempts = 1 + self.max_retries

        for attempt in range(total_attempts):
            raw_response = self._call_completion(messages)
            raw_text = _extract_message_content(raw_response)
            json_text = _extract_json_text(raw_text)

            try:
                parsed = response_model.model_validate_json(json_text)
                self.write_cache(
                    prompt_hash=prompt_hash,
                    response_model=response_model,
                    model_instance=parsed,
                )
                return parsed
            except (ValidationError, ValueError) as exc:
                last_error = exc
                if attempt + 1 >= total_attempts:
                    break
                messages.append({"role": "assistant", "content": raw_text})
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            "Your previous JSON output failed schema validation with the following error:\n"
                            f"{exc}\n\n"
                            "Return ONLY corrected valid JSON matching the required schema."
                        ),
                    }
                )

        raise StructuredOutputError(
            f"Failed to produce valid {response_model.__name__} after {total_attempts} attempts: {last_error}"
        )
