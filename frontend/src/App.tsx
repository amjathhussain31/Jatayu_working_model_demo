import { useEffect, useRef, useState } from "react";
import { BarChart3, RotateCcw, ShieldAlert, Workflow } from "lucide-react";
import {
  approveRun,
  editRunRule,
  getRun,
  rejectRun,
  resetDemo,
  startInjectionTestRun,
  startPdfRun,
  startSampleRun,
  subscribeRunEvents,
} from "./api";
import { ApprovalView } from "./components/ApprovalView";
import { AuditView } from "./components/AuditView";
import { BacktestView } from "./components/BacktestView";
import { BoundaryLabView } from "./components/BoundaryLabView";
import { ClauseSplitModal } from "./components/ClauseSplitModal";
import { MappingView } from "./components/MappingView";
import { ObligationsView } from "./components/ObligationsView";
import { PipelineTracker, type PanelId } from "./components/PipelineTracker";
import { RuleDiffView } from "./components/RuleDiffView";
import { ScorecardView } from "./components/ScorecardView";
import { UploadView } from "./components/UploadView";
import type { Rule, RunRecord, SSEEventPayload } from "./types";

function stepToPanel(step?: string, status?: string): PanelId {
  if (status === "AWAITING_APPROVAL" || step === "human_approval") return "approval";
  if (status === "APPROVED" || step === "record_approval") return "audit";
  switch (step) {
    case "intake":
      return "upload";
    case "extract":
      return "obligations";
    case "map":
      return "mapping";
    case "author":
      return "rule_diff";
    case "validator":
    case "author_validate":
      return "boundary_lab";
    case "backtest":
    case "impact":
      return "backtest";
    default:
      return "upload";
  }
}

export function App() {
  const [activeTab, setActiveTab] = useState<"workflow" | "scorecard">("workflow");
  const [selectedPanel, setSelectedPanel] = useState<PanelId>("upload");
  const [injectFault, setInjectFault] = useState<boolean>(true);
  const [run, setRun] = useState<RunRecord | null>(null);
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [liveEvents, setLiveEvents] = useState<SSEEventPayload[]>([]);
  const [modalClause, setModalClause] = useState<{
    clauseId: string;
    conditionText?: string | null;
  } | null>(null);

  const sseCleanupRef = useRef<(() => void) | null>(null);

  useEffect(() => {
    return () => {
      sseCleanupRef.current?.();
    };
  }, []);

  const refreshRun = async (runId: string) => {
    const latest = await getRun(runId);
    setRun(latest);
    return latest;
  };

  const attachSSE = (runId: string) => {
    sseCleanupRef.current?.();
    setLiveEvents([]);
    sseCleanupRef.current = subscribeRunEvents(runId, {
      onStep: (ev) => {
        setLiveEvents((prev) => [...prev, ev]);
        void refreshRun(runId).then((latest) => {
          setSelectedPanel(stepToPanel(ev.step || latest.current_step, latest.status));
        });
      },
      onStatus: (ev) => {
        void refreshRun(runId)
          .then((latest) => {
            setSelectedPanel(stepToPanel(ev.current_step || latest.current_step, latest.status));
          })
          .finally(() => setLoading(false));
      },
      onError: () => {
        void refreshRun(runId)
          .catch(() => {})
          .finally(() => setLoading(false));
      },
    });
  };

  const handleUploadFile = async (file: File) => {
    setLoading(true);
    setError(null);
    try {
      const started = await startPdfRun(file, injectFault, true);
      await refreshRun(started.run_id);
      attachSSE(started.run_id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to start PDF run");
      setLoading(false);
    }
  };

  const handleUseSample = async () => {
    setLoading(true);
    setError(null);
    try {
      const started = await startSampleRun(injectFault, true);
      await refreshRun(started.run_id);
      attachSSE(started.run_id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to start sample circular run");
      setLoading(false);
    }
  };

  const handleRunInjectionScenario = async () => {
    setLoading(true);
    setError(null);
    try {
      const started = await startInjectionTestRun(injectFault, true);
      await refreshRun(started.run_id);
      attachSSE(started.run_id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to start prompt-injection scenario");
      setLoading(false);
    }
  };

  const handleApprove = async (reviewerId: string, comment: string) => {
    if (!run) return;
    setLoading(true);
    setError(null);
    try {
      const updated = await approveRun(run.run_id, reviewerId, comment);
      setRun(updated);
      setSelectedPanel("audit");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Approval failed");
    } finally {
      setLoading(false);
    }
  };

  const handleReject = async (reviewerId: string, comment: string) => {
    if (!run) return;
    setLoading(true);
    setError(null);
    try {
      const updated = await rejectRun(run.run_id, reviewerId, comment);
      setRun(updated);
      setSelectedPanel("approval");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Rejection failed");
    } finally {
      setLoading(false);
    }
  };

  const handleEditRule = async (reviewerId: string, editedRule: Rule, comment: string) => {
    if (!run) return;
    setLoading(true);
    setError(null);
    try {
      const updated = await editRunRule(run.run_id, reviewerId, editedRule, comment);
      setRun(updated);
    } finally {
      setLoading(false);
    }
  };

  const handleResetDemo = async () => {
    sseCleanupRef.current?.();
    setLoading(true);
    setError(null);
    try {
      await resetDemo();
      setRun(null);
      setLiveEvents([]);
      setSelectedPanel("upload");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to reset demo");
    } finally {
      setLoading(false);
    }
  };

  const state = run?.state;

  return (
    <div className="app-shell">
      <header className="top-bar">
        <div className="brand-group">
          <div>
            <h1 className="brand-title">Circular to Live Rule</h1>
            <div className="brand-subtitle">AI drafts · Code validates · A human decides</div>
          </div>
          <span className="synthetic-badge">
            <ShieldAlert size={15} /> SYNTHETIC DATA
          </span>
        </div>

        <div className="top-actions">
          <div className="tab-group" role="tablist" aria-label="Workspace views">
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "workflow"}
              className={`tab-btn ${activeTab === "workflow" ? "active" : ""}`}
              onClick={() => setActiveTab("workflow")}
            >
              <Workflow size={16} /> Pipeline
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "scorecard"}
              className={`tab-btn ${activeTab === "scorecard" ? "active" : ""}`}
              onClick={() => setActiveTab("scorecard")}
            >
              <BarChart3 size={16} /> Scorecard
            </button>
          </div>

          <button type="button" className="btn btn-secondary" disabled={loading} onClick={handleResetDemo}>
            <RotateCcw size={16} /> Reset Demo
          </button>
        </div>
      </header>

      {activeTab === "workflow" && (
        <PipelineTracker
          hasRun={Boolean(run)}
          runStatus={run?.status}
          currentStep={run?.current_step}
          auditLog={run?.audit_log || []}
          selectedPanel={selectedPanel}
          onSelectPanel={setSelectedPanel}
        />
      )}

      <main className="main-content">
        {error && (
          <div className="error-banner" role="alert">
            <span>{error}</span>
            <button type="button" className="btn btn-secondary" onClick={() => setError(null)}>
              Dismiss
            </button>
          </div>
        )}

        {activeTab === "scorecard" ? (
          <ScorecardView />
        ) : (
          <>
            {run && liveEvents.length > 0 && run.status === "RUNNING" && (
              <div className="info-banner">
                <strong>Live SSE Progress:</strong>{" "}
                {liveEvents[liveEvents.length - 1]?.summary || "Executing workflow..."}
              </div>
            )}

            {state?.injection_warnings && state.injection_warnings.length > 0 && (
              <div className="error-banner" role="status" style={{ flexWrap: "wrap" }}>
                <div>
                  <strong style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                    <ShieldAlert size={17} /> Suspicious instruction in document - treated as data
                  </strong>
                  <div style={{ marginTop: 4 }}>
                    {state.injection_warnings.map((w) => (
                      <div key={w.clause_id}>
                        Para {w.para} (<code>{w.clause_id}</code>): matched{" "}
                        <code>{w.matched_snippets.join(", ")}</code> — workflow still requires deterministic
                        validation and explicit HUMAN approval.{" "}
                        <button
                          type="button"
                          className="btn btn-secondary"
                          style={{ padding: "2px 8px", marginLeft: 6 }}
                          onClick={() => setModalClause({ clauseId: w.clause_id })}
                        >
                          Inspect Clause
                        </button>
                      </div>
                    ))}
                  </div>
                </div>
              </div>
            )}

            {selectedPanel === "upload" && (
              <UploadView
                loading={loading}
                injectFault={injectFault}
                onToggleInjectFault={setInjectFault}
                onUploadFile={(file) => void handleUploadFile(file)}
                onUseSampleCircular={() => void handleUseSample()}
                onRunInjectionScenario={() => void handleRunInjectionScenario()}
                circularId={run?.circular_id}
                clauseCount={state?.clauses.length}
              />
            )}

            {selectedPanel === "obligations" && (
              <ObligationsView
                obligations={state?.obligations || []}
                onInspectClause={(clauseId) => setModalClause({ clauseId })}
              />
            )}

            {selectedPanel === "mapping" && (
              <MappingView obligations={state?.obligations || []} mappings={state?.mappings || []} />
            )}

            {selectedPanel === "rule_diff" && (
              <RuleDiffView
                oldRule={state?.existing_rule}
                newRule={state?.draft_rule}
                onInspectCondition={(clauseId, conditionText) =>
                  setModalClause({ clauseId, conditionText })
                }
              />
            )}

            {selectedPanel === "boundary_lab" && (
              <BoundaryLabView loopLogs={state?.loop_logs || []} />
            )}

            {selectedPanel === "backtest" && (
              <BacktestView report={state?.backtest_report} impact={state?.impact_summary} />
            )}

            {selectedPanel === "approval" && (
              <ApprovalView
                runStatus={run?.status || ""}
                targetObligation={state?.target_obligation}
                oldRule={state?.existing_rule}
                draftRule={state?.draft_rule}
                backtestReport={state?.backtest_report}
                impactSummary={state?.impact_summary}
                loading={loading}
                onInspectClause={(clauseId) => setModalClause({ clauseId })}
                onApprove={(id, c) => void handleApprove(id, c)}
                onReject={(id, c) => void handleReject(id, c)}
                onEditRule={handleEditRule}
              />
            )}

            {selectedPanel === "audit" && (
              <AuditView
                auditLog={run?.audit_log || []}
                registry={run?.obligation_registry || []}
                onInspectClause={(clauseId) => setModalClause({ clauseId })}
              />
            )}
          </>
        )}
      </main>

      {modalClause && run && (
        <ClauseSplitModal
          clauseId={modalClause.clauseId}
          runId={run.run_id}
          draftRule={state?.draft_rule}
          selectedConditionText={modalClause.conditionText}
          onClose={() => setModalClause(null)}
        />
      )}
    </div>
  );
}

export default App;
