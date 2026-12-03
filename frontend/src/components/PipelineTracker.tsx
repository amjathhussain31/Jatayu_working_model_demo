import { Check, Clock } from "lucide-react";
import type { ActorKind, AuditEntry } from "../types";

export type PanelId =
  | "upload"
  | "obligations"
  | "mapping"
  | "rule_diff"
  | "boundary_lab"
  | "backtest"
  | "approval"
  | "audit";

export interface StepDefinition {
  id: string;
  label: string;
  actor: ActorKind;
  panel: PanelId;
  auditSteps: string[];
}

export const PIPELINE_STEPS: StepDefinition[] = [
  { id: "upload", label: "1. Upload", actor: "HUMAN", panel: "upload", auditSteps: ["upload"] },
  { id: "intake", label: "2. Intake", actor: "CODE", panel: "upload", auditSteps: ["intake"] },
  { id: "extract", label: "3. Extract", actor: "AI", panel: "obligations", auditSteps: ["extract"] },
  { id: "map", label: "4. Map", actor: "AI", panel: "mapping", auditSteps: ["map"] },
  { id: "author", label: "5. Author", actor: "AI", panel: "rule_diff", auditSteps: ["author"] },
  { id: "validate", label: "6. Validate", actor: "CODE", panel: "boundary_lab", auditSteps: ["validator", "author_validate"] },
  { id: "backtest", label: "7. Backtest", actor: "CODE", panel: "backtest", auditSteps: ["backtest"] },
  { id: "impact", label: "8. Impact", actor: "AI", panel: "backtest", auditSteps: ["impact"] },
  { id: "approval", label: "9. Approval", actor: "HUMAN", panel: "approval", auditSteps: ["human_approval", "human_edit", "record_approval"] },
  { id: "audit", label: "10. Audit", actor: "CODE", panel: "audit", auditSteps: ["record_approval"] },
];

interface PipelineTrackerProps {
  runStatus?: string;
  currentStep?: string;
  hasRun: boolean;
  auditLog: AuditEntry[];
  selectedPanel: PanelId;
  onSelectPanel: (panel: PanelId) => void;
}

function formatDurationMs(ms: number): string {
  if (ms < 1000) return `${Math.max(1, Math.round(ms))}ms`;
  return `${(ms / 1000).toFixed(2)}s`;
}

export function PipelineTracker({
  runStatus,
  currentStep,
  hasRun,
  auditLog,
  selectedPanel,
  onSelectPanel,
}: PipelineTrackerProps) {
  const timestamps = auditLog.map((e) => ({
    step: e.step,
    ts: Date.parse(e.timestamp),
  }));

  const getStepStatus = (idx: number, def: StepDefinition): { done: boolean; active: boolean; duration: string | null } => {
    if (!hasRun) {
      return { done: false, active: idx === 0, duration: null };
    }

    if (def.id === "upload") {
      return { done: true, active: false, duration: "0.01s" };
    }

    if (def.id === "audit") {
      const done = runStatus === "APPROVED";
      return { done, active: false, duration: done ? "0.01s" : null };
    }

    if (def.id === "approval") {
      const done = runStatus === "APPROVED";
      const active = runStatus === "AWAITING_APPROVAL" || currentStep === "human_approval";
      return { done, active, duration: done ? "Human" : active ? "Paused" : null };
    }

    const matchedIndices = timestamps
      .map((item, i) => (def.auditSteps.includes(item.step) ? i : -1))
      .filter((i) => i >= 0);

    if (matchedIndices.length > 0) {
      const lastIdx = matchedIndices[matchedIndices.length - 1];
      const endTs = timestamps[lastIdx].ts;
      const prevTs = lastIdx > 0 ? timestamps[lastIdx - 1].ts : endTs;
      const diff = Number.isFinite(endTs - prevTs) ? Math.max(0, endTs - prevTs) : 0;
      return { done: true, active: false, duration: formatDurationMs(diff) };
    }

    const isCurrent =
      runStatus === "RUNNING" &&
      (def.id === currentStep || def.auditSteps.includes(currentStep || ""));
    return { done: false, active: isCurrent, duration: null };
  };

  return (
    <div className="pipeline-bar" aria-label="10-step compliance workflow pipeline">
      <div className="stepper-track">
        {PIPELINE_STEPS.map((step, idx) => {
          const { done, active, duration } = getStepStatus(idx, step);
          const actorClass = `actor-${step.actor.toLowerCase()}`;
          const isSelected = selectedPanel === step.panel;
          return (
            <button
              key={step.id}
              type="button"
              onClick={() => onSelectPanel(step.panel)}
              className={`step-pill ${actorClass} ${active ? "active" : ""} ${isSelected ? "selected" : ""}`}
            >
              <div className="step-header">
                <span className="step-label">{step.label}</span>
                {done ? (
                  <Check size={16} color="#0F6246" strokeWidth={2.7} aria-label="Completed" />
                ) : active ? (
                  <Clock size={16} color="#C2410C" aria-label="Active" />
                ) : null}
              </div>
              <div className="step-meta">
                <span className={`actor-dot ${step.actor.toLowerCase()}`}>{step.actor}</span>
                <span>{duration ?? (active ? "Live..." : "Pending")}</span>
              </div>
            </button>
          );
        })}
      </div>
    </div>
  );
}
