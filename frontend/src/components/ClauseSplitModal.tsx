import { useEffect, useState } from "react";
import { FileText, X } from "lucide-react";
import { getClauseHighlight, getPdfPageImageUrl } from "../api";
import type { ClauseHighlight, Rule } from "../types";
import { extractLeafConditions, ruleToPlainEnglish } from "../utils/ruleHelpers";

interface ClauseSplitModalProps {
  clauseId: string;
  runId: string;
  draftRule?: Rule | null;
  selectedConditionText?: string | null;
  onClose: () => void;
}

export function ClauseSplitModal({
  clauseId,
  runId,
  draftRule,
  selectedConditionText,
  onClose,
}: ClauseSplitModalProps) {
  const [highlight, setHighlight] = useState<ClauseHighlight | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    getClauseHighlight(clauseId)
      .then((data) => {
        if (!cancelled) setHighlight(data);
      })
      .catch((err: unknown) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "Failed to load clause highlight");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [clauseId]);

  const leaves = draftRule ? extractLeafConditions(draftRule.when) : [];

  const overlayStyle = (() => {
    if (!highlight?.bbox || highlight.bbox.length !== 4) return null;
    const [x0, y0, x1, y1] = highlight.bbox;
    const w = highlight.page_width || 595;
    const h = highlight.page_height || 842;
    return {
      left: `${(x0 / w) * 100}%`,
      top: `${(y0 / h) * 100}%`,
      width: `${((x1 - x0) / w) * 100}%`,
      height: `${((y1 - y0) / h) * 100}%`,
    };
  })();

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Clause provenance split view"
      style={{
        position: "fixed",
        inset: 0,
        background: "rgba(15, 76, 92, 0.45)",
        zIndex: 50,
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        padding: 24,
      }}
    >
      <div
        className="card"
        style={{
          width: "min(1220px, 96vw)",
          maxHeight: "90vh",
          overflowY: "auto",
        }}
      >
        <div className="card-title">
          <span style={{ display: "inline-flex", alignItems: "center", gap: 8 }}>
            <FileText size={20} color="#0F4C5C" />
            Source Clause Provenance Split View — {clauseId}
          </span>
          <button type="button" className="btn btn-secondary" onClick={onClose}>
            <X size={16} /> Close
          </button>
        </div>

        {loading && <p className="muted">Loading circular page and bounding box...</p>}
        {error && <div className="error-banner">{error}</div>}

        {highlight && !loading && (
          <div className="split-view">
            <div>
              <div className="info-banner" style={{ marginBottom: 12 }}>
                <strong>{highlight.circular_id}</strong> · Page {highlight.page} · Paragraph {highlight.para}
              </div>

              {selectedConditionText && (
                <div style={{ marginBottom: 12 }}>
                  <div style={{ fontWeight: 700, marginBottom: 4 }}>Selected Rule Condition:</div>
                  <div className="condition-btn" style={{ borderColor: "#C2410C", background: "#FFF7ED" }}>
                    {selectedConditionText}
                  </div>
                </div>
              )}

              <div style={{ fontWeight: 700, marginBottom: 6 }}>Extracted Source Clause Text</div>
              <div
                style={{
                  background: "#EAF2F3",
                  border: "1px solid #D3E2E5",
                  borderRadius: 10,
                  padding: 14,
                  marginBottom: 16,
                }}
              >
                {highlight.text}
              </div>

              {draftRule && (
                <>
                  <div style={{ fontWeight: 700, marginBottom: 6 }}>Rule Summary &amp; Conditions</div>
                  <p style={{ marginTop: 0 }}>{ruleToPlainEnglish(draftRule)}</p>
                  {leaves.map((item) => (
                    <div key={item.path} className="condition-btn" style={{ cursor: "default" }}>
                      <strong>{item.path}:</strong> {item.text}
                    </div>
                  ))}
                </>
              )}
            </div>

            <div>
              <div style={{ fontWeight: 700, marginBottom: 6 }}>
                Circular PDF Page {highlight.page} (Highlighted Bounding Box)
              </div>
              <div className="pdf-frame">
                <img
                  src={getPdfPageImageUrl(highlight.run_id || runId, highlight.page)}
                  alt={`Circular page ${highlight.page}`}
                  className="pdf-page-img"
                />
                {overlayStyle && <div className="pdf-highlight-box" style={overlayStyle} />}
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
