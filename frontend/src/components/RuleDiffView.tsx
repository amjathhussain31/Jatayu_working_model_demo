import { FileSearch } from "lucide-react";
import type { Rule } from "../types";
import {
  computeSideBySideDiff,
  extractLeafConditions,
  ruleToPlainEnglish,
} from "../utils/ruleHelpers";

interface RuleDiffViewProps {
  oldRule?: Rule | null;
  newRule?: Rule | null;
  onInspectCondition: (clauseId: string, conditionText: string) => void;
}

export function RuleDiffView({ oldRule, newRule, onInspectCondition }: RuleDiffViewProps) {
  if (!newRule) {
    return (
      <div className="card">
        <div className="card-title">4. Rule Diff &amp; Provenance</div>
        <p className="muted">Draft rule will appear once the Author step completes.</p>
      </div>
    );
  }

  const oldJson = oldRule ? JSON.stringify(oldRule, null, 2) : "// No baseline rule";
  const newJson = JSON.stringify(newRule, null, 2);
  const { left, right } = computeSideBySideDiff(oldJson, newJson);
  const leaves = extractLeafConditions(newRule.when);
  const clauseId = newRule.source.clause_id || "";

  return (
    <div className="card">
      <div className="card-title">
        <span>Rule Diff: Baseline vs Drafted Rule</span>
        <span className="chip chip-ai">
          {newRule.rule_id} v{newRule.version} ({newRule.status})
        </span>
      </div>

      <div className="info-banner">
        <strong>Plain-English Rule Summary:</strong> {ruleToPlainEnglish(newRule)}
      </div>

      <div style={{ marginBottom: 16 }}>
        <div style={{ fontWeight: 700, marginBottom: 8 }}>
          Clickable Rule Conditions (click any condition to open split PDF clause highlight view):
        </div>
        {leaves.map((item) => (
          <button
            key={item.path}
            type="button"
            className="condition-btn"
            disabled={!clauseId}
            onClick={() => clauseId && onInspectCondition(clauseId, item.text)}
            style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12 }}
          >
            <span>
              <strong>{item.path}:</strong> {item.text}
            </span>
            <span style={{ display: "inline-flex", alignItems: "center", gap: 6, color: "#0F4C5C" }}>
              <FileSearch size={16} /> View Clause {newRule.source.para}
            </span>
          </button>
        ))}
      </div>

      <div className="diff-grid">
        <div className="code-panel">
          <div className="code-panel-header">
            <span>Old Rule: {oldRule ? `${oldRule.rule_id} v${oldRule.version}` : "None"}</span>
            <span>{oldRule?.source.circular_id}</span>
          </div>
          <div className="diff-lines">
            {left.map((line, i) => (
              <div key={i} className={`diff-line ${line.kind}`}>
                {line.kind === "removed" ? "- " : "  "}
                {line.text}
              </div>
            ))}
          </div>
        </div>

        <div className="code-panel">
          <div className="code-panel-header">
            <span>New Rule: {newRule.rule_id} v{newRule.version}</span>
            <span>{newRule.source.circular_id} (Para {newRule.source.para})</span>
          </div>
          <div className="diff-lines">
            {right.map((line, i) => (
              <div key={i} className={`diff-line ${line.kind}`}>
                {line.kind === "added" ? "+ " : "  "}
                {line.text}
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}
