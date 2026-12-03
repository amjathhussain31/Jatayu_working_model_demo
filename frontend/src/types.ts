export type ActorKind = "AI" | "CODE" | "HUMAN";

export interface Clause {
  clause_id: string;
  circular_id: string;
  page: number;
  para: string;
  text: string;
  bbox?: number[] | null;
}

export interface Obligation {
  obligation_id: string;
  source: {
    circular_id: string;
    para: string;
    clause_id: string;
  };
  quote?: string | null;
  applies_to_bank: boolean;
  applicability_reason: string;
  trigger?: string | null;
  threshold?: {
    field: string;
    value: number;
    inclusive: boolean;
  } | null;
  categories: string[];
  effect: string;
  effective_date?: string | null;
  confidence: number;
  supported: boolean;
  unsupported_reason?: string | null;
}

export interface MappingResult {
  obligation_id: string;
  status: "NEW" | "CHANGE" | "COVERED";
  affects_rule?: string | null;
}

export interface LeafCondition {
  field: "txn_type" | "amount" | "category" | "channel";
  op: "==" | "!=" | ">" | ">=" | "<" | "<=" | "in" | "not_in";
  value: string | number | boolean | Array<string | number | boolean>;
}

export type ConditionNode =
  | LeafCondition
  | { all: ConditionNode[] }
  | { any: ConditionNode[] }
  | { not: ConditionNode };

export interface Rule {
  rule_id: string;
  version: number;
  source: {
    circular_id: string;
    para: string;
    clause_id?: string | null;
  };
  status: "DRAFT" | "VALIDATED" | "APPROVED";
  when: ConditionNode;
  then: {
    action: "REQUIRE_AFA" | "NO_AFA";
  };
  description?: string | null;
}

export interface BoundaryCaseResult {
  label: string;
  inputs: {
    txn_type: string;
    amount: number;
    category: string;
    channel: string;
  };
  expected: string;
  got: string;
  passed: boolean;
}

export interface LoopLogEntry {
  timestamp: string;
  iteration: number;
  phase: "author" | "validator";
  rule_id: string;
  rule_version: number;
  rule_status?: string;
  fault_injected?: boolean;
  draft_rule?: Rule;
  passed?: boolean;
  loop_status?: string;
  errors?: string[];
  failing_cases?: Array<{
    label: string;
    inputs: Record<string, unknown>;
    expected: string;
    got: string;
  }>;
  test_cases?: BoundaryCaseResult[];
}

export interface ChangedTransactionSample {
  txn_id: string;
  timestamp: string;
  txn_type: string;
  amount: number;
  category: string;
  channel: string;
  old_action: string;
  new_action: string;
  is_boundary: boolean;
}

export interface BacktestReport {
  rule_id: string;
  rule_version: number;
  baseline_rule_id?: string | null;
  baseline_rule_version?: number | null;
  dataset_name: string;
  data_label: "SYNTHETIC";
  is_synthetic: boolean;
  total_transactions: number;
  matched_count: number;
  afa_required_before: number;
  afa_required_after: number;
  prompts_removed: number;
  require_afa_count: number;
  no_afa_count: number;
  impacted_count: number;
  impacted_pct: number;
  breakdown_by_category: Record<string, number>;
  breakdown_by_channel: Record<string, number>;
  sample_impacted_txn_ids: string[];
  sample_changed_transactions: ChangedTransactionSample[];
}

export interface ImpactSummary {
  summary: string;
  data_label: "SYNTHETIC";
  used_fallback: boolean;
  verified_numbers: boolean;
  unverified_numbers: string[];
  sentence_count: number;
}

export interface AuditEntry {
  audit_id: string;
  run_id: string;
  step: string;
  actor: ActorKind;
  actor_id: string;
  timestamp: string;
  summary: string;
  details: Record<string, unknown>;
}

export interface RegistryRow {
  run_id: string;
  obligation_id: string;
  circular_id: string;
  clause_id: string;
  para: string;
  page: number | null;
  rule_id: string | null;
  rule_version: number | null;
  rule_status: string | null;
  approved_by: string | null;
  supported: boolean;
  unsupported_reason: string | null;
  mapping_status: string | null;
}

export interface InjectionWarning {
  clause_id: string;
  page: number;
  para: string;
  text: string;
  matched_patterns: string[];
  matched_snippets: string[];
  flag: string;
}

export interface RunState {
  run_id: string;
  pdf_path: string;
  circular_id?: string | null;
  clauses: Clause[];
  injection_warnings?: InjectionWarning[];
  obligations: Obligation[];
  supported_obligations: Obligation[];
  unsupported_obligations: Obligation[];
  mappings: MappingResult[];
  target_obligation?: Obligation | null;
  existing_rule?: Rule | null;
  draft_rule?: Rule | null;
  validation_result?: {
    passed: boolean;
    errors: string[];
    warnings: string[];
    checks: Array<{
      name: string;
      passed: boolean;
      message: string;
      details: Record<string, unknown>;
    }>;
  } | null;
  loop_logs: LoopLogEntry[];
  rejection_history: Array<{ reviewer_id: string; comment: string; rejected_at: string }>;
  backtest_report?: BacktestReport | null;
  impact_summary?: ImpactSummary | null;
  approval?: {
    approved: boolean;
    reviewer_id: string;
    comment: string;
    approved_at: string;
  } | null;
  status: "RUNNING" | "AWAITING_APPROVAL" | "APPROVED" | "FAILED";
  current_step: string;
  error?: string | null;
}

export interface RunRecord {
  run_id: string;
  circular_id?: string | null;
  pdf_path: string;
  status: "RUNNING" | "AWAITING_APPROVAL" | "APPROVED" | "FAILED";
  current_step: string;
  state: RunState;
  created_at: string;
  updated_at: string;
  audit_log: AuditEntry[];
  obligation_registry?: RegistryRow[];
}

export interface ClauseHighlight {
  clause_id: string;
  run_id: string;
  circular_id: string;
  page: number;
  page_width: number;
  page_height: number;
  para: string;
  text: string;
  bbox: number[] | null;
  linked_obligations: Array<{
    obligation_id: string;
    rule_id: string | null;
    rule_version: number | null;
    supported: boolean;
    mapping_status: string | null;
  }>;
}

export interface ScorecardData {
  latest_run_id: string | null;
  latest_run_status: string | null;
  elapsed_seconds: number | null;
  manual_baseline_minutes: number;
  traceability_pct: number;
  extraction_precision_pct: number | null;
  extraction_recall_pct: number | null;
  ground_truth_count: number;
  extracted_count: number;
  matched_ground_truth: number;
  unsafe_deployments: number;
  data_label: "SYNTHETIC";
  measurement_note: string;
}

export interface SSEEventPayload {
  event: string;
  step?: string;
  actor?: ActorKind;
  actor_id?: string;
  summary?: string;
  timestamp?: string;
  status?: string;
  current_step?: string;
  details?: Record<string, unknown>;
}
