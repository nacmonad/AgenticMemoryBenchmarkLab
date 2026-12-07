import fs from "node:fs";
import path from "node:path";

export interface LeaderboardRow {
  benchmark: string;
  variant: string;
  condition: string;
  memsys_name: string;
  memsys_family: string;
  harness: string;
  probe_harness: string;
  model: string;
  verification_tier: string;
  comparable_to_upstream: number;
  total_trials: number;
  graded_trials: number;
  correct_trials: number;
  grader_errors: number;
  budget_exceeded_trials: number;
  waiting_trials: number;
  valid_outputs: number;
  accuracy: number | null;
  mean_diem: number | null;
  mean_tokens: number | null;
  cache_hit_ratio: number | null;
  mean_memory_bytes: number | null;
  sum_agent_diem: number | null;
  sum_memory_diem: number | null;
  sum_grader_diem: number | null;
}

export interface ParetoPoint {
  label: string;
  condition: string;
  memsys_family: string;
  benchmark: string;
  variant: string;
  harness: string;
  model: string;
  accuracy_pct: number;
  mean_diem: number;
  graded_trials: number;
  verification_tier: string;
}

export interface CategoryRow {
  benchmark: string;
  variant: string;
  condition: string;
  memsys_family: string;
  category: string;
  total: number;
  correct: number;
  wrong: number;
  unknown: number;
  invalid_output: number;
  budget_exceeded: number;
  grader_error: number;
}

export interface TrialListItem {
  trial_id: string;
  batch_id: string;
  benchmark: string;
  item_id: string;
  variant: string;
  category: string;
  condition: string;
  memsys_family: string;
  harness: string;
  probe_harness: string;
  model: string;
  status: string;
  grade_status: string | null;
  correct: number | null;
  total_inference_diem: number;
  verification_tier: string;
  leak_clean: boolean;
  chain_verified: boolean;
  forked_from_trial: string | null;
}

export interface SystemSummary {
  name: string;
  family: string;
  description: string;
  calls_model: boolean;
  attach: string[];
  harnesses: string[];
}

export interface SummaryData {
  generated_at: string;
  stats: {
    total_trials: number;
    graded_trials: number;
    memory_systems: number;
    benchmarks: string[];
    total_diem_spent: number;
    daily_pool_diem: number;
  };
  leaderboard: LeaderboardRow[];
  pareto: ParetoPoint[];
  category_breakdown: CategoryRow[];
  systems: SystemSummary[];
  trials: TrialListItem[];
}

export interface TrialSessionDetail {
  session_index: number;
  kind: string;
  harness: string;
  status: string;
  exit_code: number;
  input_snapshot_hash: string | null;
  output_snapshot_hash: string | null;
  memory_bytes: number;
  memory_files: number;
  start_ms: number;
  harness_ms: number;
  settle_ms: number;
  export_ms: number;
  stop_ms: number;
  leak_clean: number;
  gateway_session_id: string | null;
  memory_gateway_session_id: string | null;
  chain_head: string | null;
  error_detail: string | null;
  memory_export_preview: string | null;
  memory_diff: string | null;
}

export interface TrialDetail extends TrialListItem {
  memsys_name: string;
  memsys_tree_hash: string;
  comparable_to_upstream: number;
  trimmed: number;
  synthetic: number;
  sandbox_kind: string;
  sandbox_isolated: number;
  forked_from_snapshot: string | null;
  resume_from_session: number | null;
  last_completed_snapshot: string | null;
  agent_tokens: number;
  memory_tokens: number;
  grader_tokens: number;
  cached_tokens: number;
  agent_diem: number;
  memory_diem: number;
  grader_diem: number;
  max_memory_bytes: number;
  max_memory_files: number;
  grader_error: string | null;
  sessions: TrialSessionDetail[];
  grade: {
    grade_status: string | null;
    grader_error: string | null;
    correct: number | null;
    category: string | null;
    domain: string | null;
    question_id: string | null;
    question_type: string | null;
    question_text: string | null;
    eval_function: string | null;
    output_valid: number | null;
    output_status: string | null;
    memory_context_items: number | null;
    memory_context_tokens: number | null;
    context_token_counter: string | null;
    context_token_counter_note: string | null;
    spans_valid: Array<{ trajectory_id: string; start_state_index: number; end_state_index: number }>;
    spans_invalid: unknown[];
    trimmed: boolean | null;
    comparable_to_upstream: boolean | null;
    reader: {
      model: string | null;
      response_boxed: string | null;
      is_unknown: boolean | null;
      usage: { prompt_tokens?: number; completion_tokens?: number; total_tokens?: number } | null;
    };
    judge: {
      model: string | null;
      calls: Array<{ raw?: string; model?: string }>;
    } | null;
  } | null;
}

export interface TreasuryData {
  generated_at: string;
  network: string;
  contracts: {
    diem_token: string;
    vvv_token: string;
    venice_staking: string;
    vault_status: string;
  };
  daily_pool_capacity_diem: number;
  total_observed_diem_spent: number;
  total_observed_requests: number;
  allocation_buckets: Array<{ name: string; share_pct: number; purpose: string }>;
  wallet_epochs: Array<{
    wallet_id: string;
    epoch_id: string;
    spent_diem: number;
    reserved_diem: number;
    spent_usd: number;
    reserved_usd: number;
    request_count: number;
  }>;
}

function resolveDataDir(): string {
  const envDir = process.env.PUBLIC_DATA_DIR;
  if (envDir && fs.existsSync(envDir)) {
    return envDir;
  }
  return path.join(process.cwd(), "public", "data");
}

function readJson<T>(relPath: string, fallback: T): T {
  const full = path.join(resolveDataDir(), relPath);
  if (!fs.existsSync(full)) return fallback;
  try {
    return JSON.parse(fs.readFileSync(full, "utf-8")) as T;
  } catch {
    return fallback;
  }
}

export function loadSummary(): SummaryData {
  return readJson<SummaryData>("summary.json", {
    generated_at: new Date().toISOString(),
    stats: {
      total_trials: 0,
      graded_trials: 0,
      memory_systems: 4,
      benchmarks: ["lme2"],
      total_diem_spent: 0,
      daily_pool_diem: 10,
    },
    leaderboard: [],
    pareto: [],
    category_breakdown: [],
    systems: [],
    trials: [],
  });
}

export function loadTrial(trialId: string): TrialDetail | null {
  const safe = trialId.replace(/[^A-Za-z0-9._-]/g, "");
  return readJson<TrialDetail | null>(path.join("trials", `${safe}.json`), null);
}

export function loadTreasury(): TreasuryData {
  return readJson<TreasuryData>("treasury.json", {
    generated_at: new Date().toISOString(),
    network: "Base",
    contracts: {
      diem_token: "0xF4d97F2da56e8c3098f3a8D538DB630A2606a024",
      vvv_token: "0xacfE6019Ed1A7Dc6f7B508C02d1b04ec88cC21bf",
      venice_staking: "0x321b7ff75154472B18EDb199033fF4D116F340Ff",
      vault_status: "Stage 1 Active (Zero-Custody Delegated Keys) / Stage 2 Base ERC-4626 Vault Planned",
    },
    daily_pool_capacity_diem: 10,
    total_observed_diem_spent: 0,
    total_observed_requests: 0,
    allocation_buckets: [
      { name: "Standard Official Queue", share_pct: 70, purpose: "Equal-allocation ranked evaluations" },
      { name: "Validation & Drift Guards", share_pct: 15, purpose: "Random validator re-runs + drift cells" },
      { name: "Contributor & Researcher Quota", share_pct: 15, purpose: "Proportional DIEM-day research quota" },
    ],
    wallet_epochs: [],
  });
}
