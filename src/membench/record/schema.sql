-- Disposable derived SQLite schema for membench v2 (rebuilt anytime from record/)

CREATE TABLE IF NOT EXISTS trials (
    trial_id TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL,
    benchmark TEXT NOT NULL,
    item_id TEXT NOT NULL,
    variant TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'default',
    condition TEXT NOT NULL,
    memsys_name TEXT NOT NULL,
    memsys_family TEXT NOT NULL,
    memsys_tree_hash TEXT NOT NULL,
    harness TEXT NOT NULL,
    probe_harness TEXT NOT NULL,
    model TEXT NOT NULL,
    status TEXT NOT NULL,
    verification_tier TEXT NOT NULL,       -- Official | Notarized | Self-Reported
    comparable_to_upstream INTEGER NOT NULL DEFAULT 0,
    trimmed INTEGER NOT NULL DEFAULT 0,
    synthetic INTEGER NOT NULL DEFAULT 0,
    sandbox_kind TEXT NOT NULL,
    sandbox_isolated INTEGER NOT NULL DEFAULT 0,
    forked_from_trial TEXT,
    forked_from_snapshot TEXT,
    resume_from_session INTEGER,
    last_completed_snapshot TEXT,
    session_count INTEGER NOT NULL DEFAULT 0,
    leak_clean INTEGER NOT NULL DEFAULT 1,
    chain_verified INTEGER NOT NULL DEFAULT 0,
    agent_tokens INTEGER NOT NULL DEFAULT 0,
    memory_tokens INTEGER NOT NULL DEFAULT 0,
    grader_tokens INTEGER NOT NULL DEFAULT 0,
    cached_tokens INTEGER NOT NULL DEFAULT 0,
    agent_diem REAL NOT NULL DEFAULT 0.0,
    memory_diem REAL NOT NULL DEFAULT 0.0,
    grader_diem REAL NOT NULL DEFAULT 0.0,
    total_inference_diem REAL NOT NULL DEFAULT 0.0,
    max_memory_bytes INTEGER NOT NULL DEFAULT 0,
    max_memory_files INTEGER NOT NULL DEFAULT 0,
    grade_status TEXT,                     -- graded | grader_error | awaiting_grade | null
    grader_error TEXT,
    correct INTEGER,                       -- 0 | 1 | NULL
    output_valid INTEGER,
    is_unknown INTEGER DEFAULT 0,
    memory_context_items INTEGER DEFAULT 0,
    reader_model TEXT,
    judge_model TEXT,
    context_token_counter TEXT
);

CREATE TABLE IF NOT EXISTS sessions (
    trial_id TEXT NOT NULL,
    session_index INTEGER NOT NULL,
    kind TEXT NOT NULL,
    harness TEXT NOT NULL,
    status TEXT NOT NULL,
    exit_code INTEGER NOT NULL,
    input_snapshot_hash TEXT,
    output_snapshot_hash TEXT,
    memory_bytes INTEGER NOT NULL DEFAULT 0,
    memory_files INTEGER NOT NULL DEFAULT 0,
    start_ms INTEGER NOT NULL DEFAULT 0,
    harness_ms INTEGER NOT NULL DEFAULT 0,
    settle_ms INTEGER NOT NULL DEFAULT 0,
    export_ms INTEGER NOT NULL DEFAULT 0,
    stop_ms INTEGER NOT NULL DEFAULT 0,
    leak_clean INTEGER NOT NULL DEFAULT 1,
    gateway_session_id TEXT,
    memory_gateway_session_id TEXT,
    chain_head TEXT,
    error_detail TEXT,
    PRIMARY KEY (trial_id, session_index)
);

CREATE TABLE IF NOT EXISTS wallet_epochs (
    wallet_id TEXT NOT NULL,
    epoch_id TEXT NOT NULL,
    spent_diem REAL NOT NULL DEFAULT 0.0,
    reserved_diem REAL NOT NULL DEFAULT 0.0,
    spent_usd REAL NOT NULL DEFAULT 0.0,
    reserved_usd REAL NOT NULL DEFAULT 0.0,
    request_count INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (wallet_id, epoch_id)
);

CREATE VIEW IF NOT EXISTS v_leaderboard AS
SELECT
    benchmark,
    variant,
    condition,
    memsys_name,
    memsys_family,
    harness,
    probe_harness,
    model,
    verification_tier,
    MAX(comparable_to_upstream) AS comparable_to_upstream,
    COUNT(*) AS total_trials,
    SUM(CASE WHEN status = 'finished' AND grade_status = 'graded' THEN 1 ELSE 0 END) AS graded_trials,
    SUM(CASE WHEN status = 'finished' AND grade_status = 'graded' AND correct = 1 THEN 1 ELSE 0 END) AS correct_trials,
    SUM(CASE WHEN grade_status = 'grader_error' THEN 1 ELSE 0 END) AS grader_errors,
    SUM(CASE WHEN status = 'budget_exceeded' THEN 1 ELSE 0 END) AS budget_exceeded_trials,
    SUM(CASE WHEN status = 'waiting_for_allowance' THEN 1 ELSE 0 END) AS waiting_trials,
    SUM(CASE WHEN output_valid = 1 THEN 1 ELSE 0 END) AS valid_outputs,
    AVG(CASE WHEN status = 'finished' AND grade_status = 'graded' THEN CAST(correct AS REAL) END) AS accuracy,
    AVG(total_inference_diem) AS mean_diem,
    AVG(agent_tokens + memory_tokens) AS mean_tokens,
    AVG(CASE WHEN (agent_tokens + memory_tokens) > 0
             THEN CAST(cached_tokens AS REAL) / CAST(agent_tokens + memory_tokens AS REAL)
             ELSE 0.0 END) AS cache_hit_ratio,
    AVG(max_memory_bytes) AS mean_memory_bytes,
    SUM(agent_diem) AS sum_agent_diem,
    SUM(memory_diem) AS sum_memory_diem,
    SUM(grader_diem) AS sum_grader_diem
FROM trials
WHERE forked_from_trial IS NULL
GROUP BY benchmark, variant, condition, memsys_name, memsys_family, harness, probe_harness, model, verification_tier;

CREATE VIEW IF NOT EXISTS v_category_breakdown AS
SELECT
    benchmark,
    variant,
    condition,
    memsys_family,
    category,
    COUNT(*) AS total,
    SUM(CASE WHEN grade_status = 'graded' AND correct = 1 THEN 1 ELSE 0 END) AS correct,
    SUM(CASE WHEN grade_status = 'graded' AND correct = 0 AND is_unknown = 0 THEN 1 ELSE 0 END) AS wrong,
    SUM(CASE WHEN grade_status = 'graded' AND is_unknown = 1 THEN 1 ELSE 0 END) AS unknown,
    SUM(CASE WHEN output_valid = 0 AND status = 'finished' THEN 1 ELSE 0 END) AS invalid_output,
    SUM(CASE WHEN status = 'budget_exceeded' THEN 1 ELSE 0 END) AS budget_exceeded,
    SUM(CASE WHEN grade_status = 'grader_error' THEN 1 ELSE 0 END) AS grader_error
FROM trials
WHERE forked_from_trial IS NULL
GROUP BY benchmark, variant, condition, memsys_family, category;
