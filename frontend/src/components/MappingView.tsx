import type { MappingResult, Obligation } from "../types";

interface MappingViewProps {
  obligations: Obligation[];
  mappings: MappingResult[];
}

export function MappingView({ obligations, mappings }: MappingViewProps) {
  const mappingById = new Map(mappings.map((m) => [m.obligation_id, m]));

  if (obligations.length === 0) {
    return (
      <div className="card">
        <div className="card-title">3. Policy &amp; Rule Mapping</div>
        <p className="muted">No obligations mapped yet.</p>
      </div>
    );
  }

  return (
    <div className="card">
      <div className="card-title">
        <span>Policy RAG &amp; Existing Rule Mapping</span>
        <span className="chip chip-ai">Local Policy Index + existing_rules.json</span>
      </div>

      <table className="data-table">
        <thead>
          <tr>
            <th>Obligation</th>
            <th>Mapping Status</th>
            <th>Affected Rule</th>
            <th>Applicability &amp; Policy Rationale</th>
          </tr>
        </thead>
        <tbody>
          {obligations.map((ob) => {
            const mapping = mappingById.get(ob.obligation_id);
            const chipClass = !ob.supported
              ? "chip-unsupported"
              : mapping?.status === "CHANGE"
              ? "chip-change"
              : mapping?.status === "NEW"
              ? "chip-new"
              : "chip-covered";
            const label = !ob.supported ? "UNSUPPORTED (SKIPPED)" : mapping?.status ?? "PENDING";
            return (
              <tr key={ob.obligation_id}>
                <td>
                  <strong>{ob.obligation_id}</strong> (Para {ob.source.para})
                </td>
                <td>
                  <span className={`chip ${chipClass}`}>{label}</span>
                </td>
                <td style={{ whiteSpace: "nowrap" }}>
                  <code>{mapping?.affects_rule || "-"}</code>
                </td>
                <td>{ob.supported ? ob.applicability_reason : ob.unsupported_reason}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
