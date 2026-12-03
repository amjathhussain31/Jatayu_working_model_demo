import { useEffect, useState } from "react";
import { Check, Edit3, FileSearch, RotateCcw } from "lucide-react";
import type { BacktestReport, ImpactSummary, Obligation, Rule } from "../types";
import { ruleToPlainEnglish } from "../utils/ruleHelpers";

interface ApprovalViewProps {
  runStatus: string;
  targetObligation?: Obligation | null;
  oldRule?: Rule | null;
  draftRule?: Rule | null;
  backtestReport?: BacktestReport | null;
  impactSummary?: ImpactSummary | null;
  loading: boolean;
  onInspectClause: (clauseId: string) => void;
  onApprove: (reviewerId: string, comment: string) => void;
  onReject: (reviewerId: string, comment: string) => void;
  onEditRule: (reviewerId: string, editedRule: Rule, comment: string) => Promise<void>;
}

export function ApprovalView({
  runStatus,
  targetObligation,
  oldRule,
  draftRule,
  backtestReport,
  impactSummary,
  loading,
  onInspectClause,
  onApprove,
  onReject,
  onEditRule,
}: ApprovalViewProps) {
  const [reviewerId, setReviewerId] = useState("compliance_officer_1");
  const [comment, setComment] = useState("");
  const [showRejectBox, setShowRejectBox] = useState(false);
  const [showEditBox, setShowEditBox] = useState(false);
  const [editedJson, setEditedJson] = useState("");
  const [localError, setLocalError] = useState<string | null>(null);

  useEffect(() => {
    if (draftRule) {
      setEditedJson(JSON.stringify(draftRule, null, 2));
    }
  }, [draftRule]);

  if (!draftRule) {
    return (
      <div className="card">
        <div className="card-title">7. Human Approval Gate</div>
        <p className="muted">Approval gate activates once validation and backtesting complete.</p>
      </div>
    );
  }

  const isPaused = runStatus === "AWAITING_APPROVAL";
  const isApproved = runStatus === "APPROVED";

  const handleApprove = () => {
    if (!reviewerId.trim()) {
      setLocalError("Reviewer ID is required before approving.");
      return;
    }
    setLocalError(null);
    onApprove(reviewerId.trim(), comment.trim());
  };

  const handleReject = () => {
    if (!reviewerId.trim()) {
      setLocalError("Reviewer ID is required before rejecting.");
      return;
    }
    if (!comment.trim()) {
      setLocalError("A rejection comment is required so the Rule Author can revise the draft.");
      return;
    }
    setLocalError(null);
    onReject(reviewerId.trim(), comment.trim());
    setShowRejectBox(false);
  };

  const handleSaveEdit = async () => {
    if (!reviewerId.trim()) {
      setLocalError("Reviewer ID is required before editing.");
      return;
    }
    try {
      const parsed = JSON.parse(editedJson) as Rule;
      setLocalError(null);
      await onEditRule(reviewerId.trim(), parsed, comment.trim());
      setShowEditBox(false);
    } catch (err) {
      setLocalError(err instanceof Error ? err.message : "Invalid rule JSON or failed deterministic validation.");
    }
  };

  return (
    <div>
      <div className="card">
        <div className="card-title">
          <span>Human-in-the-Loop Approval Gate</span>
          <span className={`chip ${isApproved ? "chip-pass" : "chip-human"}`}>
            {isApproved ? "APPROVED (Human Signed-Off)" : `Status: ${runStatus}`}
          </span>
        </div>

        <div className="approval-three-col">
          {/* Column 1: Source Clause */}
          <div className="code-panel" style={{ padding: 14 }}>
            <div style={{ fontWeight: 700, color: "#0F4C5C", marginBottom: 8 }}>
              1. Source Clause ({targetObligation?.source.circular_id})
            </div>
            <div className="muted" style={{ marginBottom: 8 }}>
              Para {targetObligation?.source.para} · {targetObligation?.source.clause_id}
            </div>
            <p style={{ marginTop: 0 }}>{targetObligation?.quote || targetObligation?.applicability_reason}</p>
            {targetObligation?.source.clause_id && (
              <button
                type="button"
                className="btn btn-secondary"
                onClick={() => onInspectClause(targetObligation.source.clause_id)}
              >
                <FileSearch size={16} /> Highlight in PDF
              </button>
            )}
          </div>

          {/* Column 2: Rule Diff */}
          <div className="code-panel" style={{ padding: 14 }}>
            <div style={{ fontWeight: 700, color: "#1E8A7D", marginBottom: 8 }}>
              2. Rule Change ({draftRule.rule_id} v{oldRule?.version ?? "?"} → v{draftRule.version})
            </div>
            <p style={{ marginTop: 0 }}>{ruleToPlainEnglish(draftRule)}</p>
            <pre
              style={{
                margin: 0,
                padding: 10,
                background: "#EAF2F3",
                borderRadius: 8,
                fontFamily: "var(--font-mono)",
                fontSize: 14,
                overflowX: "auto",
                maxHeight: 240,
              }}
            >
              {JSON.stringify(draftRule.when, null, 2)}
            </pre>
          </div>

          {/* Column 3: Backtest & Impact */}
          <div className="code-panel" style={{ padding: 14 }}>
            <div style={{ fontWeight: 700, color: "#C2410C", marginBottom: 8 }}>
              3. Backtest &amp; Impact ({backtestReport?.data_label ?? "SYNTHETIC"})
            </div>
            {backtestReport && (
              <div style={{ marginBottom: 10 }}>
                <div>
                  <strong>{backtestReport.prompts_removed.toLocaleString()}</strong> AFA prompts removed (
                  {backtestReport.impacted_pct}% of {backtestReport.total_transactions.toLocaleString()}{" "}
                  SYNTHETIC txns)
                </div>
                <div className="muted" style={{ marginTop: 4 }}>
                  Before: {backtestReport.afa_required_before.toLocaleString()} → After:{" "}
                  {backtestReport.afa_required_after.toLocaleString()}
                </div>
              </div>
            )}
            {impactSummary && <p style={{ margin: 0 }}>{impactSummary.summary}</p>}
          </div>
        </div>

        {localError && (
          <div className="error-banner" style={{ marginTop: 16 }}>
            <span>{localError}</span>
          </div>
        )}

        {isPaused && (
          <div
            style={{
              marginTop: 18,
              paddingTop: 16,
              borderTop: "1px solid var(--color-border)",
              display: "flex",
              flexDirection: "column",
              gap: 12,
            }}
          >
            <div style={{ display: "grid", gridTemplateColumns: "1fr 2fr", gap: 12 }}>
              <div>
                <label htmlFor="reviewer-id-input" style={{ display: "block", fontWeight: 700, marginBottom: 4 }}>
                  Reviewer ID (Required)
                </label>
                <input
                  id="reviewer-id-input"
                  type="text"
                  className="form-input"
                  value={reviewerId}
                  onChange={(e) => setReviewerId(e.target.value)}
                  placeholder="e.g. compliance_officer_1"
                />
              </div>
              <div>
                <label htmlFor="reviewer-comment-input" style={{ display: "block", fontWeight: 700, marginBottom: 4 }}>
                  Review Comment {showRejectBox ? "(Required for Reject)" : "(Optional for Approve/Edit)"}
                </label>
                <input
                  id="reviewer-comment-input"
                  type="text"
                  className="form-input"
                  value={comment}
                  onChange={(e) => setComment(e.target.value)}
                  placeholder="Enter sign-off note or rejection feedback..."
                />
              </div>
            </div>

            <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
              <button type="button" className="btn btn-human" disabled={loading} onClick={handleApprove}>
                <Check size={16} /> Approve Rule (Human Sign-off)
              </button>
              <button
                type="button"
                className="btn btn-danger-outline"
                disabled={loading}
                onClick={() => {
                  if (!showRejectBox) {
                    setShowRejectBox(true);
                    setShowEditBox(false);
                  } else {
                    handleReject();
                  }
                }}
              >
                <RotateCcw size={16} /> {showRejectBox ? "Submit Rejection to Author" : "Reject"}
              </button>
              <button
                type="button"
                className="btn btn-secondary"
                disabled={loading}
                onClick={() => {
                  setShowEditBox((prev) => !prev);
                  setShowRejectBox(false);
                }}
              >
                <Edit3 size={16} /> {showEditBox ? "Cancel Edit" : "Edit Rule JSON"}
              </button>
            </div>

            {showEditBox && (
              <div style={{ marginTop: 8 }}>
                <label htmlFor="edit-rule-json" style={{ display: "block", fontWeight: 700, marginBottom: 6 }}>
                  Edit Draft Rule JSON (Validated deterministically before saving)
                </label>
                <textarea
                  id="edit-rule-json"
                  rows={14}
                  className="form-textarea"
                  style={{ fontFamily: "var(--font-mono)" }}
                  value={editedJson}
                  onChange={(e) => setEditedJson(e.target.value)}
                />
                <div style={{ marginTop: 8 }}>
                  <button type="button" className="btn btn-primary" disabled={loading} onClick={handleSaveEdit}>
                    Validate &amp; Re-run Backtest
                  </button>
                </div>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
