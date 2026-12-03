"""Policy Mapper agent with a local embedding index over internal mock policies."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from app.llm.client import LLMClient
from app.schemas.mapping import MappingResult
from app.schemas.obligation import Obligation
from app.schemas.rule import Rule

_REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_POLICIES_DIR = _REPO_ROOT / "data" / "policies"
DEFAULT_EXISTING_RULES_PATH = _REPO_ROOT / "data" / "rules" / "existing_rules.json"

MAPPER_SYSTEM_PROMPT = """You are a regulatory policy mapper comparing an extracted regulatory obligation against the institution's existing rules and internal policy documents.

GROUNDING RULES:
1. Only classify based on the provided Obligation, existing rules, and retrieved internal policy chunks.
2. Output a single JSON object matching MappingResult:
   - `obligation_id`: exact ID of the input obligation.
   - `status`:
     - `COVERED` if existing rules/policies already implement the exact requirement with no rule change needed.
     - `CHANGE` if an existing rule (e.g., EMANDATE-AFA-001) must be modified (such as raising a threshold or adding category exceptions).
     - `NEW` if no existing rule covers this requirement and a new rule or control is needed.
   - `affects_rule`: the `rule_id` of the impacted or covering existing rule, or `null` if none applies."""

_TOKEN_RE = re.compile(r"[a-z0-9_]+")


@dataclass(frozen=True)
class PolicyChunk:
    """Single markdown section chunk indexed for local RAG retrieval."""

    chunk_id: str
    source_file: str
    heading: str
    text: str


def _embed_text(text: str, dim: int = 256) -> np.ndarray:
    """Compute a deterministic L2-normalized local hashing embedding for text.

    Uses word tokens and character trigrams hashed via Blake2b so no remote
    embedding model download or network call is ever required.
    """
    vec = np.zeros(dim, dtype=np.float32)
    lowered = text.lower()
    tokens = _TOKEN_RE.findall(lowered)

    features: list[str] = list(tokens)
    for token in tokens:
        if len(token) >= 4:
            for i in range(len(token) - 2):
                features.append(f"c3:{token[i:i+3]}")

    for feat in features:
        digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
        val = int.from_bytes(digest, "little")
        bucket = val % dim
        sign = 1.0 if ((val >> 8) & 1) == 0 else -1.0
        vec[bucket] += sign

    norm = float(np.linalg.norm(vec))
    if norm > 0.0:
        vec /= norm
    return vec


def _chunk_markdown(path: Path) -> list[PolicyChunk]:
    """Split a markdown policy document into section-level chunks."""
    content = path.read_text(encoding="utf-8")
    lines = content.splitlines()
    chunks: list[PolicyChunk] = []

    current_heading = path.stem
    buffer: list[str] = []

    def _flush() -> None:
        body = "\n".join(buffer).strip()
        if body:
            chunks.append(
                PolicyChunk(
                    chunk_id=f"{path.name}#sec-{len(chunks) + 1}",
                    source_file=path.name,
                    heading=current_heading,
                    text=body,
                )
            )

    for line in lines:
        if line.startswith("#"):
            _flush()
            buffer = [line]
            current_heading = line.lstrip("#").strip() or path.stem
        else:
            buffer.append(line)
    _flush()
    return chunks


class PolicyEmbeddingIndex:
    """Small local vector index over markdown files in the policies directory."""

    def __init__(self, chunks: list[PolicyChunk], dim: int = 256) -> None:
        self.chunks = chunks
        self.dim = dim
        self._matrix = (
            np.vstack([_embed_text(f"{c.heading}\n{c.text}", dim=dim) for c in chunks])
            if chunks
            else np.zeros((0, dim), dtype=np.float32)
        )

    @classmethod
    def from_directory(cls, policies_dir: Path | str = DEFAULT_POLICIES_DIR) -> PolicyEmbeddingIndex:
        """Build a local embedding index from all markdown files in ``policies_dir``."""
        directory = Path(policies_dir)
        chunks: list[PolicyChunk] = []
        if directory.exists():
            for md_file in sorted(directory.glob("*.md")):
                chunks.extend(_chunk_markdown(md_file))
        return cls(chunks=chunks)

    def search(self, query: str, top_k: int = 3) -> list[tuple[PolicyChunk, float]]:
        """Return the ``top_k`` most similar policy chunks with cosine scores."""
        if not self.chunks or top_k <= 0:
            return []
        q_vec = _embed_text(query, dim=self.dim)
        scores = self._matrix @ q_vec
        top_indices = np.argsort(scores)[::-1][:top_k]
        return [(self.chunks[int(idx)], float(scores[int(idx)])) for idx in top_indices]


def load_existing_rules(rules_path: Path | str = DEFAULT_EXISTING_RULES_PATH) -> list[Rule]:
    """Load existing approved/active rules from JSON."""
    path = Path(rules_path)
    if not path.exists():
        return []
    raw = json.loads(path.read_text(encoding="utf-8"))
    return [Rule.model_validate(item) for item in raw]


def _obligation_query_text(obligation: Obligation) -> str:
    parts = [
        obligation.trigger or "",
        obligation.effect,
        " ".join(obligation.categories),
        obligation.applicability_reason,
        obligation.quote or "",
    ]
    if obligation.threshold is not None:
        parts.append(f"{obligation.threshold.field} {obligation.threshold.value}")
    return " ".join(p for p in parts if p)


def build_mapper_user_prompt(
    obligation: Obligation,
    existing_rules: list[Rule],
    retrieved_chunks: list[tuple[PolicyChunk, float]],
) -> str:
    """Build deterministic prompt context for mapping one Obligation."""
    payload: dict[str, Any] = {
        "obligation": obligation.model_dump(mode="json"),
        "existing_rules": [r.model_dump(mode="json", by_alias=True) for r in existing_rules],
        "retrieved_policy_chunks": [
            {
                "chunk_id": chunk.chunk_id,
                "source_file": chunk.source_file,
                "heading": chunk.heading,
                "similarity": round(score, 4),
                "text": chunk.text,
            }
            for chunk, score in retrieved_chunks
        ],
    }
    return (
        "Determine whether the obligation is NEW, CHANGE, or COVERED relative to the existing rules "
        "and retrieved internal policy chunks.\n\n"
        f"{json.dumps(payload, indent=2, ensure_ascii=False)}"
    )


def map_obligation(
    obligation: Obligation,
    *,
    existing_rules: list[Rule] | None = None,
    policy_index: PolicyEmbeddingIndex | None = None,
    top_k: int = 3,
    llm_client: LLMClient | None = None,
) -> MappingResult:
    """Map a single Obligation against existing rules and local policy RAG context."""
    rules = existing_rules if existing_rules is not None else load_existing_rules()
    index = policy_index if policy_index is not None else PolicyEmbeddingIndex.from_directory()
    retrieved = index.search(_obligation_query_text(obligation), top_k=top_k)

    client = llm_client or LLMClient()
    user_prompt = build_mapper_user_prompt(obligation, rules, retrieved)
    result = client.complete_structured(
        system_prompt=MAPPER_SYSTEM_PROMPT,
        user_prompt=user_prompt,
        response_model=MappingResult,
    )
    if result.obligation_id != obligation.obligation_id:
        result = result.model_copy(update={"obligation_id": obligation.obligation_id})
    return result


def map_obligations(
    obligations: list[Obligation],
    *,
    existing_rules: list[Rule] | None = None,
    policy_index: PolicyEmbeddingIndex | None = None,
    top_k: int = 3,
    llm_client: LLMClient | None = None,
) -> list[MappingResult]:
    """Map a list of Obligations against existing rules and policies."""
    rules = existing_rules if existing_rules is not None else load_existing_rules()
    index = policy_index if policy_index is not None else PolicyEmbeddingIndex.from_directory()
    client = llm_client or LLMClient()
    return [
        map_obligation(
            ob,
            existing_rules=rules,
            policy_index=index,
            top_k=top_k,
            llm_client=client,
        )
        for ob in obligations
    ]
