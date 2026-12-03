import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { ShieldAlert } from "lucide-react";
import type { BacktestReport, ImpactSummary } from "../types";

interface BacktestViewProps {
  report?: BacktestReport | null;
  impact?: ImpactSummary | null;
}

export function BacktestView({ report, impact }: BacktestViewProps) {
  if (!report) {
    return (
      <div className="card">
        <div className="card-title">Synthetic Transaction Backtest &amp; Impact</div>
        <p className="muted">Backtest metrics will appear after deterministic validation passes.</p>
      </div>
    );
  }

  const allCategories = Array.from(
    new Set([
      ...Object.keys(report.breakdown_by_category),
      ...report.sample_changed_transactions.map((t) => t.category),
    ])
  );
  const categoryChartData = allCategories.map((cat) => {
    const removed = report.breakdown_by_category[cat] || 0;
    return {
      category: cat,
      afa_before_impacted: removed,
      afa_after_impacted: 0,
      prompts_removed: removed,
    };
  });

  const beforeAfterChartData = [
    {
      stage: "Before (Old Rule)",
      require_afa: report.afa_required_before,
      no_afa: report.total_transactions - report.afa_required_before,
    },
    {
      stage: "After (New Rule)",
      require_afa: report.afa_required_after,
      no_afa: report.no_afa_count,
    },
  ];

  return (
    <div>
      <div className="info-banner" style={{ background: "#FEF3C7", borderColor: "#F59E0B", color: "#92400E" }}>
        <strong style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
          <ShieldAlert size={16} /> SYNTHETIC DATA NOTICE:
        </strong>{" "}
        All {report.total_transactions.toLocaleString()} replayed transactions are 100% synthetic (
        <code>{report.data_label}</code>).
      </div>

      <div className="kpi-grid">
        <div className="kpi-card">
          <div className="kpi-label">Transactions Replayed</div>
          <div className="kpi-value">{report.total_transactions.toLocaleString()}</div>
          <div className="kpi-note">{report.data_label} dataset</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">AFA Required Before</div>
          <div className="kpi-value">{report.afa_required_before.toLocaleString()}</div>
          <div className="kpi-note">
            Baseline {report.baseline_rule_id} v{report.baseline_rule_version ?? "-"}
          </div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">AFA Required After</div>
          <div className="kpi-value">{report.afa_required_after.toLocaleString()}</div>
          <div className="kpi-note">
            Candidate {report.rule_id} v{report.rule_version}
          </div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">AFA Prompts Removed</div>
          <div className="kpi-value" style={{ color: "#1E8A7D" }}>
            {report.prompts_removed.toLocaleString()}
          </div>
          <div className="kpi-note">{report.impacted_pct}% of synthetic volume</div>
        </div>
      </div>

      {impact && (
        <div className="card">
          <div className="card-title">
            <span>4-Sentence Plain-English Impact Summary</span>
            <span className="chip chip-ai">
              {impact.verified_numbers ? "Numbers Verified Against Report" : "Deterministic Template"} ·{" "}
              {impact.data_label}
            </span>
          </div>
          <p style={{ margin: 0, fontSize: 15, lineHeight: 1.65 }}>{impact.summary}</p>
        </div>
      )}

      <div className="diff-grid" style={{ marginTop: 16 }}>
        <div className="card" style={{ marginTop: 0 }}>
          <div className="card-title">Prompts Removed by Category (SYNTHETIC)</div>
          <div style={{ width: "100%", height: 280 }}>
            <ResponsiveContainer>
              <BarChart data={categoryChartData}>
                <CartesianGrid strokeDasharray="3 3" stroke="#D3E2E5" />
                <XAxis dataKey="category" tick={{ fontSize: 14, fill: "#15262C" }} />
                <YAxis tick={{ fontSize: 14, fill: "#15262C" }} />
                <Tooltip />
                <Legend />
                <Bar dataKey="afa_before_impacted" name="AFA Required Before (Impacted)" fill="#0F4C5C" />
                <Bar dataKey="afa_after_impacted" name="AFA Required After (Impacted)" fill="#C2410C" />
                <Bar dataKey="prompts_removed" name="Prompts Removed" fill="#1E8A7D" />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="card" style={{ marginTop: 0 }}>
          <div className="card-title">Overall AFA Before vs After (SYNTHETIC)</div>
          <div style={{ width: "100%", height: 280 }}>
            <ResponsiveContainer>
              <BarChart data={beforeAfterChartData}>
                <CartesianGrid strokeDasharray="3 3" stroke="#D3E2E5" />
                <XAxis dataKey="stage" tick={{ fontSize: 14, fill: "#15262C" }} />
                <YAxis tick={{ fontSize: 14, fill: "#15262C" }} />
                <Tooltip />
                <Legend />
                <Bar dataKey="require_afa" name="REQUIRE_AFA" fill="#0F4C5C" />
                <Bar dataKey="no_afa" name="NO_AFA" fill="#1E8A7D" />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>
      </div>

      <div className="card" style={{ marginTop: 16 }}>
        <div className="card-title">
          <span>Sample Changed Transactions (Including Boundary Cases)</span>
          <span className="chip chip-code">Showing {report.sample_changed_transactions.length}</span>
        </div>
        <table className="data-table">
          <thead>
            <tr>
              <th>Txn ID (SYNTHETIC)</th>
              <th>Category</th>
              <th>Channel</th>
              <th>Amount (INR)</th>
              <th>Old Action</th>
              <th>New Action</th>
              <th>Type</th>
            </tr>
          </thead>
          <tbody>
            {report.sample_changed_transactions.map((tx) => (
              <tr key={tx.txn_id}>
                <td>
                  <code>{tx.txn_id}</code>
                </td>
                <td>{tx.category}</td>
                <td>{tx.channel}</td>
                <td>
                  <strong>₹{tx.amount.toLocaleString()}</strong>
                </td>
                <td>
                  <span className="chip chip-code">{tx.old_action}</span>
                </td>
                <td>
                  <span className="chip chip-pass">{tx.new_action}</span>
                </td>
                <td>
                  {tx.is_boundary ? (
                    <span className="chip chip-change">Boundary Case</span>
                  ) : (
                    <span className="muted">Sampled</span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
