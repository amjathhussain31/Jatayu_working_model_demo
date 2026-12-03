import { Bot, Code2, UserCheck } from "lucide-react";
import type { AuditEntry, RegistryRow } from "../types";

interface AuditViewProps {
  auditLog: AuditEntry[];
  registry: RegistryRow[];
  onInspectClause: (clauseId: string) => void;
}

export function AuditView({ auditLog, registry, onInspectClause }: AuditViewProps) {
  const actorIcon = (actor: string) => {
    if (actor === "AI") return <Bot size={18} />;
    if (actor === "HUMAN") return <UserCheck size={18} />;
    return <Code2 size={18} />;
  };

  return (
    <div>
      <div className="card">
        <div className="card-title">
          <span>Append-Only Audit Timeline ({auditLog.length} events)</span>
          <span className="chip chip-code">SQLite Immutable Log</span>
        </div>

        {auditLog.length === 0 ? (
          <p className="muted">No audit events recorded yet.</p>
        ) : (
          <div className="timeline">
            {auditLog.map((entry) => (
              <div key={entry.audit_id} className="timeline-item">
                <div className={`timeline-icon ${entry.actor}`}>{actorIcon(entry.actor)}</div>
                <div className="code-panel" style={{ padding: "10px 14px" }}>
                  <div style={{ display: "flex", justifyContent: "space-between", gap: 10, flexWrap: "wrap" }}>
                    <span>
                      <strong>{entry.step}</strong> ·{" "}
                      <span className={`chip chip-${entry.actor.toLowerCase()}`}>
                        {entry.actor_id && entry.actor_id !== entry.actor
                          ? `${entry.actor} (${entry.actor_id})`
                          : entry.actor}
                      </span>
                    </span>
                    <span className="muted">{new Date(entry.timestamp).toLocaleString()}</span>
                  </div>
                  <div style={{ marginTop: 6 }}>{entry.summary}</div>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      <div className="card">
        <div className="card-title">
          <span>Obligation Registry (Obligation → Clause → Rule → Approver)</span>
        </div>
        {registry.length === 0 ? (
          <p className="muted">No obligations registered yet.</p>
        ) : (
          <table className="data-table">
            <thead>
              <tr>
                <th>Obligation</th>
                <th>Circular &amp; Clause</th>
                <th>Support / Mapping</th>
                <th>Linked Rule</th>
                <th>Rule Status</th>
                <th>Approver</th>
              </tr>
            </thead>
            <tbody>
              {registry.map((row) => (
                <tr key={`${row.run_id}-${row.obligation_id}`}>
                  <td>
                    <strong>{row.obligation_id}</strong>
                  </td>
                  <td>
                    <div>{row.circular_id}</div>
                    <button
                      type="button"
                      className="btn btn-secondary"
                      style={{ padding: "3px 8px", marginTop: 4 }}
                      onClick={() => onInspectClause(row.clause_id)}
                    >
                      Para {row.para} ({row.clause_id})
                    </button>
                  </td>
                  <td>
                    {row.supported ? (
                      <span className="chip chip-pass">{row.mapping_status || "SUPPORTED"}</span>
                    ) : (
                      <span className="chip chip-unsupported">Unsupported</span>
                    )}
                  </td>
                  <td>
                    {row.rule_id ? (
                      <code>
                        {row.rule_id} {row.rule_version ? `v${row.rule_version}` : ""}
                      </code>
                    ) : (
                      "-"
                    )}
                  </td>
                  <td>{row.rule_status || "-"}</td>
                  <td>{row.approved_by || "-"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}
