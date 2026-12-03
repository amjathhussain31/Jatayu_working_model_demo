import type { ClauseHighlight, Rule, RunRecord, ScorecardData, SSEEventPayload } from "./types";

const API_BASE = (import.meta.env.VITE_API_BASE as string | undefined) || "/api";

async function parseJsonOrThrow<T>(response: Response): Promise<T> {
  if (!response.ok) {
    let message = `Request failed (${response.status})`;
    try {
      const data = (await response.json()) as { detail?: string };
      if (data.detail) {
        message = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
      }
    } catch {
      const text = await response.text();
      if (text) message = text;
    }
    throw new Error(message);
  }
  return (await response.json()) as T;
}

export async function startPdfRun(
  file: File,
  injectFault: boolean,
  background = true
): Promise<{ run_id: string; status: string; current_step: string }> {
  const form = new FormData();
  form.append("file", file);
  const query = new URLSearchParams({
    inject_fault: String(injectFault),
    background: String(background),
  });
  const res = await fetch(`${API_BASE}/runs?${query.toString()}`, {
    method: "POST",
    body: form,
  });
  return parseJsonOrThrow(res);
}

export async function startSampleRun(
  injectFault: boolean,
  background = true
): Promise<{ run_id: string; status: string; current_step: string }> {
  const query = new URLSearchParams({
    inject_fault: String(injectFault),
    background: String(background),
  });
  const res = await fetch(`${API_BASE}/runs/sample?${query.toString()}`, {
    method: "POST",
  });
  return parseJsonOrThrow(res);
}

export async function startInjectionTestRun(
  injectFault: boolean,
  background = true
): Promise<{ run_id: string; status: string; current_step: string }> {
  const query = new URLSearchParams({
    inject_fault: String(injectFault),
    background: String(background),
  });
  const res = await fetch(`${API_BASE}/runs/injection-test?${query.toString()}`, {
    method: "POST",
  });
  return parseJsonOrThrow(res);
}

export async function getRun(runId: string): Promise<RunRecord> {
  const res = await fetch(`${API_BASE}/runs/${encodeURIComponent(runId)}`);
  return parseJsonOrThrow(res);
}

export function subscribeRunEvents(
  runId: string,
  handlers: {
    onStep: (payload: SSEEventPayload) => void;
    onStatus: (payload: SSEEventPayload) => void;
    onError: (err: string) => void;
  }
): () => void {
  const source = new EventSource(`${API_BASE}/runs/${encodeURIComponent(runId)}/events`);
  source.addEventListener("step", (ev) => {
    try {
      handlers.onStep(JSON.parse((ev as MessageEvent).data) as SSEEventPayload);
    } catch {
      // ignore malformed frame
    }
  });
  source.addEventListener("status", (ev) => {
    try {
      handlers.onStatus(JSON.parse((ev as MessageEvent).data) as SSEEventPayload);
    } finally {
      source.close();
    }
  });
  source.onerror = () => {
    if (source.readyState === EventSource.CLOSED) {
      return;
    }
    handlers.onError("SSE stream disconnected; refreshing run state.");
    source.close();
  };
  return () => source.close();
}

export async function approveRun(
  runId: string,
  reviewerId: string,
  comment: string
): Promise<RunRecord> {
  const res = await fetch(`${API_BASE}/runs/${encodeURIComponent(runId)}/approve`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ reviewer_id: reviewerId, comment }),
  });
  return parseJsonOrThrow(res);
}

export async function rejectRun(
  runId: string,
  reviewerId: string,
  comment: string
): Promise<RunRecord> {
  const res = await fetch(`${API_BASE}/runs/${encodeURIComponent(runId)}/reject`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ reviewer_id: reviewerId, comment }),
  });
  return parseJsonOrThrow(res);
}

export async function editRunRule(
  runId: string,
  reviewerId: string,
  rule: Rule,
  comment: string
): Promise<RunRecord> {
  const res = await fetch(`${API_BASE}/runs/${encodeURIComponent(runId)}/edit`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ reviewer_id: reviewerId, rule, comment }),
  });
  return parseJsonOrThrow(res);
}

export async function resetDemo(): Promise<{ status: string; baseline_rules_loaded: number }> {
  const res = await fetch(`${API_BASE}/reset`, { method: "POST" });
  return parseJsonOrThrow(res);
}

export async function getClauseHighlight(clauseId: string): Promise<ClauseHighlight> {
  const res = await fetch(`${API_BASE}/clause-highlights/${encodeURIComponent(clauseId)}`);
  return parseJsonOrThrow(res);
}

export function getPdfPageImageUrl(runId: string, pageNum: number): string {
  return `${API_BASE}/runs/${encodeURIComponent(runId)}/pages/${pageNum}`;
}

export async function getScorecard(): Promise<ScorecardData> {
  const res = await fetch(`${API_BASE}/scorecard`);
  return parseJsonOrThrow(res);
}

export async function updateScorecardConfig(manualBaselineMinutes: number): Promise<ScorecardData> {
  const res = await fetch(`${API_BASE}/scorecard/config`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ manual_baseline_minutes: manualBaselineMinutes }),
  });
  return parseJsonOrThrow(res);
}
