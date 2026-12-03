import { useEffect, useState } from "react";
import { ShieldCheck } from "lucide-react";
import { getScorecard, updateScorecardConfig } from "../api";
import type { ScorecardData } from "../types";

export function ScorecardView() {
  const [data, setData] = useState<ScorecardData | null>(null);
  const [baselineInput, setBaselineInput] = useState("240");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadScorecard = async () => {
    setLoading(true);
    setError(null);
    try {
      const sc = await getScorecard();
      setData(sc);
      setBaselineInput(String(sc.manual_baseline_minutes));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load scorecard");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void loadScorecard();
  }, []);

  const handleSaveBaseline = async () => {
    const val = Number(baselineInput);
    if (!Number.isFinite(val) || val < 1) {
      setError("Manual baseline must be at least 1 minute.");
      return;
    }
    setSaving(true);
    setError(null);
    try {
      const updated = await updateScorecardConfig(Math.round(val));
      setData(updated);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to update baseline config");
    } finally {
      setSaving(false);
    }
  };

  const speedupLabel = (() => {
    if (!data || data.elapsed_seconds === null || data.elapsed_seconds <= 0) return "-";
    const baselineSec = data.manual_baseline_minutes * 60;
    return `${Math.round(baselineSec / data.elapsed_seconds)}x faster`;
  })();

  return (
    <div>
      {error && <div className="error-banner">{error}</div>}

      <div className="card">
        <div className="card-title">
          <span>PoC Governance &amp; Performance Scorecard</span>
          <span className="chip chip-unsupported">measured on synthetic data</span>
        </div>

        <div
          style={{
            display: "flex",
            alignItems: "flex-end",
            gap: 12,
            flexWrap: "wrap",
            marginBottom: 18,
            padding: 14,
            background: "var(--color-tint)",
            borderRadius: 10,
          }}
        >
          <div>
            <label htmlFor="manual-baseline-min" style={{ display: "block", fontWeight: 700, marginBottom: 4 }}>
              Manual Baseline Config (minutes from circular intake to approved rule)
            </label>
            <input
              id="manual-baseline-min"
              type="number"
              min={1}
              max={10080}
              className="form-input"
              style={{ width: 220 }}
              value={baselineInput}
              onChange={(e) => setBaselineInput(e.target.value)}
            />
          </div>
          <button type="button" className="btn btn-primary" disabled={saving} onClick={handleSaveBaseline}>
            {saving ? "Saving..." : "Update Manual Baseline"}
          </button>
          <button type="button" className="btn btn-secondary" disabled={loading} onClick={() => void loadScorecard()}>
            Refresh Scorecard
          </button>
        </div>

        {loading && !data ? (
          <p className="muted">Loading scorecard metrics...</p>
        ) : data ? (
          <div className="kpi-grid">
            <div className="kpi-card">
              <div className="kpi-label">Upload → Approved Time vs Manual</div>
              <div className="kpi-value">
                {data.elapsed_seconds !== null ? `${data.elapsed_seconds}s` : "No run yet"}
              </div>
              <div className="kpi-note">
                Manual baseline: {data.manual_baseline_minutes} min ({speedupLabel}) · {data.measurement_note}
              </div>
            </div>

            <div className="kpi-card">
              <div className="kpi-label">Traceability %</div>
              <div className="kpi-value">{data.traceability_pct}%</div>
              <div className="kpi-note">
                Rules &amp; obligations with source clause · {data.measurement_note}
              </div>
            </div>

            <div className="kpi-card">
              <div className="kpi-label">Extraction Precision / Recall</div>
              <div className="kpi-value">
                {data.extraction_precision_pct !== null && data.extraction_recall_pct !== null
                  ? `${data.extraction_precision_pct}% / ${data.extraction_recall_pct}%`
                  : "No run yet"}
              </div>
              <div className="kpi-note">
                Matched {data.matched_ground_truth}/{data.ground_truth_count} labelled clauses ·{" "}
                {data.measurement_note}
              </div>
            </div>

            <div className="kpi-card" style={{ borderColor: "#6EE7B7", background: "#F0FDF9" }}>
              <div className="kpi-label" style={{ display: "flex", alignItems: "center", gap: 6 }}>
                <ShieldCheck size={16} color="#0F6246" /> Unsafe Deployments
              </div>
              <div className="kpi-value" style={{ color: "#0F6246" }}>
                {data.unsafe_deployments}
              </div>
              <div className="kpi-note">
                Enforced: human approval + source clause required · {data.measurement_note}
              </div>
            </div>
          </div>
        ) : null}
      </div>
    </div>
  );
}
