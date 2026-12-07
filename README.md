# MemoryBenchmark (`membench`)

> **An open, verifiable, cost-bounded benchmarking arena for coding-agent memory systems.**  
> Built around **Pi** + **LongMemEval-V2**, funded by pooled **$DIEM** inference on Base, and engineered to be cleanly extensible across harnesses, benchmarks, and memory substrates (including **SoulVault's `soul-log`**).

---

## Why MemoryBenchmark?

Most published agent-memory scores are impossible to compare: different readers, different judges, silent budget cutoffs that favor cheap no-memory baselines, and self-reported logs with no proof of isolation.

**MemoryBenchmark** fixes this with five architectural invariants:

1. **Three-axis plugin architecture (`Harnesses` × `Benchmarks` × `Memory Systems`):** Add a new harness (Claude Code, OpenCode, OpenClaw), a new benchmark, or a new memory system (`memsys/<name>/`) without touching core orchestration.
2. **Checkpoint-native Session DAG (no Harbor dependency):** Every multi-session trial runs as an immutable sequence of content-addressed `/memlab/memory` snapshots (`Study 1 → [snap_1] → … → Study N → [snap_N] → Probe`). Hitting a Venice `402` or daily allowance cap pauses cleanly (`waiting_for_allowance`) and resumes from session `k` next epoch with **zero lost study spend**, enables **probe forking**, and supports **cross-harness handoff trials** (`Study in Pi → Probe in Claude Code`).
3. **Hard sandbox & credential isolation:** Sessions run in fresh `DockerSandbox` (`--network=none`, `--cap-drop=ALL`, bundled Node 22.19 + Pi 1.5.2 + Bun) or `BubblewrapSandbox` containers whose *only* network egress is a Unix-socket tunnel to the gateway's data port. Real API keys never enter sandboxes, Venice balance headers are stripped, `/memlab/memory` is the sole cross-session channel, and study sessions run adversarial canary leak scans (raw, JSON-escaped, base64, hex, filename).
4. **Strictly stateless Gateway v2 (`local` & `notary` modes):** HTTP workers hold zero mutable state in RAM — sessions, atomic spend reservations, linear non-forking conversation turn locks, and per-session hash chains live in an externalized `GatewayStore` (SQLite WAL locally; Postgres/Redis for horizontal scaling), backed by content-addressed `BlobStore` and Ed25519 Merkle checkpoints.
5. **Accuracy at fixed budget & hardened grading:** Reports both accuracy and an **accuracy–cost (DIEM) Pareto frontier** across `agent`, `memory`, and `grader` components, while separating `grader_error` (HTTP 400/402 or empty reader output) from genuine wrong answers.

---

## Architecture Overview

```mermaid
flowchart LR
    SCH["Allowance Scheduler\n(Interleaved Queue + Checkpoints)"] --> SBX["Isolated Sandbox\n(Docker --network=none / bwrap)\nRO Study Mounts + /memlab/memory"]
    SBX -- "Unix Socket Tunnel\n(Ephemeral Token)" --> GW["Stateless Gateway v2\n(Header Strip + Linear Chain\n+ Hash-Chained $DIEM Ledger)"]
    GW -- "Injected Real Key" --> VEN["Venice AI ($DIEM Pool)\n+ OpenAI / Stand-in"]
    GW --> GRD["Hardened Host Grader\n(Upstream LME-V2 Reader & Judge\nGold Answers Never Enter Sandbox)"]
    GRD --> IDX["SQLite Indexer\n& Privacy-Scrubbed JSON Export"]
    IDX --> WEB["Public Next.js Arena UI\n(/, /arena, /contribute, /treasury, /trials)"]
```

---

## Quick Start (Local Dev & Offline E2E)

Requires **Python 3.12+** (`uv`) and **Node 20+ / pnpm** (for the web UI).

```bash
# 1. Create virtualenv and install membench + test/dev tools
uv venv .venv --python 3.12
uv pip install --python .venv/bin/python -e ".[test,dev]"

# 2. Validate built-in memory system plugins (none, notes, oracle, uniichat)
.venv/bin/membench memsys validate --all

# 3. Run the full offline unit, integration, and E2E suite (29 tests, zero network/spend)
.venv/bin/pytest -v

# 4. Preview the public Next.js landing page, Arena leaderboard, and forensic inspector
pnpm --dir web install
pnpm --dir web dev
# Open http://localhost:3000
```

---

## Running with Live Venice / `$DIEM` via Docker Compose (1 Gateway + 1 Worker + Web)

```bash
# 1. Configure your capped Venice INFERENCE key (recommended: diem=N, usd=0, EPOCH period)
cp .env.example .env
$EDITOR .env

# 2. Build the pinned Pi 1.5.2 + Node 22.19 + Bun sandbox image
docker build -t membench-pi:1.5.2 src/membench/sandbox/docker

# 3. Start the stateless Gateway + Public Web UI
docker compose up -d gateway web

# 4. Generate a synthetic pack (or extract a real LongMemEval-V2 subset) and launch a batch
docker compose run --rm worker lme2 synth --out /data/data-packs/lme2-synth
docker compose run --rm worker batch launch /app/configs/lme2-venice.example.toml --home /data

# 5. Grade finished probes host-side and publish the scrubbed snapshot to the UI
docker compose run --rm worker lme2 grade \
  --batch <batch_id> \
  --data-root /data/data-packs/lme2-synth \
  --home /data \
  --reader-model qwen3-5-35b-a3b \
  --judge-model openai-gpt-52 \
  --gateway-data-url http://gateway:8787 \
  --gateway-control-url http://gateway:8788

docker compose run --rm worker index --rebuild --home /data --export-public /public-data
```

---

## Five Ways to Contribute

| Track | What You Contribute | Guide |
|---|---|---|
| **1. Lend `$DIEM`** | Idle daily Venice inference yield (`$1/DIEM/day` on Base) via zero-custody scoped keys (Stage 1) or principal-preserving Base ERC-4626 Vault (Stage 2) — withdraw principal anytime | [docs/WEB3_DIEM_TREASURY.md](docs/WEB3_DIEM_TREASURY.md) |
| **2. Agent Runs** | Community Docker worker executing isolated sandboxes via Work Tickets against our Notary Gateway (zero API keys on your machine) | [docker-compose.yml](docker-compose.yml) |
| **3. Both (`$DIEM` + Runs)** | Pair your daily `$DIEM` window with local compute for maximum throughput & researcher ablation quota | `/contribute#both` |
| **4. Scenarios & Benchmarks** | New `BenchmarkAdapter` suites, staleness/abstention traps, or private held-out items with synthetic offline packs | [docs/CONTRIBUTING_BENCHMARK.md](docs/CONTRIBUTING_BENCHMARK.md) |
| **5. Memory Systems & Handoff Proficiency** | New `memsys/<name>/` plugins (`notes`, `uniichat`, `soul-log`, abliterated/custom) and cross-harness handoff adapters (`HarnessAdapter`) | [docs/CONTRIBUTING_MEMSYS.md](docs/CONTRIBUTING_MEMSYS.md) · [docs/CONTRIBUTING_HARNESS.md](docs/CONTRIBUTING_HARNESS.md) |

---

## Repository Layout

```text
MemoryBenchmark/
├── docs/                           # Architecture, contributor specs, public UI & Web3 $DIEM treasury
├── src/membench/
│   ├── gateway/                    # Stateless Local/Notary proxy, Venice/DIEM ledger, stand-in & cassettes
│   ├── sandbox/                    # DockerSandbox (Pi 1.5.2 + Node 22.19 + Bun), Bubblewrap, Unix forwarder, leak scan
│   ├── core/                       # Checkpoint-native Session DAG runner, SHA-256 memory snapshots & diffs
│   ├── harnesses/                  # HarnessAdapter ABC + PiHarness + ScriptedHarness
│   ├── memsys/                     # MemsysPlugin manifest loader, validator, lifecycle composer
│   ├── benchmarks/                 # BenchmarkAdapter ABC + LongMemEval-V2 adapter + 3 sample scenarios
│   ├── scheduler/                  # Cost estimator, whole-cell admission, interleaved multi-epoch scheduler
│   └── record/                     # Disposable SQLite indexer + privacy-scrubbed public JSON exporter
├── memsys/                         # Built-in & reference memory plugins: none, notes, oracle, uniichat
├── benchmarks/longmemeval_v2/      # Vendored unmodified upstream LongMemEval-V2 (Apache-2.0)
├── configs/                        # Example gateway, price-sheet, and LME-V2 batch manifests
├── docker/                         # Runtime (gateway/worker) and Next.js production Dockerfiles
├── web/                            # Public Next.js 15 Landing Page, Arena, Contribute, Treasury & Forensic UI
├── tests/                          # Unit, stateless multi-worker integration, and full E2E test suites
└── .github/workflows/              # CI checks + public GitHub Pages deployment for web/
```

---

## Documentation

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — Core system, stateless gateway, sandbox security, checkpoint runner, and SoulVault `soul-log` alignment
- [docs/CONTRIBUTING_HARNESS.md](docs/CONTRIBUTING_HARNESS.md) — Adding new coding-agent harnesses
- [docs/CONTRIBUTING_BENCHMARK.md](docs/CONTRIBUTING_BENCHMARK.md) — Adding new memory benchmarks & tasks
- [docs/CONTRIBUTING_MEMSYS.md](docs/CONTRIBUTING_MEMSYS.md) — Building & validating `memsys/` plugins
- [docs/PUBLIC_UI.md](docs/PUBLIC_UI.md) — Public leaderboard, Pareto frontier & forensic explorer spec
- [docs/WEB3_DIEM_TREASURY.md](docs/WEB3_DIEM_TREASURY.md) — Notary Gateway verification tiers & Base `$DIEM` compute pool

## Roadmap

- [x] **Milestone 1:** Architecture, contributor contracts, Web3 `$DIEM` treasury spec, repo scaffold
- [x] **Milestone 2:** Strictly stateless Gateway v2 (`local`/`notary`), Venice/DIEM ledger, header stripping, linear chain, stand-in/cassettes
- [x] **Milestone 3:** Native Docker/Bubblewrap sandboxes, Unix-socket forwarder, adversarial leak scanner, Checkpoint Session Runner, `PiHarness`, `memsys/{none,notes,oracle,uniichat}`, 3 sample scenarios
- [x] **Milestone 4:** Vendored LongMemEval-V2 adapter (resumable packs, RO study mounts, hardened host grader) + allowance-aware interleaved scheduler
- [x] **Milestone 5:** SQLite indexer, privacy-scrubbed public JSON exporter, Docker Compose stack, public Next.js UI & GitHub Pages CI
- [ ] **Milestone 6:** Live Venice/`$DIEM` full-scale LongMemEval-V2 runs, Stage 1 delegated key pool (`generate_web3_key`), Stage 2 Base ERC-4626 `$DIEM` Vault (`contracts/`)
