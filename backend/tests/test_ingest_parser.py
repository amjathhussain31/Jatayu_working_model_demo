"""Unit tests for PyMuPDF circular PDF parser."""

from __future__ import annotations

import json
from pathlib import Path

import pymupdf

from app.ingest.parser import parse_circular_pdf
from app.schemas.clause import Clause

REPO_ROOT = Path(__file__).resolve().parents[2]
REAL_CIRCULAR_PDF = REPO_ROOT / "data" / "circulars" / "rbi_2023_24_88_emandate.pdf"


def test_parse_real_rbi_circular_extracts_clauses_and_bboxes(tmp_path: Path) -> None:
    out_json = tmp_path / "clauses.json"
    clauses = parse_circular_pdf(REAL_CIRCULAR_PDF, output_json_path=out_json)

    assert len(clauses) == 3
    assert [c.para for c in clauses] == ["1", "2", "3"]
    assert all(c.circular_id == "RBI/2023-2024/88" for c in clauses)
    assert all(c.page == 1 for c in clauses)
    assert all(c.clause_id for c in clauses)

    # Bounding boxes must be valid [x0, y0, x1, y1] coordinates
    for clause in clauses:
        assert clause.bbox is not None
        assert len(clause.bbox) == 4
        x0, y0, x1, y1 = clause.bbox
        assert x0 < x1 and y0 < y1
        assert "Superceded by" not in clause.text

    assert "1,00,000" in clauses[1].text
    assert "mutual funds" in clauses[1].text.lower()

    # Saved JSON round-trips cleanly to Clause objects
    saved = json.loads(out_json.read_text(encoding="utf-8"))
    assert len(saved) == 3
    reloaded = [Clause.model_validate(item) for item in saved]
    assert reloaded == clauses


def test_parse_multipage_synthetic_pdf_preserves_pages_and_bboxes(tmp_path: Path) -> None:
    pdf_path = tmp_path / "sample_circular.pdf"
    doc = pymupdf.open()
    page1 = doc.new_page()
    page1.insert_text((72, 72), "RBI/2024-25/10\n\n1. First paragraph on page one.")
    page1.insert_text((72, 140), "2. Second paragraph on page one.")
    page2 = doc.new_page()
    page2.insert_text((72, 72), "3. Third paragraph on page two.")
    doc.save(pdf_path)
    doc.close()

    clauses = parse_circular_pdf(pdf_path)
    assert len(clauses) == 3
    assert [(c.page, c.para) for c in clauses] == [(1, "1"), (1, "2"), (2, "3")]
    assert all(c.circular_id == "RBI/2024-25/10" for c in clauses)
    assert all(c.bbox is not None and len(c.bbox) == 4 for c in clauses)
