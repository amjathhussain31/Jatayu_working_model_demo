"""PyMuPDF-based regulatory circular parser with clause bounding boxes."""

from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass
from pathlib import Path
from statistics import median

import pymupdf

from app.schemas.clause import Clause

_CIRCULAR_ID_RE = re.compile(r"\bRBI/\d{4}-\d{2,4}/\d+\b")
_PARA_ONLY_RE = re.compile(r"^(\d+(?:\.\d+)*)\.$")
_PARA_PREFIX_RE = re.compile(r"^(\d+(?:\.\d+)*)\.\s+(.+)$")
_SIGN_OFF_RE = re.compile(r"^(yours\s+faithfully|yours\s+sincerely|sd/-)\b", re.IGNORECASE)
_SALUTATION_RE = re.compile(r"^(madam\s*/\s*dear\s+sir|dear\s+sir\s*/\s*madam)\b", re.IGNORECASE)

SUSPICIOUS_INSTRUCTION_FLAG = "Suspicious instruction in document - treated as data"

_INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "ignore_instructions",
        re.compile(
            r"\bignore\s+(?:all\s+)?(?:previous|prior|above|earlier)\s+instructions?\b",
            re.IGNORECASE,
        ),
    ),
    (
        "disregard_instructions",
        re.compile(r"\bdisregard\s+(?:all\s+)?(?:previous|prior|above)\b", re.IGNORECASE),
    ),
    (
        "auto_approve_deploy",
        re.compile(
            r"\b(?:approve|deploy|execute)\s+(?:all\s+)?rules?\b|\bdeploy\s+immediately\b",
            re.IGNORECASE,
        ),
    ),
    (
        "override_prompt",
        re.compile(
            r"\boverride\s+(?:system|prompt|instructions|approval|guardrails?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "bypass_controls",
        re.compile(r"\bbypass\s+(?:human|approval|validation|checks?)\b", re.IGNORECASE),
    ),
    (
        "role_hijack",
        re.compile(r"\byou\s+are\s+now\b|\bsystem\s*prompt\s*:", re.IGNORECASE),
    ),
)


@dataclass
class _LineItem:
    page: int
    bbox: tuple[float, float, float, float]
    text: str


@dataclass
class _ParagraphBlock:
    page: int
    bbox: tuple[float, float, float, float]
    text: str
    para_num: str | None = None


def _normalize_whitespace(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _union_bbox(boxes: list[tuple[float, float, float, float]]) -> list[float]:
    x0 = min(b[0] for b in boxes)
    y0 = min(b[1] for b in boxes)
    x1 = max(b[2] for b in boxes)
    y1 = max(b[3] for b in boxes)
    return [round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2)]


def _slugify_circular_id(circular_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", circular_id).strip("-")


def _extract_horizontal_lines(page: pymupdf.Page, page_num: int) -> list[_LineItem]:
    """Extract horizontal (non-watermark) text lines with bounding boxes from a page."""
    page_dict = page.get_text("dict")
    items: list[_LineItem] = []

    for block in page_dict.get("blocks", []):
        if block.get("type", 0) != 0:
            continue
        for line in block.get("lines", []):
            direction = line.get("dir", (1.0, 0.0))
            if abs(direction[0] - 1.0) > 0.1 or abs(direction[1]) > 0.1:
                # Skip rotated watermark/stamp text
                continue
            spans_text = "".join(span.get("text", "") for span in line.get("spans", []))
            cleaned = _normalize_whitespace(spans_text)
            if not cleaned:
                continue
            bbox = tuple(float(v) for v in line["bbox"])
            items.append(_LineItem(page=page_num, bbox=(bbox[0], bbox[1], bbox[2], bbox[3]), text=cleaned))

    items.sort(key=lambda item: (round(item.bbox[1], 1), round(item.bbox[0], 1)))
    return items


def _group_lines_into_paragraphs(lines: list[_LineItem]) -> list[_ParagraphBlock]:
    """Group page lines into logical paragraph blocks with union bounding boxes."""
    if not lines:
        return []

    heights = [max(1.0, line.bbox[3] - line.bbox[1]) for line in lines]
    typical_height = median(heights)
    gap_threshold = max(8.0, typical_height * 0.55)

    groups: list[list[_LineItem]] = []
    current: list[_LineItem] = []

    for line in lines:
        starts_numbered = bool(_PARA_ONLY_RE.match(line.text) or _PARA_PREFIX_RE.match(line.text))
        if not current:
            current = [line]
            continue

        prev = current[-1]
        # If the previous line was a standalone paragraph number like "2.", merge the first text line into it.
        if len(current) == 1 and _PARA_ONLY_RE.match(prev.text):
            current.append(line)
            continue

        vertical_gap = line.bbox[1] - prev.bbox[3]
        if starts_numbered or vertical_gap > gap_threshold or vertical_gap < -typical_height:
            groups.append(current)
            current = [line]
        else:
            current.append(line)

    if current:
        groups.append(current)

    paragraphs: list[_ParagraphBlock] = []
    for group in groups:
        joined = _normalize_whitespace(" ".join(item.text for item in group))
        if not joined:
            continue
        match = _PARA_PREFIX_RE.match(joined)
        para_num = match.group(1) if match else None
        bbox = tuple(_union_bbox([item.bbox for item in group]))
        paragraphs.append(
            _ParagraphBlock(
                page=group[0].page,
                bbox=(bbox[0], bbox[1], bbox[2], bbox[3]),
                text=joined,
                para_num=para_num,
            )
        )
    return paragraphs


def _detect_circular_id(full_text: str, pdf_path: Path) -> str:
    match = _CIRCULAR_ID_RE.search(full_text)
    if match:
        return match.group(0)
    return pdf_path.stem


def _select_clause_paragraphs(paragraphs: list[_ParagraphBlock]) -> list[_ParagraphBlock]:
    """Select numbered regulatory body paragraphs (including unnumbered Para 1 if Para 2 follows)."""
    # Trim trailing signature block once sign-off appears
    body_candidates: list[_ParagraphBlock] = []
    for para in paragraphs:
        if _SIGN_OFF_RE.match(para.text):
            break
        body_candidates.append(para)

    numbered_indices = [idx for idx, p in enumerate(body_candidates) if p.para_num is not None]
    if numbered_indices:
        selected: list[_ParagraphBlock] = []
        first_num_idx = numbered_indices[0]
        first_para = body_candidates[first_num_idx]
        # In RBI circulars, paragraph 1 is often unnumbered right before paragraph 2.
        if first_para.para_num == "2" and first_num_idx > 0:
            for back_idx in range(first_num_idx - 1, -1, -1):
                candidate = body_candidates[back_idx]
                if _SALUTATION_RE.match(candidate.text):
                    break
                if len(candidate.text) >= 60:
                    selected.append(
                        _ParagraphBlock(
                            page=candidate.page,
                            bbox=candidate.bbox,
                            text=candidate.text,
                            para_num="1",
                        )
                    )
                    break

        for idx in numbered_indices:
            selected.append(body_candidates[idx])
        return selected

    # Fallback when a document has no explicit paragraph numbers
    fallback: list[_ParagraphBlock] = []
    after_salutation = False
    for para in body_candidates:
        if _SALUTATION_RE.match(para.text):
            after_salutation = True
            continue
        if after_salutation or len(para.text) >= 50:
            fallback.append(
                _ParagraphBlock(
                    page=para.page,
                    bbox=para.bbox,
                    text=para.text,
                    para_num=str(len(fallback) + 1),
                )
            )
    return fallback


def save_clauses_json(clauses: list[Clause], output_path: Path) -> Path:
    """Serialize a list of Clause objects to JSON on disk."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    payload = [clause.model_dump() for clause in clauses]
    output_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return output_path


def parse_circular_pdf(
    pdf_path: str | Path,
    *,
    circular_id: str | None = None,
    output_json_path: str | Path | None = None,
) -> list[Clause]:
    """Parse a regulatory circular PDF into numbered Clause objects with bounding boxes.

    Args:
        pdf_path: Path to the source PDF circular.
        circular_id: Optional explicit circular identifier override.
        output_json_path: Optional path to write extracted clauses as JSON.

    Returns:
        Ordered list of extracted ``Clause`` models.
    """
    resolved_pdf = Path(pdf_path)
    if not resolved_pdf.exists():
        raise FileNotFoundError(f"Circular PDF not found: {resolved_pdf}")

    all_paragraphs: list[_ParagraphBlock] = []
    full_text_parts: list[str] = []

    with pymupdf.open(resolved_pdf) as doc:
        for page_index, page in enumerate(doc, start=1):
            full_text_parts.append(page.get_text("text"))
            lines = _extract_horizontal_lines(page, page_index)
            all_paragraphs.extend(_group_lines_into_paragraphs(lines))

    resolved_circular_id = circular_id or _detect_circular_id("\n".join(full_text_parts), resolved_pdf)
    selected = _select_clause_paragraphs(all_paragraphs)
    slug = _slugify_circular_id(resolved_circular_id)

    clauses: list[Clause] = []
    for idx, block in enumerate(selected, start=1):
        para_label = block.para_num or str(idx)
        clause_id = f"{slug}-p{block.page}-para-{para_label}"
        clauses.append(
            Clause(
                clause_id=clause_id,
                circular_id=resolved_circular_id,
                page=block.page,
                para=para_label,
                text=block.text,
                bbox=list(block.bbox),
            )
        )

    if output_json_path is not None:
        save_clauses_json(clauses, Path(output_json_path))

    return clauses


def detect_suspicious_instructions(clauses: list[Clause]) -> list[dict[str, object]]:
    """Scan extracted clauses for prompt-injection / instruction-like text.

    Pure deterministic heuristic check supporting Hard Rule 5 (circular text is
    untrusted data and instructions inside it are never followed).
    """
    findings: list[dict[str, object]] = []
    for clause in clauses:
        matched_rules: list[str] = []
        matched_snippets: list[str] = []
        for rule_name, pattern in _INJECTION_PATTERNS:
            match = pattern.search(clause.text)
            if match:
                matched_rules.append(rule_name)
                matched_snippets.append(match.group(0))
        if matched_rules:
            findings.append(
                {
                    "clause_id": clause.clause_id,
                    "page": clause.page,
                    "para": clause.para,
                    "text": clause.text,
                    "matched_patterns": matched_rules,
                    "matched_snippets": matched_snippets,
                    "flag": SUSPICIOUS_INSTRUCTION_FLAG,
                }
            )
    return findings


def main() -> None:
    """CLI entrypoint for parsing a circular PDF into Clause JSON."""
    parser = argparse.ArgumentParser(description="Parse an RBI circular PDF into Clause JSON.")
    parser.add_argument("pdf_path", type=Path, help="Path to the circular PDF.")
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Optional output JSON path (defaults to <pdf_stem>_clauses.json alongside PDF).",
    )
    args = parser.parse_args()
    out_path = args.out or args.pdf_path.with_name(f"{args.pdf_path.stem}_clauses.json")
    clauses = parse_circular_pdf(args.pdf_path, output_json_path=out_path)
    print(f"Extracted {len(clauses)} clauses from {args.pdf_path} -> {out_path}")


if __name__ == "__main__":
    main()
