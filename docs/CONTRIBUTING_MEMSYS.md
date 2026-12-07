# Contributing a Memory System (`MemsysPlugin`)

Every memory system evaluated by `membench` — including built-ins (`none`, `notes`, `oracle`), third-party systems (`uniichat`), abliterated/custom experiments, and **SoulVault's `soul-log`** — is a self-contained plugin folder under `memsys/<name>/`.

Adding or submitting a memory system **never** requires editing the core runner, harness adapters, or benchmark code.

---

## 1. Folder Layout

```text
memsys/<name>/
├── memsys.toml        # Required: manifest, attachment surfaces, lifecycle, default params
├── LICENSE            # Required: explicit license
├── PROVENANCE.md      # Required if wrapping upstream code (repo URL, commit SHA, changes)
├── pi/                # Pi harness binding (extensions, appended prompt, etc.)
├── host/              # Optional: background daemon/CLI invoked by lifecycle hooks
├── upstream/          # Optional: vendored upstream code (unmodified where possible)
└── adapter.py         # Optional: Python MemorySystem subclass for host-side hooks (e.g. oracle)
```

---

## 2. Manifest Specification (`memsys.toml`)

```toml
name = "soul-log"
family = "soul-log"                          # Variants share a family on the leaderboard
description = "Canonical append-only CRDT memory log with derived wake projections and nap summaries"
license = "MIT"
attach = ["files", "tools", "lifecycle"]     # Subset of: files | context | tools | lifecycle
needs = ["node>=22.19"]                      # Required sandbox runtimes: python3, bun, node>=22.19
calls_model = true                           # true => gets its own gateway token (component="memory")

[upstream]
source = "https://github.com/nacmonad/soulvault"
commit = "HEAD"

[params]                                     # Defaults; batch variants can override any key
wake_budget_tokens = 2000
bucket_window_sec = 3600
settle_timeout_sec = 600

[harness.pi]                                 # Harness-specific attachment (add [harness.<other>] as needed)
extensions = []                              # Passed to Pi via -e (relative to memsys folder)
append_system_prompt = "pi/prompt.md"        # Prompt block appended to Pi's system prompt
agents_md = "WAKE.md"                        # File under /memlab/memory loaded as global AGENTS.md ("" = none)

[lifecycle]                                  # Shell commands run INSIDE sandbox, cwd = /memlab/memsys/<name>
start  = "node host/cli.mjs start"           # Optional: starts daemon / rebuilds projections before harness
settle = "node host/cli.mjs settle"          # Optional: finishes async indexing/summarization after harness
export = "node host/cli.mjs export"          # Optional: writes /memlab/memory-export.txt (default: concat /memlab/memory)
stop   = "node host/cli.mjs stop"            # Optional: clean shutdown (must flush all state to /memlab/memory)
```

---

## 3. Session Lifecycle & Persistence Contract

Each session runs inside a fresh sandbox as one supervised shell script:

```text
start  →  harness (e.g. Pi)  →  settle  →  export  →  stop
```

### Hard Rules

1. **`/memlab/memory` is the ONLY persistent directory:**
   - Everything under `/memlab/memsys/<name>` is uploaded **fresh** before each session and discarded after.
   - `/tmp`, `/var/tmp`, and `$HOME` are wiped between sessions.
   - **Checkpointing & resume compatibility:** Once `stop` finishes, **100% of the memory system's state must be cleanly flushed to `/memlab/memory`** with no dependency on a surviving background process. This guarantees session-level resume across `$DIEM` epochs, study-snapshot forking, and cross-harness transfer.
2. **Start clean:**
   - Before session 1 of any non-`oracle` trial, `/memlab/memory` must be empty. Shipping pre-built notes or benchmark answers inside a plugin is automatic disqualification.
3. **Model calls via `component="memory"`:**
   - When `calls_model = true`, lifecycle scripts receive `MEMLAB_MODEL_BASE_URL`, `MEMLAB_MODEL`, and `MEMLAB_MODEL_TOKEN`.
   - Those variables are **withheld** from the agent harness process (`LIFECYCLE_ONLY_ENV`). If an extension needs an LLM call, it talks to its local lifecycle host daemon over localhost/Unix socket, which calls the gateway with the memory token.
   - All `component="memory"` tokens and DIEM count toward the trial's per-question inference budget.
4. **No silent failures:**
   - Every lifecycle phase is bounded by `settle_timeout_sec` (default `600`). Any non-zero exit writes `/memlab/memsys-status.json` and classifies the trial as `memsys_failure` — never silently recording a `0` accuracy score.
5. **No network bypass:**
   - Sandboxes have no internet access. Only the gateway's allow-listed model endpoint is reachable.

### Environment Variables Provided Inside the Sandbox

| Variable | Available To | Meaning |
|---|---|---|
| `MEMLAB_MEMORY_DIR` | Lifecycle + Harness | `/memlab/memory` — sole cross-session persistence folder |
| `MEMLAB_MEMSYS_DIR` | Lifecycle + Harness | `/memlab/memsys/<name>` — read-only/fresh plugin folder |
| `MEMLAB_MEMSYS_PARAMS` | Lifecycle + Harness | JSON-encoded effective `[params]` (with variant overrides) |
| `MEMLAB_SESSION` | Lifecycle + Harness | 1-based session number |
| `MEMLAB_MODEL_BASE_URL` | **Lifecycle only** | Gateway OpenAI-compatible base URL (`.../v1`) |
| `MEMLAB_MODEL` | **Lifecycle only** | Pinned model ID |
| `MEMLAB_MODEL_TOKEN` | **Lifecycle only** | Ephemeral gateway token labelled `component="memory"` |

---

## 4. Parameter Variants & Leaderboard Lineage

To sweep hyperparameters (e.g., `uniichat` merge threshold or `soul-log` wake budget) without duplicating folders, define variants in a batch config:

```toml
conditions = ["none", "notes", "soul-log", "soul-log-compact"]

[variants.soul-log-compact]
system = "soul-log"
params = { wake_budget_tokens = 1000 }
```

On the public leaderboard, all variants sharing the same `family` compete under one grouped entry to prevent selective-disclosure gaming ("submit 20 near-identical variants and keep the lucky one").

---

## 5. Submission Gate (Before Spending Pooled `$DIEM`)

Before any submitted memory system is admitted to the shared `$DIEM` queue, it must pass three automated gates locally and in CI:

1. **Static lint (`membench memsys validate <name>`):** Valid `memsys.toml`, explicit `LICENSE`, declared runtimes supported, empty initial state, no hardcoded secrets or network URLs.
2. **Offline synthetic smoke test:** Completes a full synthetic LongMemEval-V2 `mem` trial through the stand-in gateway inside an isolated sandbox with:
   - Zero lifecycle errors (`memsys_failure == 0`),
   - Zero leak-scan hits outside `/memlab/memory`,
   - Clean checkpoint restore (killing sandbox between study and probe and verifying `/memlab/memory` restores identically).
3. **Code review (for public arena runs):** Ensures the plugin respects its declared attachment surface and does not attempt prompt injection against the grader or covert exfiltration.
