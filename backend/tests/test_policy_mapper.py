"""Tests for Policy Mapper agent and local policy RAG embedding index."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.agents.extractor import extract_obligations, load_bank_profile
from app.agents.policy_mapper import (
    PolicyEmbeddingIndex,
    load_existing_rules,
    map_obligation,
    map_obligations,
)
from app.ingest.parser import parse_circular_pdf
from app.llm.client import LLMClient
from app.schemas.mapping import MappingResult

REPO_ROOT = Path(__file__).resolve().parents[2]
POLICIES_DIR = REPO_ROOT / "data" / "policies"
EXISTING_RULES_PATH = REPO_ROOT / "data" / "rules" / "existing_rules.json"
REAL_CIRCULAR_PDF = REPO_ROOT / "data" / "circulars" / "rbi_2023_24_88_emandate.pdf"
BANK_PROFILE_PATH = REPO_ROOT / "data" / "bank_profile.json"


def test_policy_embedding_index_retrieves_relevant_policies() -> None:
    index = PolicyEmbeddingIndex.from_directory(POLICIES_DIR)
    assert len(index.chunks) >= 3

    afa_hits = index.search("recurring e-mandate AFA threshold 15000 EMANDATE-AFA-001", top_k=2)
    assert len(afa_hits) == 2
    assert any("afa" in chunk.source_file.lower() for chunk, _ in afa_hits)

    notif_hits = index.search("24 hours pre-debit notification SMS alert customer", top_k=2)
    assert any("notification" in chunk.source_file.lower() for chunk, _ in notif_hits)


def test_map_obligation_with_mock_llm(tmp_path: Path) -> None:
    clauses = parse_circular_pdf(REAL_CIRCULAR_PDF)
    profile = load_bank_profile(BANK_PROFILE_PATH)
    obligations = extract_obligations(clauses, profile, llm_client=LLMClient(demo_mode="cached"))
    ob2 = next(o for o in obligations if o.obligation_id == "OB-002")

    def fake_completion(**_: Any) -> dict[str, Any]:
        return {
            "choices": [
                {
                    "message": {
                        "content": json.dumps(
                            {
                                "obligation_id": "OB-002",
                                "status": "CHANGE",
                                "affects_rule": "EMANDATE-AFA-001",
                            }
                        )
                    }
                }
            ]
        }

    client = LLMClient(cache_dir=tmp_path, demo_mode="", completion_fn=fake_completion)
    result = map_obligation(
        ob2,
        existing_rules=load_existing_rules(EXISTING_RULES_PATH),
        policy_index=PolicyEmbeddingIndex.from_directory(POLICIES_DIR),
        llm_client=client,
    )
    assert isinstance(result, MappingResult)
    assert result.status == "CHANGE"
    assert result.affects_rule == "EMANDATE-AFA-001"


def test_map_obligations_cached_demo_mode() -> None:
    clauses = parse_circular_pdf(REAL_CIRCULAR_PDF)
    profile = load_bank_profile(BANK_PROFILE_PATH)
    obligations = extract_obligations(clauses, profile, llm_client=LLMClient(demo_mode="cached"))

    results = map_obligations(
        obligations,
        existing_rules=load_existing_rules(EXISTING_RULES_PATH),
        policy_index=PolicyEmbeddingIndex.from_directory(POLICIES_DIR),
        llm_client=LLMClient(demo_mode="cached"),
    )
    by_id = {r.obligation_id: r for r in results}
    assert by_id["OB-001"].status == "COVERED"
    assert by_id["OB-002"].status == "CHANGE"
    assert by_id["OB-002"].affects_rule == "EMANDATE-AFA-001"
