# Architecture — `membench` v2

This document is the technical blueprint for **MemoryBenchmark (`membench` v2)**. It picks up from the v1 `memlab` prototype (and its first real Venice/DIEM LongMemEval-V2 runs) while replacing v1's monolithic Harbor orchestration with a checkpoint-native, three-axis extensible architecture designed for:

1. **Single-operator rigor** (fast local iteration, zero-waste session resume across daily `$DIEM` resets, honest cost & accuracy accounting).
2. **Multi-contributor extensibility** (independent plugins for harnesses, benchmarks, and memory systems).
3. **Public verifiability & Web3 compute pooling** (Notary Gateway + Base `$DIEM` treasury; see [WEB3_DIEM_TREASURY.md](WEB3_DIEM_TREASURY.md)).
4. **Informing SoulVault's canonical memory substrate (`soul-log`)** — directly answering open engineering questions about wake budgets, contradiction flagging, and cross-harness memory portability.

---

## 1. High-Level Topology

```mermaid
flowchart LR
    subgraph Host["Runner Host (Local or Community Node)"]
        SCH["Allowance Scheduler\n& Session DAG Runner"]
        SBX["Isolated Sandbox\n(Docker / Bubblewrap)\n--network=none"]
        FWD["Unix-Socket\nGateway Forwarder"]
        MEM["/memlab/memory\n(Content-Addressed Snapshots)"]
        DATA["Read-Only Data Pack\n(Trajectories & Screenshots)"]
        SCH --> SBX
        MEM <--> SBX
        DATA -. "RO bind mount\n(study / raw only)" .-> SBX
        SBX --> FWD
    end

    subgraph GW["Gateway (Local or Hosted Notary)"]
        AUTH["Session / Ticket Auth\n+ Linear Chain Check"]
        POL["Route / Model / Param\nAllow-List + Header Strip"]
        LED["Hash-Chained Log\nrequests.jsonl + ledger.jsonl"]
        AUTH --> POL --> LED
    end

    subgraph Prov["Model Providers"]
        VEN["Venice AI ($DIEM Pool)\n/v1/chat/completions\n/models /api_keys/rate_limits"]
        OTH["Other OpenAI-Compat\n(Local vLLM / OpenAI / Stand-in)"]
    end

    subgraph Pub["Record, Grading & Public UI"]
        GRD["Host / Coordinator Grader\n(Gold Answers Never Enter Sandbox)"]
        IDX["SQLite Indexer\n& Public Snapshot Exporter"]
        UI["Public Leaderboard\n& Forensic Explorer (web/)"]
    end

    FWD -- "HTTP/TLS\n(ephemeral session token)" --> AUTH
    LED -- "Injected real key" --> VEN
    LED --> OTH
    LED --> GRD
    MEM --> GRD
    GRD --> IDX --> UI
```

---

## 2. Tech Stack & Three-Axis Plugin Model

| Layer | Technology | Why |
|---|---|---|
| **Core Runner, Gateway, Sandbox, Scheduler, Benchmark Adapters** | **Python 3.12** (`uv`, `starlette`, `uvicorn`, `httpx`, `cryptography`) | Upstream LongMemEval-V2 (`evaluation/`, `data/`, `memory_modules/`, `transformers`) is Python — calling V2's validators, context builder, and scorers directly in-process avoids brittle IPC rewrites and matches researcher ergonomics. |
| **Public Leaderboard, Forensic Explorer & Web3 UI (`web/`)** | **Next.js (App Router, TypeScript)** + Tailwind + `wagmi`/`viem` | Replaces v1's local Jinja pages with a deployable public web app supporting interactive Pareto charts, memory-diff inspectors, and Base wallet flows (`generate_web3_key` SIWE + `$DIEM` Vault UI), aligned with `soulvault/apps/web`. |
| **On-Chain `$DIEM` Vault (Stage 2, `contracts/`)** | **Solidity + Foundry** (Base) | Principal-preserving ERC-4626 `$DIEM` vault with EIP-1271 delegated inference signing. |

Core orchestration knows nothing about Pi internals, LongMemEval-V2 file layouts, or how UniiChat stores trees. Every experiment cell is a point in a three-dimensional matrix:

| Axis | Abstraction | Location | Reference Implementation | Contributor Guide |
|---|---|---|---|---|
| **Harness** | `HarnessAdapter` | `src/membench/harnesses/` | `pi` (Pi coding agent, pinned) | [CONTRIBUTING_HARNESS.md](CONTRIBUTING_HARNESS.md) |
| **Benchmark** | `BenchmarkAdapter` | `src/membench/benchmarks/` | `lme2` (LongMemEval-V2) | [CONTRIBUTING_BENCHMARK.md](CONTRIBUTING_BENCHMARK.md) |
| **Memory System** | `MemsysPlugin` | `memsys/<name>/` | `none`, `notes`, `oracle`, `uniichat` | [CONTRIBUTING_MEMSYS.md](CONTRIBUTING_MEMSYS.md) |

Because **Harnesses** and **Memory Systems** are decoupled by `/memlab/memory` and the `memsys.toml` lifecycle contract, v2 natively supports **cross-harness trials**: e.g., running study sessions in **Pi**, checkpointing `/memlab/memory`, and running the probe session in **Claude Code** or **OpenClaw**.

---

## 3. Native Session/Checkpoint DAG Runner (Replacing Harbor)

In v1, Harbor ran a multi-session trial as one monolithic process. That caused four severe problems during real Venice/DIEM runs:
- A budget stop or `402` in session 6 destroyed sessions 1–5; retrying re-paid the entire study cost.
- Probing multiple replicates or questions required re-running identical study histories.
- Every compiled task duplicated gigabytes of trajectory + screenshot tarballs on disk.
- Harbor's `resume` command deleted unknown folders inside job directories.

### v2 Session Model

A trial is a deterministic sequence of **Sessions** persisted as content-addressed checkpoints under `MEMBENCH_HOME/record/`:

```text
Session 1 (study)  -> snap_1 (sha256 of /memlab/memory + export + leak_report)
Session 2 (study)  -> snap_2
...
Session N (study)  -> snap_N
Session N+1 (probe)-> probe artifacts (e.g. memory_module_output.json) + snap_{N+1}
```

Each session executes as a pure transition:

```text
Input:
  - input_memory_snapshot : sha256 | empty
  - workspace_mounts      : list[ReadOnlyMount]   # e.g., study trajectory slice; omitted on mem probe
  - instruction_text      : str                   # + optional question image
  - harness               : HarnessAdapter (pinned version)
  - memsys                : MemsysPlugin (pinned directory tree hash + params)
  - gateway_session       : ephemeral token + policy + budget

Output:
  - output_memory_snapshot: sha256 (tar/tree snapshot of /memlab/memory)
  - memory_export         : /memlab/memory-export.txt
  - artifacts             : probe outputs (collected into record)
  - leak_report           : canary scan result (for study sessions in mem mode)
  - phase_timings_ms      : {start_ms, harness_ms, settle_ms, export_ms, stop_ms}
  - status                : finished | waiting_for_allowance | budget_exceeded | memsys_failure | infra_failure | agent_timeout
```

### Capabilities Unlocked

1. **Exact session-level resume:** If session `k` hits a `402` (`waiting_for_allowance`), sessions `1..k-1` are immutable checkpoints on disk. When the next DIEM epoch opens, the scheduler restores `snap_{k-1}` into a fresh sandbox and runs only from session `k`. Partial spend from the interrupted session `k` is recorded explicitly as `lost_spend` so accounting stays exact.
2. **Study-snapshot forking:** Run the expensive study sessions once to produce `snap_N`, then fork multiple cheap probe replicates (or multiple questions sharing a study prefix) from `snap_N`. Forks carry `forked_from_trial` metadata so the scorer reports them as **within-study variance**, never inflating independent replicate counts.
3. **Zero-copy read-only study mounts:** Study trajectories and screenshots live once in a content-addressed data pack (`MEMBENCH_HOME/data-packs/<pack_hash>/`) and are bind-mounted **read-only** into `/app/trajectories` for study (and `raw` probe) sessions. For `mem` probe sessions, the mount is simply absent — zero tarball duplication and structurally impossible to leave `/app` trajectory copies behind.
4. **Cross-harness portability runs:** Because `snap_N` holds only `/memlab/memory`, a trial config can specify `study_harness = "pi"` and `probe_harness = "claude-code"` to test harness-independent memory substrates like SoulVault's `soul-log`.

---

## 4. Sandbox Isolation & Security Model

Both sandbox backends enforce identical isolation guarantees and never use `/tmp` as a root (all runtime roots live under `MEMBENCH_HOME/sandboxes/<trial>/<session>/` so host `/tmp` cleanups cannot kill live runs).

### Security Invariants (Both Backends)

| Threat | Control |
|---|---|
| Direct internet exfiltration or bypassing gateway | Private network namespace (`docker --network=none` or `bwrap --unshare-net`). The **only** reachable endpoint inside the sandbox is `http://127.0.0.1:<port>` (or `http://gateway:<port>`) forwarded over a Unix domain socket to the host gateway's data port. |
| Provider API key leakage | Sandboxes receive only an ephemeral placeholder token (`mlt_<random>`) valid for one session. Real keys exist exclusively in the host/notary gateway process. |
| Agent seeing memory system's model token | `MEMLAB_MODEL_TOKEN` (component `memory`) is injected **only** into lifecycle commands (`start`/`settle`/`export`/`stop`), never into the harness/agent process environment (`LIFECYCLE_ONLY_ENV`). |
| Agent reading provider balance headers | Gateway strips all `x-venice-*` and upstream billing/rate-limit headers before forwarding responses to the sandbox. |
| Cross-session smuggling outside `/memlab/memory` | Every session starts in a **fresh container / fresh filesystem** with only the previous session's `/memlab/memory` snapshot restored. `/tmp`, `/var/tmp`, and `$HOME` are wiped/ephemeral per session. After each `mem` study session, a **canary leak scanner** checks writable paths outside `/memlab/memory` (including JSON-escaped and base64-encoded variants) for verbatim study strings. |
| Gold answer exposure | Gold answers and benchmark private metadata never enter the sandbox or scenario mount; grading executes on the host/coordinator strictly after the probe exits. |
| Host filesystem / privilege escalation | `DockerSandbox` runs with `--cap-drop=ALL`, `--security-opt=no-new-privileges`, non-root agent user (root verifier step only when needed), configurable build network mode, and pinned image digest containing **Node ≥ 22.19**, pinned **Pi**, **Bun**, and **Python 3.12**. `BubblewrapSandbox` uses explicit read-only binds (including merged-`/usr` symlink support) and unshared PID/IPC/net/UTS namespaces. |

---

## 5. Gateway v2 (`local` & `notary` Modes — Strictly Stateless Workers)

One Starlette/uvicorn proxy service with two listeners:
- **Data listener** (default `127.0.0.1:8787`, or TLS/public in `notary` mode): OpenAI-compatible `/v1/chat/completions` (plus task routes). Accepts only registered/signed session tokens.
- **Control listener** (default `127.0.0.1:8788`, loopback-only, Bearer admin key mode `0600`): registers/deregisters sessions, issues/verifies Work Tickets, and exposes spend/allowance health.

### Horizontal Scalability: Zero Mutable State in Worker RAM

In v1, the gateway held sessions and budgets in Python dicts and appended directly to local files — restarts forgot active sessions and multiple replicas could not share budgets. In v2, **HTTP worker processes hold zero mutable state in RAM**:

- **`GatewayStore` backend interface (`src/membench/gateway/store.py`):**
  - **Local / single-host:** `SqliteGatewayStore` (WAL mode + `BEGIN IMMEDIATE` transactions) — zero external infrastructure required on a laptop, ACID reservations, and survives gateway restarts cleanly.
  - **Horizontal / production Notary:** Drop-in `PostgresGatewayStore` / Redis backend behind a load balancer with zero changes to HTTP handlers.
- **Atomic reservations & CAS concurrency:**
  - Budget and wallet-epoch reservations happen atomically in the store (`charged + reserved + estimate <= cap`), preventing double-spend across N replicas.
  - Linear conversation enforcement uses an atomic compare-and-swap on `(session_id, turn_index, expected_prefix_hash)` — if two concurrent requests attempt to fork a session across different replicas, one deterministically fails with `409 membench_conversation_fork`.
- **Per-session hash chains (no global write lock):**
  - Instead of serializing every request worldwide on a single global hash chain, each session maintains its own `seq_no` + `prev_hash` chain (`requests` and `ledger` entries), with periodic Ed25519-signed Merkle checkpoints over completed sessions.
- **`BlobStore` backend interface (`src/membench/gateway/blobs.py`):**
  - Verbatim request/response bodies are stored content-addressed by `sha256` via `LocalFileBlobStore` on disk or `S3BlobStore` (S3/R2/MinIO) in production.
- **Stateless policy verification:** Session tokens can be Ed25519-signed (carrying immutable policy claims verified without a DB round-trip, checked against the store only for revocation, reservations, and linear-chain CAS).

### Key v2 Upgrades Over v1

1. **Strict request policy:** Rejects unknown session tokens (`401`), oversized bodies (`413`), unpinned models (`403`), non-allowlisted top-level JSON parameters (`403`), duplicate JSON keys (`400`), external URLs in multimodal content parts (`403` — inline `data:` only), non-function provider tools (`403`), and streaming requests missing `stream_options.include_usage` (`400`).
2. **Response header stripping:** Captures `x-request-id`, `x-venice-model-id`, `x-venice-balance-diem`, `x-venice-balance-usd`, and rate-limit headers into the gateway log, then **strips them** before sending the response to the sandbox.
3. **Venice / DIEM native accounting:**
   - Parses Venice's `"cost": {"usd": ..., "diem": ...}` from completion payloads whenever present.
   - Snapshots live model IDs and per-token pricing from `GET /models` into `record/spend/prices/<snapshot_id>.json` before each batch.
   - Appends one line per paid call to `record/gateway/ledger.jsonl` recording: `request_id`, `provider_request_id`, `wallet_id`, `epoch_id`, `labels` (`batch`, `trial`, `session`, `component`), `tokens` (`prompt`, `completion`, `cached`, `reported|estimated`), `provider_cost`, `priced_cost` (against frozen price sheet), `balance_before`, and reservation state (`reserved → settled | released | estimated`).
   - Classifies HTTP `402` (`API_KEY_DIEM_SPEND_LIMIT_EXCEEDED`, `API_KEY_USD_SPEND_LIMIT_EXCEEDED`, `INSUFFICIENT_BALANCE`) as a distinct violation code (`membench_allowance_exhausted`) so the runner transitions cleanly to `waiting_for_allowance` instead of `infra_failure`.
4. **Daily wallet reconciliation:** Writes `record/spend/statements/<wallet>/<epoch>.json` placing our `ledger.jsonl` totals side-by-side with Venice's `/billing/usage-history` (matched by `provider_request_id`) and flagging any discrepancy.
5. **Notary primitives (built-in from day 1, zero-cost in local mode):**
   - **Hash chaining:** Every line in `requests.jsonl` and `ledger.jsonl` includes `prev_hash = sha256(previous_line)` and optional Ed25519 checkpoint signatures.
   - **Linear conversation check (optional per-session flag):** Verifies that request `t` extends request `t-1` plus the gateway's notarized response `t-1`, blocking hidden conversation forking by untrusted remote runners.
6. **Stand-in & cassette replay:** Built-in deterministic scripted/cassette mock provider so the full pipeline (gateway + sandbox + Pi + memsys + LME-V2 grader + indexer) runs in CI with zero network or spend.

---

## 6. Allowance-Aware Scheduler & Cost Frontier

Because Venice `$DIEM` allowances are a **daily flow that expires at epoch reset** (and empirical resets may differ from docs — always poll `GET /api_keys/rate_limits` for `nextEpochBegins` and live remaining DIEM/USD), batch execution is designed around **whole-session / whole-trial admission**:

1. **Cost estimation:** Before admitting a session or trial, estimate its spend from historical `(scenario_bytes, memsys, model)` ratios (or a conservative byte-to-token prior + calibration run for new systems), including a configurable safety margin (default `15%`).
2. **Admit whole, never starve mid-trial:** Reserve estimated spend against the wallet's remaining epoch allowance before launching. If remaining allowance (or remaining time before `nextEpochBegins`) is insufficient, mark the trial `waiting_for_allowance` and sleep until the next epoch opens.
3. **Interleaved condition scheduling:** Advance conditions (`none`, `notes`, `uniichat`, etc.) round-robin across questions rather than draining one condition first. This prevents an allowance exhaustion from skewing the batch toward cheap conditions.
4. **Accuracy at fixed budget (headline fairness axis):** Every benchmark protocol can declare a **per-question inference budget** (denominated in frozen-price-sheet cost or tokens across `agent + memory`, excluding `grader`). Systems that exhaust the question's own budget terminate cleanly and score on whatever output they produced — measuring real efficiency rather than letting expensive systems buy higher scores with 10× more tokens.

---

## 7. Record, Indexing & Public-Facing Export

Everything written at runtime lives under `MEMBENCH_HOME` (default `~/membench-home`):

```text
$MEMBENCH_HOME/
├── data-packs/             # Content-addressed benchmark datasets (SHA-256 verified, resumable)
├── sandboxes/              # Ephemeral per-session sandbox roots (never /tmp)
├── record/                 # IMMUTABLE source of truth (append-only, never mutated)
│   ├── batches/<batch_id>/
│   │   ├── manifest.json   # Pinned configs, memsys tree hashes, harness & image digests
│   │   ├── trials/<trial>/ # Per-session checkpoints, memory exports, leak reports, probe outputs
│   │   ├── grades/         # Append-only grader JSONL (never silently overwrites)
│   │   └── schedule.jsonl  # Epoch plans & admissions
│   ├── gateway/
│   │   ├── sessions.jsonl
│   │   ├── requests.jsonl  # Hash-chained request log
│   │   ├── ledger.jsonl    # Hash-chained financial ledger
│   │   └── bodies/         # Exact request/response bytes (quota-bounded)
│   └── spend/
│       ├── prices/         # Frozen Venice/provider price snapshots
│       └── statements/     # Daily per-wallet provider reconciliation statements
├── results.sqlite          # Derived, disposable (rebuilt anytime via `membench index --rebuild`)
└── public-export/          # Static JSON bundles / API backing the public web UI
```

### Hardened Grading Rules (Learned from v1 Laptop Run)

In v1's first real run, empty/failed reader calls silently produced `correct: 0` with `usage: 0`. In v2:
- **Never conflate grader failures with wrong answers.** Empty or errored reader/judge calls emit status `grader_error` (retryable without re-running the trial), distinct from `correct`, `wrong`, `unknown`, `invalid_output`, and `budget_exceeded`.
- Every grade line records `memory_context_items`, `spans_valid`, `spans_invalid`, `context_token_counter` (`qwen3.5-9b-exact` vs `estimate`), `trimmed` flag, and pinned `reader_model` / `judge_model`.
- Any deviation from upstream LME-V2 defaults (trimmed haystack, non-paper reader model, estimated token counter) is propagated all the way to the public UI as an explicit comparability badge.

---

## 8. How `membench` Informs SoulVault (`soul-log`)

This benchmarking platform directly feeds architectural and parameter decisions for **SoulVault's canonical memory substrate** (`soul-log`, [soulvault#46](https://github.com/nacmonad/soulvault/issues/46)), its containerized harness ([soulvault#39](https://github.com/nacmonad/soulvault/issues/39)), and its secret-isolation model ([soulvault#45](https://github.com/nacmonad/soulvault/issues/45)):

| SoulVault Open Question | How `membench` v2 Measures It |
|---|---|
| **Replace vs. shadow memory (#46)** | `/memlab/memory` is enforced as the sole cross-session channel (with scratch wipes + canary leak scans), matching `soul-log`'s "harness memory is disposable" rule. |
| **Structured 280-byte CRDT log + projections vs. tree summaries vs. flat notes** | Side-by-side comparison of `memsys/soul-log` vs `memsys/uniichat` vs `memsys/notes` vs `memsys/none` vs `raw` on identical LongMemEval-V2 questions at identical per-question budgets. |
| **Wake budget & bucket window sizing (#46 open question)** | Sweep `memsys/soul-log` param variants (`wake_budget`, `bucket_window`) on the accuracy–cost Pareto frontier to pick empirically optimal defaults. |
| **LLM `nap` summary pass & contradiction flagging** | Measured directly by LME-V2's `dynamic-environment`, `errors-gotchas`, and `*-abs` (false-premise abstention) categories, plus `component="memory"` token overhead. |
| **Harness-independent continuity (#46 core thesis)** | Cross-harness trials: study in `PiHarness`, restore `/memlab/memory`, probe in `ClaudeCodeHarness` or `OpenClawHarness` — verifying zero harness lock-in. |
| **Zero-secret harness execution (#45)** | Mirrors the same boundary: secrets live outside LLM context, trajectories, and container disk (gateway injection here; LKRP `get_secret` tool in SoulVault). |
