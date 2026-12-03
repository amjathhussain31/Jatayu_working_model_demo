import { useEffect, useState } from "react";
import { ArrowRight, CheckCircle2, RefreshCw, XCircle } from "lucide-react";
import type { BoundaryCaseResult, LoopLogEntry } from "../types";

interface BoundaryLabViewProps {
  loopLogs: LoopLogEntry[];
}

export function BoundaryLabView({ loopLogs }: BoundaryLabViewProps) {
  const validatorAttempts = loopLogs.filter((l) => l.phase === "validator");
  const [selectedIter, setSelectedIter] = useState<number>(1);

  useEffect(() => {
    if (validatorAttempts.length > 0) {
      setSelectedIter(validatorAttempts[0].iteration);
    }
  }, [validatorAttempts.length]);

  if (validatorAttempts.length === 0) {
    return (
      <div className="card">
        <div className="card-title">5. Boundary Test Lab</div>
        <p className="muted">Deterministic boundary matrix results will appear after validation runs.</p>
      </div>
    );
  }

  const activeAttempt =
    validatorAttempts.find((a) => a.iteration === selectedIter) || validatorAttempts[0];
  const cases: BoundaryCaseResult[] = activeAttempt.test_cases || [];
  const categories = Array.from(new Set(cases.map((c) => c.inputs.category)));
  const amounts = Array.from(new Set(cases.map((c) => c.inputs.amount))).sort((a, b) => a - b);

  const cellMap = new Map<string, BoundaryCaseResult>();
  for (const c of cases) {
    cellMap.set(`${c.inputs.amount}::${c.inputs.category}`, c);
  }

  const hasRecoveredNextAttempt =
    !activeAttempt.passed && validatorAttempts.some((a) => a.iteration > activeAttempt.iteration && a.passed);

  return (
    <div className="card">
      <div className="card-title">
        <span>Deterministic Boundary Test Lab (No LLM)</span>
        <div className="tab-group" role="tablist" aria-label="Validation attempts">
          {validatorAttempts.map((attempt) => (
            <button
              key={attempt.iteration}
              type="button"
              role="tab"
              aria-selected={attempt.iteration === activeAttempt.iteration}
              className={`tab-btn ${attempt.iteration === activeAttempt.iteration ? "active" : ""}`}
              onClick={() => setSelectedIter(attempt.iteration)}
            >
              {attempt.passed ? (
                <CheckCircle2 size={15} color="#0F6246" />
              ) : (
                <XCircle size={15} color="#991B1B" />
              )}
              Attempt {attempt.iteration}
            </button>
          ))}
        </div>
      </div>

      {!activeAttempt.passed && (
        <div className="retry-flow-banner">
          <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
            <span className="retry-node" style={{ borderColor: "#FCA5A5", color: "#991B1B" }}>
              <XCircle size={16} /> Validator Failed (Attempt {activeAttempt.iteration})
            </span>
            <span className="retry-arrow">
              <RefreshCw size={16} /> Looping failures back to Author <ArrowRight size={16} />
            </span>
            <span className="retry-node" style={{ borderColor: "#6EE7B7", color: "#0F6246" }}>
              <CheckCircle2 size={16} /> Re-authored Draft
            </span>
          </div>
          {hasRecoveredNextAttempt && (
            <button
              type="button"
              className="btn btn-ai"
              onClick={() => setSelectedIter(activeAttempt.iteration + 1)}
            >
              Inspect Corrected Attempt {activeAttempt.iteration + 1}
            </button>
          )}
        </div>
      )}

      {activeAttempt.passed && validatorAttempts.length > 1 && (
        <div className="info-banner" style={{ background: "#E6F4EF", color: "#0F6246", borderColor: "#86EFAC" }}>
          <strong>Corrected Draft Validated:</strong> All {cases.length} boundary test cases passed on Attempt{" "}
          {activeAttempt.iteration} after feeding Attempt 1 failures back to the Rule Author.
        </div>
      )}

      <div style={{ overflowX: "auto" }}>
        <table className="data-table">
          <thead>
            <tr>
              <th>Amount (INR) \ Category</th>
              {categories.map((cat) => (
                <th key={cat}>{cat}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {amounts.map((amt) => (
              <tr key={amt}>
                <td>
                  <strong>₹{amt.toLocaleString()}</strong>
                </td>
                {categories.map((cat) => {
                  const cell = cellMap.get(`${amt}::${cat}`);
                  if (!cell) {
                    return <td key={cat}>-</td>;
                  }
                  return (
                    <td key={cat}>
                      <div className={`matrix-cell ${cell.passed ? "pass" : "fail"}`}>
                        <div>Exp: {cell.expected}</div>
                        <div>Got: {cell.got}</div>
                      </div>
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {!activeAttempt.passed && (activeAttempt.failing_cases?.length || activeAttempt.errors?.length) && (
        <div className="card" style={{ marginTop: 16, background: "#FEF2F2", borderColor: "#FCA5A5" }}>
          <div style={{ fontWeight: 700, color: "#991B1B", marginBottom: 8 }}>
            Exact Failing Boundary Cases Returned to Rule Author ({activeAttempt.failing_cases?.length ?? 0}):
          </div>
          <ul style={{ margin: 0, paddingLeft: 20 }}>
            {(activeAttempt.failing_cases || []).slice(0, 8).map((fc, idx) => (
              <li key={idx} style={{ marginBottom: 4 }}>
                <code>{fc.label}</code> — inputs <code>{JSON.stringify(fc.inputs)}</code>: expected{" "}
                <strong>{fc.expected}</strong>, got <strong>{fc.got}</strong>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
