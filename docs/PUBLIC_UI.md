# Public-Facing UI Specification (`web/`)

The web UI is a **public-facing leaderboard and forensic explorer** for comparing agent memory systems across benchmarks, harnesses, and models. It is strictly decoupled from the benchmark runner: it reads immutable exported JSON snapshots or a read-only API backed by `results.sqlite`, so it can be hosted publicly (e.g., Vercel / Cloudflare Pages / Fly.io) while runners and the Notary Gateway operate independently.

---

## 1. Design Goals

1. **Make cost and comparability impossible to hide.** Accuracy without spend, haystack trimming, or reader-model provenance is misleading. Every headline row shows both accuracy and cost/efficiency, and non-comparable runs (trimmed haystacks, non-paper reader models, self-reported runs) are visually badged and excluded from the default Official Leaderboard.
2. **Serve two audiences cleanly:**
   - **Researchers & visitors:** Interactive leaderboard, Pareto cost-frontier plot, per-ability radar/bars, and benchmark/harness filters.
   - **Memory-system builders (including SoulVault `soul-log` iteration):** Deep forensic cell inspector showing what the agent stored across sessions, memory diffs, leak-scan proofs, exact reader context/spans, and component-level token/DIEM burn.
3. **Transparent verification tiers:** Clearly distinguish:
   - `Official` — Lab/trusted runner + Notary Gateway + held-out split (ranks on Official Leaderboard).
   - `Notarized` — Community runner + Notary Gateway + validator spot-checks.
   - `Self-Reported` — Uploaded signed bundle from a local gateway run.

---

## 2. Core Pages & Views

### 2.1 Leaderboard (`/`)
- **Filters:** Benchmark (`LongMemEval-V2`, plus future benchmarks), Tier (`small` / `medium`), Variant (`mem` vs `raw`), Harness (`Pi`, plus future harnesses), Model pin, Verification tier (`Official` default, toggle for `Notarized` / `Self-Reported`), Comparability (`Paper-Faithful Only` vs `Include Trimmed/Custom Reader`).
- **Headline Table Columns:**
  - Rank & Memory System (with variant lineage grouping — variants of one system shown expandable under one family)
  - Harness & Agent Model
  - **Overall Accuracy (%)** (with replicate count `n` and confidence interval / spread across studies)
  - **Accuracy @ Fixed Budget** (score within the benchmark's standard per-question budget cap)
  - **Mean Cost / Question (DIEM / USD)** (frozen price sheet + observed Venice cost)
  - **Valid Output Rate (%)** (separating formatting/tool failures from recall failures)
  - **vs. Floor (`none`) & Ceiling (`raw` / `oracle`)** delta
  - Verification Badge & Comparability Badge
- **Interactive Pareto Frontier Chart:**
  - X-axis: Mean Inference Cost per Question (`DIEM` or `tokens`, log scale toggle).
  - Y-axis: Accuracy (`%`).
  - Horizontal reference bands for `none` (`mem` floor) and `raw` (Codex-style ceiling) / `oracle` (when benchmark defines one).
  - Hovering a point highlights the system family and links to its detail page.

### 2.2 Ability & Failure Breakdown (`/benchmarks/<benchmark_id>`)
For **LongMemEval-V2**:
- Grouped breakdown across the 5 abilities: `static`, `dynamic`, `procedure`, `gotchas`, and `abstention` (`*-abs`).
- Stacked outcome bar per system: **Correct** / **Answered Wrong** / **UNKNOWN** / **Invalid Output** / **Budget Exceeded** / **Grader Error** (never hiding failures inside "Wrong").
- Cross-harness matrix view when the same memory system (e.g., `soul-log`, `notes`) has been evaluated on multiple harnesses or in cross-harness transfer mode (`Study: Pi → Probe: Claude Code`).

### 2.3 Memory System Profile (`/systems/<memsys_name>`)
- Manifest metadata: description, license, upstream provenance, attachment surfaces (`context`, `tools`, `lifecycle`, `files`), `calls_model`, declared params.
- Performance across all benchmarks and harnesses.
- **Cost Anatomy:** Stacked bar of tokens and DIEM split by `agent` (study vs probe) vs `memory` (summarization/indexing overhead) vs `grader`, plus prompt-cache hit ratio.
- **Memory Footprint:** Median & p95 size of `/memlab/memory` (bytes, file count) across study sessions.

### 2.4 Cell & Forensic Inspector (`/trials/<trial_id>`)
Everything needed to debug *why* a system passed or failed a specific question:
- **Session Timeline:** Each study session and probe session with status (`finished`, `waiting_for_allowance`, `resumed_from`), duration, tokens, cache hits, and DIEM cost.
- **Memory Diff Viewer:** Diff of `/memlab/memory-export.txt` between consecutive sessions (`Session 1 → 2 → … → Probe`), showing exactly what the system remembered, compressed, or dropped.
- **Integrity & Security Panel:** Leak-scan result (`0 hits` + scanned file count), scratch-wipe confirmation, pinned-model check, `agent_read_memory_files` indicator, and gateway **hash-chain receipt** (`chain_head_hash`, `notary_signature`, `provider_request_ids`).
- **Grader Panel:** Probe's `memory_module_output.json`, expanded `spans_valid` / `spans_invalid`, `memory_context_items` and context token count (`exact` vs `estimate`), reader response, judge reasoning, and gold answer (redacted for private held-out items!).

### 2.5 Compute Pool & `$DIEM` Treasury (`/treasury` — Stage 2)
- Live daily `$DIEM` capacity (pooled delegated keys + Base Vault TVL).
- Current epoch burn bar (`spent / reserved / remaining` + countdown to `nextEpochBegins`).
- Allocation split (`Official Queue` / `Validation & Drift Guards` / `Contributor Quota`).
- Queue depth and estimated days to finish active batches.
- Public **DIEM-Days Contribution Ledger** (verifiable on-chain vault balances + gateway-observed spend reconciliation).

---

## 3. Data Contract Between Indexer and UI

The Python indexer (`membench index --export-public <dir>`) emits deterministic, read-only JSON artifacts (and/or serves them via a thin read-only FastAPI/Starlette API):

- `summary.json` — leaderboard rows, Pareto frontier points, reference baselines (`none`, `raw`, `oracle`), comparability metadata.
- `benchmarks/<id>.json` — per-category breakdowns, question-level matrix (held-out question text/answers automatically scrubbed).
- `systems/<name>.json` — system manifest, cost anatomy, footprint stats, cross-harness results.
- `trials/<trial_id>.json` — full session timeline, memory diffs, integrity checks, grader diagnostics, hash-chain proof.
- `treasury.json` — sanitized daily epoch statements and contributor totals (never contains API keys or private runner paths).

**Privacy scrubbing invariant:** The public exporter strips all host paths, usernames, hostnames, API keys, and held-out question text/answers before writing `public-export/`.
