"""SQLite persistence layer for runs, clauses, obligation registry, rule versions, and append-only audit log."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Literal

from app.schemas.clause import Clause
from app.schemas.mapping import MappingResult
from app.schemas.obligation import Obligation
from app.schemas.rule import Rule

_REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_DB_PATH = _REPO_ROOT / "data" / "jatayu.db"
DEFAULT_EXISTING_RULES_PATH = _REPO_ROOT / "data" / "rules" / "existing_rules.json"
DEFAULT_GROUND_TRUTH_PATH = _REPO_ROOT / "data" / "circulars" / "rbi_2023_24_88_ground_truth.json"
DEFAULT_SCORECARD_CONFIG_PATH = _REPO_ROOT / "data" / "scorecard_config.json"

AuditActor = Literal["AI", "CODE", "HUMAN"]

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    circular_id TEXT,
    pdf_path TEXT NOT NULL,
    status TEXT NOT NULL,
    current_step TEXT NOT NULL,
    state_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS clauses (
    clause_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    circular_id TEXT NOT NULL,
    page INTEGER NOT NULL,
    para TEXT NOT NULL,
    text TEXT NOT NULL,
    bbox_json TEXT,
    FOREIGN KEY (run_id) REFERENCES runs(run_id)
);

CREATE TABLE IF NOT EXISTS obligations (
    obligation_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    circular_id TEXT NOT NULL,
    clause_id TEXT NOT NULL,
    para TEXT NOT NULL,
    rule_id TEXT,
    rule_version INTEGER,
    supported INTEGER NOT NULL,
    unsupported_reason TEXT,
    mapping_status TEXT,
    obligation_json TEXT NOT NULL,
    PRIMARY KEY (run_id, obligation_id),
    FOREIGN KEY (run_id) REFERENCES runs(run_id)
);

CREATE TABLE IF NOT EXISTS rule_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT,
    rule_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('DRAFT', 'VALIDATED', 'APPROVED')),
    source_circular_id TEXT NOT NULL,
    source_para TEXT NOT NULL,
    source_clause_id TEXT,
    rule_json TEXT NOT NULL,
    approved_by TEXT,
    approved_at TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    audit_id TEXT NOT NULL UNIQUE,
    run_id TEXT NOT NULL,
    step TEXT NOT NULL,
    actor TEXT NOT NULL CHECK (actor IN ('AI', 'CODE', 'HUMAN')),
    actor_id TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    summary TEXT NOT NULL,
    details_json TEXT
);

CREATE TRIGGER IF NOT EXISTS trg_audit_log_no_update
BEFORE UPDATE ON audit_log
BEGIN
    SELECT RAISE(ABORT, 'audit_log is append-only');
END;

CREATE TRIGGER IF NOT EXISTS trg_audit_log_no_delete
BEFORE DELETE ON audit_log
BEGIN
    SELECT RAISE(ABORT, 'audit_log is append-only');
END;
"""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class SQLiteStore:
    """Thread-safe SQLite store for workflow state, obligation registry, rule versions, and audit logs."""

    def __init__(self, db_path: Path | str = DEFAULT_DB_PATH) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_schema(self) -> None:
        """Create required tables and append-only audit triggers if missing."""
        with self._lock, self._connect() as conn:
            conn.executescript(_SCHEMA_SQL)

    def seed_baseline_rules(self, rules_path: Path | str = DEFAULT_EXISTING_RULES_PATH) -> int:
        """Seed baseline rules from existing_rules.json if rule_versions has no entries for them."""
        path = Path(rules_path)
        if not path.exists():
            return 0
        raw = json.loads(path.read_text(encoding="utf-8"))
        seeded = 0
        with self._lock, self._connect() as conn:
            for item in raw:
                rule = Rule.model_validate(item)
                existing = conn.execute(
                    "SELECT 1 FROM rule_versions WHERE rule_id = ? AND version = ? AND status = ?",
                    (rule.rule_id, rule.version, rule.status),
                ).fetchone()
                if existing is None:
                    now = _utc_now()
                    conn.execute(
                        """
                        INSERT INTO rule_versions (
                            run_id, rule_id, version, status,
                            source_circular_id, source_para, source_clause_id,
                            rule_json, approved_by, approved_at, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            None,
                            rule.rule_id,
                            rule.version,
                            rule.status,
                            rule.source.circular_id,
                            rule.source.para,
                            rule.source.clause_id,
                            json.dumps(rule.model_dump(mode="json", by_alias=True)),
                            "system_baseline" if rule.status == "APPROVED" else None,
                            now if rule.status == "APPROVED" else None,
                            now,
                        ),
                    )
                    seeded += 1
        return seeded

    def reset(self, rules_path: Path | str = DEFAULT_EXISTING_RULES_PATH) -> int:
        """Drop and recreate all application and LangGraph checkpoint tables, then re-seed baseline rules."""
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                DROP TRIGGER IF EXISTS trg_audit_log_no_update;
                DROP TRIGGER IF EXISTS trg_audit_log_no_delete;
                DROP TABLE IF EXISTS audit_log;
                DROP TABLE IF EXISTS rule_versions;
                DROP TABLE IF EXISTS obligations;
                DROP TABLE IF EXISTS clauses;
                DROP TABLE IF EXISTS runs;
                DROP TABLE IF EXISTS checkpoints;
                DROP TABLE IF EXISTS writes;
                """
            )
            conn.executescript(_SCHEMA_SQL)
        return self.seed_baseline_rules(rules_path)

    def create_or_update_run(
        self,
        *,
        run_id: str,
        circular_id: str | None,
        pdf_path: str,
        status: str,
        current_step: str,
        state: dict[str, Any],
    ) -> None:
        """Insert or update a workflow run snapshot."""
        now = _utc_now()
        serialized = json.dumps(state, ensure_ascii=False)
        with self._lock, self._connect() as conn:
            existing = conn.execute(
                "SELECT created_at FROM runs WHERE run_id = ?",
                (run_id,),
            ).fetchone()
            created_at = existing["created_at"] if existing else now
            conn.execute(
                """
                INSERT INTO runs (run_id, circular_id, pdf_path, status, current_step, state_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id) DO UPDATE SET
                    circular_id = excluded.circular_id,
                    pdf_path = excluded.pdf_path,
                    status = excluded.status,
                    current_step = excluded.current_step,
                    state_json = excluded.state_json,
                    updated_at = excluded.updated_at
                """,
                (run_id, circular_id, pdf_path, status, current_step, serialized, created_at, now),
            )

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        """Fetch a run record and parsed state dictionary by run_id."""
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            if row is None:
                return None
            return {
                "run_id": row["run_id"],
                "circular_id": row["circular_id"],
                "pdf_path": row["pdf_path"],
                "status": row["status"],
                "current_step": row["current_step"],
                "state": json.loads(row["state_json"]),
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
            }

    def save_clauses(self, run_id: str, clauses: list[Clause]) -> None:
        """Persist extracted Clause objects with bounding boxes for UI highlight lookups."""
        with self._lock, self._connect() as conn:
            for clause in clauses:
                conn.execute(
                    """
                    INSERT INTO clauses (clause_id, run_id, circular_id, page, para, text, bbox_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(clause_id) DO UPDATE SET
                        run_id = excluded.run_id,
                        circular_id = excluded.circular_id,
                        page = excluded.page,
                        para = excluded.para,
                        text = excluded.text,
                        bbox_json = excluded.bbox_json
                    """,
                    (
                        clause.clause_id,
                        run_id,
                        clause.circular_id,
                        clause.page,
                        clause.para,
                        clause.text,
                        json.dumps(clause.bbox) if clause.bbox is not None else None,
                    ),
                )

    def upsert_obligations(
        self,
        *,
        run_id: str,
        obligations: list[Obligation],
        mappings: list[MappingResult] | None = None,
        linked_rules: dict[str, tuple[str, int]] | None = None,
    ) -> None:
        """Upsert obligations into the obligation -> clause -> rule registry."""
        mapping_by_id = {m.obligation_id: m for m in (mappings or [])}
        rules_by_ob = linked_rules or {}
        with self._lock, self._connect() as conn:
            for ob in obligations:
                mapping = mapping_by_id.get(ob.obligation_id)
                rule_id: str | None = None
                rule_version: int | None = None
                if ob.obligation_id in rules_by_ob:
                    rule_id, rule_version = rules_by_ob[ob.obligation_id]
                elif mapping is not None and mapping.affects_rule:
                    rule_id = mapping.affects_rule

                conn.execute(
                    """
                    INSERT INTO obligations (
                        obligation_id, run_id, circular_id, clause_id, para,
                        rule_id, rule_version, supported, unsupported_reason,
                        mapping_status, obligation_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(run_id, obligation_id) DO UPDATE SET
                        rule_id = COALESCE(excluded.rule_id, obligations.rule_id),
                        rule_version = COALESCE(excluded.rule_version, obligations.rule_version),
                        supported = excluded.supported,
                        unsupported_reason = excluded.unsupported_reason,
                        mapping_status = COALESCE(excluded.mapping_status, obligations.mapping_status),
                        obligation_json = excluded.obligation_json
                    """,
                    (
                        ob.obligation_id,
                        run_id,
                        ob.source.circular_id,
                        ob.source.clause_id,
                        ob.source.para,
                        rule_id,
                        rule_version,
                        1 if ob.supported else 0,
                        ob.unsupported_reason,
                        mapping.status if mapping else None,
                        json.dumps(ob.model_dump(mode="json"), ensure_ascii=False),
                    ),
                )

    def save_rule_version(
        self,
        *,
        run_id: str | None,
        rule: Rule,
        approved_by: str | None = None,
    ) -> None:
        """Persist a rule version snapshot, enforcing source provenance and human approval."""
        if not rule.source.circular_id.strip() or not rule.source.para.strip():
            raise ValueError("Cannot persist rule without source circular_id and para")
        if rule.status == "APPROVED" and not (approved_by and approved_by.strip()):
            raise PermissionError("APPROVED rule version requires non-empty human reviewer_id")

        now = _utc_now()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO rule_versions (
                    run_id, rule_id, version, status,
                    source_circular_id, source_para, source_clause_id,
                    rule_json, approved_by, approved_at, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    rule.rule_id,
                    rule.version,
                    rule.status,
                    rule.source.circular_id,
                    rule.source.para,
                    rule.source.clause_id,
                    json.dumps(rule.model_dump(mode="json", by_alias=True), ensure_ascii=False),
                    approved_by if rule.status == "APPROVED" else None,
                    now if rule.status == "APPROVED" else None,
                    now,
                ),
            )

    def append_audit_log(
        self,
        *,
        run_id: str,
        step: str,
        actor: AuditActor,
        summary: str,
        actor_id: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Append an immutable entry to the audit_log table."""
        if actor not in ("AI", "CODE", "HUMAN"):
            raise ValueError(f"Invalid audit actor: {actor!r}")

        resolved_actor_id = (actor_id or actor).strip()
        if step == "record_approval" and (actor != "HUMAN" or not actor_id or not actor_id.strip()):
            raise PermissionError("Approval audit record must be authored by a HUMAN with reviewer_id")

        entry = {
            "audit_id": f"AUD-{uuid.uuid4().hex[:12]}",
            "run_id": run_id,
            "step": step,
            "actor": actor,
            "actor_id": resolved_actor_id,
            "timestamp": _utc_now(),
            "summary": summary,
            "details": details or {},
        }
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO audit_log (audit_id, run_id, step, actor, actor_id, timestamp, summary, details_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    entry["audit_id"],
                    entry["run_id"],
                    entry["step"],
                    entry["actor"],
                    entry["actor_id"],
                    entry["timestamp"],
                    entry["summary"],
                    json.dumps(entry["details"], ensure_ascii=False),
                ),
            )
        return entry

    def get_audit_log(self, run_id: str) -> list[dict[str, Any]]:
        """Return ordered append-only audit log entries for a run."""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT audit_id, run_id, step, actor, actor_id, timestamp, summary, details_json "
                "FROM audit_log WHERE run_id = ? ORDER BY id ASC",
                (run_id,),
            ).fetchall()
            return [
                {
                    "audit_id": r["audit_id"],
                    "run_id": r["run_id"],
                    "step": r["step"],
                    "actor": r["actor"],
                    "actor_id": r["actor_id"],
                    "timestamp": r["timestamp"],
                    "summary": r["summary"],
                    "details": json.loads(r["details_json"]) if r["details_json"] else {},
                }
                for r in rows
            ]

    def get_clause_highlight(self, clause_id: str) -> dict[str, Any] | None:
        """Retrieve clause text, bounding box, page dimensions, and linked obligations/rules."""
        with self._lock, self._connect() as conn:
            clause_row = conn.execute(
                "SELECT * FROM clauses WHERE clause_id = ?",
                (clause_id,),
            ).fetchone()
            if clause_row is None:
                return None
            run_row = conn.execute(
                "SELECT pdf_path FROM runs WHERE run_id = ?",
                (clause_row["run_id"],),
            ).fetchone()
            ob_rows = conn.execute(
                "SELECT obligation_id, rule_id, rule_version, supported, mapping_status "
                "FROM obligations WHERE clause_id = ?",
                (clause_id,),
            ).fetchall()

        page_width = 595.0
        page_height = 842.0
        if run_row is not None and Path(run_row["pdf_path"]).exists():
            try:
                import pymupdf

                with pymupdf.open(run_row["pdf_path"]) as doc:
                    page_idx = int(clause_row["page"]) - 1
                    if 0 <= page_idx < len(doc):
                        rect = doc[page_idx].rect
                        page_width = float(rect.width)
                        page_height = float(rect.height)
            except Exception:
                pass

        return {
            "clause_id": clause_row["clause_id"],
            "run_id": clause_row["run_id"],
            "circular_id": clause_row["circular_id"],
            "page": clause_row["page"],
            "page_width": page_width,
            "page_height": page_height,
            "para": clause_row["para"],
            "text": clause_row["text"],
            "bbox": json.loads(clause_row["bbox_json"]) if clause_row["bbox_json"] else None,
            "linked_obligations": [
                {
                    "obligation_id": r["obligation_id"],
                    "rule_id": r["rule_id"],
                    "rule_version": r["rule_version"],
                    "supported": bool(r["supported"]),
                    "mapping_status": r["mapping_status"],
                }
                for r in ob_rows
            ],
        }

    def get_obligation_registry(self, run_id: str | None = None) -> list[dict[str, Any]]:
        """Return obligation -> clause -> rule -> approver registry rows."""
        with self._lock, self._connect() as conn:
            if run_id:
                rows = conn.execute(
                    """
                    SELECT o.run_id, o.obligation_id, o.circular_id, o.clause_id, o.para,
                           o.rule_id, o.rule_version, o.supported, o.unsupported_reason, o.mapping_status,
                           c.page, c.text AS clause_text,
                           (
                               SELECT rv.approved_by FROM rule_versions rv
                               WHERE rv.rule_id = o.rule_id AND rv.version = o.rule_version AND rv.status = 'APPROVED'
                               ORDER BY rv.id DESC LIMIT 1
                           ) AS approved_by,
                           (
                               SELECT rv.status FROM rule_versions rv
                               WHERE rv.rule_id = o.rule_id AND rv.version = o.rule_version
                               ORDER BY rv.id DESC LIMIT 1
                           ) AS rule_status
                    FROM obligations o
                    LEFT JOIN clauses c ON c.clause_id = o.clause_id
                    WHERE o.run_id = ?
                    ORDER BY o.obligation_id ASC
                    """,
                    (run_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT o.run_id, o.obligation_id, o.circular_id, o.clause_id, o.para,
                           o.rule_id, o.rule_version, o.supported, o.unsupported_reason, o.mapping_status,
                           c.page, c.text AS clause_text,
                           (
                               SELECT rv.approved_by FROM rule_versions rv
                               WHERE rv.rule_id = o.rule_id AND rv.version = o.rule_version AND rv.status = 'APPROVED'
                               ORDER BY rv.id DESC LIMIT 1
                           ) AS approved_by,
                           (
                               SELECT rv.status FROM rule_versions rv
                               WHERE rv.rule_id = o.rule_id AND rv.version = o.rule_version
                               ORDER BY rv.id DESC LIMIT 1
                           ) AS rule_status
                    FROM obligations o
                    LEFT JOIN clauses c ON c.clause_id = o.clause_id
                    ORDER BY o.run_id DESC, o.obligation_id ASC
                    """
                ).fetchall()

            return [
                {
                    "run_id": r["run_id"],
                    "obligation_id": r["obligation_id"],
                    "circular_id": r["circular_id"],
                    "clause_id": r["clause_id"],
                    "para": r["para"],
                    "page": r["page"],
                    "rule_id": r["rule_id"],
                    "rule_version": r["rule_version"],
                    "rule_status": r["rule_status"],
                    "approved_by": r["approved_by"],
                    "supported": bool(r["supported"]),
                    "unsupported_reason": r["unsupported_reason"],
                    "mapping_status": r["mapping_status"],
                }
                for r in rows
            ]

    def get_scorecard(
        self,
        *,
        ground_truth_path: Path | str = DEFAULT_GROUND_TRUTH_PATH,
        config_path: Path | str = DEFAULT_SCORECARD_CONFIG_PATH,
    ) -> dict[str, Any]:
        """Compute PoC scorecard metrics against manual baseline and labelled ground truth."""
        cfg_path = Path(config_path)
        manual_baseline_minutes = 240
        if cfg_path.exists():
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            manual_baseline_minutes = int(cfg.get("manual_baseline_minutes", 240))

        gt_path = Path(ground_truth_path)
        gt_items = json.loads(gt_path.read_text(encoding="utf-8")) if gt_path.exists() else []

        with self._lock, self._connect() as conn:
            latest = conn.execute(
                "SELECT run_id, status, created_at, updated_at, state_json FROM runs ORDER BY updated_at DESC LIMIT 1"
            ).fetchone()

            unsafe_count = conn.execute(
                """
                SELECT COUNT(*) AS cnt FROM rule_versions
                WHERE status = 'APPROVED'
                  AND (approved_by IS NULL OR TRIM(approved_by) = '' OR TRIM(source_circular_id) = '' OR TRIM(source_para) = '')
                """
            ).fetchone()["cnt"]

            all_rules = conn.execute(
                "SELECT source_circular_id, source_para FROM rule_versions"
            ).fetchall()

            all_obs = conn.execute(
                "SELECT circular_id, clause_id, para FROM obligations"
            ).fetchall()

        elapsed_seconds: float | None = None
        precision: float | None = None
        recall: float | None = None
        matched_gt = 0
        extracted_count = 0

        if latest is not None:
            start_dt = datetime.fromisoformat(latest["created_at"])
            end_dt = datetime.fromisoformat(latest["updated_at"])
            elapsed_seconds = round(max(0.0, (end_dt - start_dt).total_seconds()), 2)

            state = json.loads(latest["state_json"])
            extracted_obs = state.get("obligations", [])
            extracted_count = len(extracted_obs)

            if gt_items and extracted_obs:
                gt_by_para = {str(item["para"]): item for item in gt_items}
                for ob in extracted_obs:
                    para = str(ob.get("source", {}).get("para", ""))
                    gt = gt_by_para.get(para)
                    if gt is None:
                        continue
                    thresh_val = (ob.get("threshold") or {}).get("value")
                    if (
                        ob.get("effect") == gt.get("effect")
                        and bool(ob.get("supported")) == bool(gt.get("supported"))
                        and thresh_val == gt.get("threshold_value")
                        and set(ob.get("categories") or []) == set(gt.get("categories") or [])
                    ):
                        matched_gt += 1
                precision = round((matched_gt / extracted_count) * 100.0, 1) if extracted_count else 0.0
                recall = round((matched_gt / len(gt_items)) * 100.0, 1) if gt_items else 0.0

        traceable_rules = sum(
            1 for r in all_rules if str(r["source_circular_id"]).strip() and str(r["source_para"]).strip()
        )
        traceable_obs = sum(
            1
            for o in all_obs
            if str(o["circular_id"]).strip() and str(o["clause_id"]).strip() and str(o["para"]).strip()
        )
        total_trace_items = len(all_rules) + len(all_obs)
        traceability_pct = (
            round(((traceable_rules + traceable_obs) / total_trace_items) * 100.0, 1)
            if total_trace_items > 0
            else 100.0
        )

        return {
            "latest_run_id": latest["run_id"] if latest else None,
            "latest_run_status": latest["status"] if latest else None,
            "elapsed_seconds": elapsed_seconds,
            "manual_baseline_minutes": manual_baseline_minutes,
            "traceability_pct": traceability_pct,
            "extraction_precision_pct": precision,
            "extraction_recall_pct": recall,
            "ground_truth_count": len(gt_items),
            "extracted_count": extracted_count,
            "matched_ground_truth": matched_gt,
            "unsafe_deployments": int(unsafe_count),
            "data_label": "SYNTHETIC",
            "measurement_note": "measured on synthetic data",
        }

    def get_metrics(self) -> dict[str, Any]:
        """Compute PoC governance and pipeline metrics from SQLite."""
        with self._lock, self._connect() as conn:
            run_rows = conn.execute("SELECT status, COUNT(*) AS cnt FROM runs GROUP BY status").fetchall()
            runs_by_status = {r["status"]: r["cnt"] for r in run_rows}
            total_runs = sum(runs_by_status.values())

            ob_row = conn.execute(
                "SELECT COUNT(*) AS total, "
                "COALESCE(SUM(CASE WHEN supported = 1 THEN 1 ELSE 0 END), 0) AS sup, "
                "COALESCE(SUM(CASE WHEN supported = 0 THEN 1 ELSE 0 END), 0) AS unsup "
                "FROM obligations"
            ).fetchone()

            rule_rows = conn.execute("SELECT status, COUNT(*) AS cnt FROM rule_versions GROUP BY status").fetchall()
            rules_by_status = {r["status"]: r["cnt"] for r in rule_rows}

            audit_count = conn.execute("SELECT COUNT(*) AS cnt FROM audit_log").fetchone()["cnt"]

            latest_run = conn.execute(
                "SELECT run_id, status, state_json, updated_at FROM runs ORDER BY updated_at DESC LIMIT 1"
            ).fetchone()
            latest_backtest: dict[str, Any] | None = None
            if latest_run is not None:
                state = json.loads(latest_run["state_json"])
                if state.get("backtest_report"):
                    latest_backtest = state["backtest_report"]

            return {
                "total_runs": total_runs,
                "runs_by_status": runs_by_status,
                "total_obligations": ob_row["total"] if ob_row else 0,
                "supported_obligations": ob_row["sup"] if ob_row else 0,
                "unsupported_obligations": ob_row["unsup"] if ob_row else 0,
                "rule_versions_by_status": rules_by_status,
                "total_audit_events": audit_count,
                "latest_backtest": latest_backtest,
                "data_label": "SYNTHETIC",
            }
