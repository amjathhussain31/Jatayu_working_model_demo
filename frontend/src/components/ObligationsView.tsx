import { AlertTriangle, CheckCircle2, FileSearch } from "lucide-react";
import type { Obligation } from "../types";

interface ObligationsViewProps {
  obligations: Obligation[];
  onInspectClause: (clauseId: string) => void;
}

export function ObligationsView({ obligations, onInspectClause }: ObligationsViewProps) {
  if (obligations.length === 0) {
    return (
      <div className="card">
        <div className="card-title">2. Extracted Regulatory Obligations</div>
        <p className="muted">Upload or run a circular to view extracted obligations.</p>
      </div>
    );
  }

  return (
    <div className="card">
      <div className="card-title">
        <span>Extracted Regulatory Obligations ({obligations.length})</span>
        <span className="chip chip-ai">AI Extractor · Grounded Quotes Only</span>
      </div>

      <table className="data-table">
        <thead>
          <tr>
            <th>Obligation</th>
            <th>Source Clause</th>
            <th>Applies</th>
            <th>Confidence</th>
            <th>Condition / Effect</th>
            <th>Supportability</th>
          </tr>
        </thead>
        <tbody>
          {obligations.map((ob) => {
            const pct = Math.round(ob.confidence * 100);
            const thresholdText = ob.threshold
              ? `${ob.threshold.field} ${ob.threshold.inclusive ? "<=" : "<"} ${ob.threshold.value.toLocaleString()}`
              : "No numeric threshold";
            return (
              <tr key={ob.obligation_id}>
                <td>
                  <div style={{ fontWeight: 700 }}>{ob.obligation_id}</div>
                  {ob.quote && (
                    <div className="muted" style={{ marginTop: 4, maxWidth: 340 }}>
                      “{ob.quote.slice(0, 120)}
                      {ob.quote.length > 120 ? "..." : ""}”
                    </div>
                  )}
                </td>
                <td>
                  <button
                    type="button"
                    className="btn btn-secondary"
                    style={{ padding: "5px 10px" }}
                    onClick={() => onInspectClause(ob.source.clause_id)}
                  >
                    <FileSearch size={15} />
                    Para {ob.source.para}
                  </button>
                </td>
                <td>
                  {ob.applies_to_bank ? (
                    <span className="chip chip-pass">
                      <CheckCircle2 size={14} /> Yes
                    </span>
                  ) : (
                    <span className="chip chip-code">No</span>
                  )}
                </td>
                <td>
                  <div style={{ fontWeight: 600, marginBottom: 4 }}>{pct}%</div>
                  <div className="confidence-track">
                    <div className="confidence-fill" style={{ width: `${pct}%` }} />
                  </div>
                </td>
                <td>
                  <div>
                    <strong>{ob.effect}</strong> · {thresholdText}
                  </div>
                  {ob.categories.length > 0 && (
                    <div className="muted" style={{ marginTop: 4 }}>
                      Categories: {ob.categories.join(", ")}
                    </div>
                  )}
                </td>
                <td>
                  {ob.supported ? (
                    <span className="chip chip-pass">Machine-checkable DSL</span>
                  ) : (
                    <div>
                      <span className="chip chip-unsupported">
                        <AlertTriangle size={14} /> Unsupported - manual handling
                      </span>
                      {ob.unsupported_reason && (
                        <div className="muted" style={{ marginTop: 6, maxWidth: 280 }}>
                          {ob.unsupported_reason}
                        </div>
                      )}
                    </div>
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
