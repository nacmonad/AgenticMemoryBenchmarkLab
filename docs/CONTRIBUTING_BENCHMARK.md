# Contributing a Benchmark (`BenchmarkAdapter`)

**LongMemEval-V2** (`lme2`) is the base benchmark in `membench`, but the platform is built so researchers can plug in additional memory benchmarks, multi-session coding tasks, or private held-out suites without modifying the sandbox, gateway, scheduler, or harnesses.

---

## 1. What a Benchmark Adapter Owns

A benchmark adapter lives under `src/membench/benchmarks/<name>/` and implements four clean stages:

1. **Data Pack (`fetch_data` / `validate_data`):** Resumable, SHA-256 verified download and packing into `MEMBENCH_HOME/data-packs/<name>-<hash>/`. Downloads **never** happen during a benchmark run.
2. **Compilation (`compile_trial_spec`):** Turns each benchmark item into a **Session DAG** (`Study 1 → … → Study N → Probe`), declaring:
   - Read-only workspace mounts per session (e.g., `/app/trajectories` in study sessions; omitted in `mem` probe),
   - Per-session instructions (and optional images),
   - Leak-scan **canaries** (distinctive strings from study material that must never appear outside `/memlab/memory` after a study session),
   - Probe artifacts to collect (e.g., `/app/memory_module_output.json`),
   - Optional `oracle` memory content (only when the benchmark has ground-truth evidence),
   - Comparability metadata (e.g., `trimmed: bool`, dataset revision hash).
3. **In-Sandbox Probe Verifier (`verify_probe`):** A lightweight, gold-answer-free check run inside the sandbox at the end of the probe session (e.g., validating output JSON schema or running repo unit tests).
4. **Host-Side Grader (`grade_probe`) & Aggregator (`aggregate_metrics`):** Runs on the host/coordinator **after** the sandbox exits, using the gold answer (which never enters the sandbox). Any LLM reader/judge calls route through the gateway with `component="grader"` so their tokens/cost are logged and separated from agent/memory spend.

---

## 2. The `BenchmarkAdapter` Interface

```python
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class SessionSpec:
    index: int                           # 1-based
    kind: str                            # "study" | "teach" | "filler" | "probe"
    instruction: str
    images: list[Path]                   # Host paths inside data pack
    ro_mounts: dict[str, Path]           # container_path -> host_path (mounted read-only)
    rw_seed_dir: Path | None             # Optional initial writable files for /app
    canaries: list[tuple[str, str]]      # (canary_id, literal) to scan after session
    collect_artifacts: list[str]         # Paths under /app to capture into record


@dataclass(frozen=True)
class TrialSpec:
    benchmark: str                       # e.g. "lme2"
    item_id: str                         # e.g. "0382ed92"
    variant: str                         # e.g. "mem" | "raw"
    category: str                        # e.g. "procedure-abs"
    data_pack_hash: str
    sessions: list[SessionSpec]
    oracle_text: str | None              # None if benchmark has no gold evidence
    comparable_to_upstream: bool         # False if trimmed or modified
    comparability_notes: list[str]
    metadata: dict                       # Opaque non-secret metadata for grader


class BenchmarkAdapter(ABC):
    name: str                            # e.g. "lme2"
    upstream_license: str

    @abstractmethod
    def build_synthetic_pack(self, out_dir: Path) -> Path:
        """Write a tiny offline synthetic data pack for CI/smoke tests."""

    @abstractmethod
    def validate_data_pack(self, pack_dir: Path) -> None:
        """Raise ValueError if hashes, schema, or assets are invalid."""

    @abstractmethod
    def list_items(self, pack_dir: Path, **filters) -> list[str]:
        """Return available item IDs in deterministic order."""

    @abstractmethod
    def compile_trial(self, pack_dir: Path, item_id: str, variant: str, **opts) -> TrialSpec:
        """Compile one item into a Session DAG. Must NEVER include gold answers."""

    @abstractmethod
    def verify_probe_output(self, artifact_dir: Path, spec: TrialSpec) -> dict:
        """Gold-free validity check (e.g. {'output_valid': 1})."""

    @abstractmethod
    async def grade_probe(self, pack_dir: Path, spec: TrialSpec, artifact_dir: Path, gateway_ctx) -> dict:
        """Host-side scoring. Must distinguish grader_error from genuine 0 scores."""
```

---

## 3. Hard Scientific Rules for New Benchmarks

1. **Gold answers never enter the sandbox:**
   - Provide a static `check_answer_exposure` test confirming the gold answer (and private question metadata like `original_goal`) appears nowhere in compiled instructions or mounts (except where the upstream benchmark itself shows the raw haystack).
2. **Distinguish `raw` ceiling, `none` floor, and `mem` under test:**
   - Every benchmark should define a clear **floor** (`none` on `mem`, where history is removed before probe) and either a **`raw` ceiling** (full history mounted on disk at probe) or an **`oracle` ceiling** (gold evidence placed read-only in `/memlab/memory`).
3. **Never silently score grader failures as `0`:**
   - If an LLM reader or judge call fails, times out, hits `402`, or returns an empty completion (`usage == 0`), return `status = "grader_error"` so the grade is retryable without re-running the expensive trial.
4. **Always ship a synthetic micro pack (`build_synthetic_pack`):**
   - Contributors and CI must be able to run the entire pipeline (`compile → sandbox → Pi → memsys → verify → grade → index`) completely offline in seconds using stand-in models.
5. **Flag every deviation explicitly:**
   - If you trim haystacks, substitute a different reader/judge model, or use an approximate token counter, record it on the trial and grade line so the public UI never mixes incomparable numbers onto the official leaderboard.
6. **Vendor upstream scoring code cleanly:**
   - Keep upstream benchmark code unmodified under `src/membench/benchmarks/<name>/upstream/` (or an explicit pinned dependency) with a `PROVENANCE.md` and `LICENSE`.

---

## 4. Reference Example: `LongMemEval-V2` (`src/membench/benchmarks/lme2/`)

- **Upstream fidelity:** Uses V2's own `validate_public_data`, Codex output validator (`memory_module_output.json`), span/context builder, domain reader prompts, rule-based matchers, and `llm_abstention_checker` / `llm_gotchas_checker` judge prompts.
- **Two variants:**
  - `mem`: haystack trajectories split across read-only study mounts (`session_bytes` budget), removed at probe, canary leak-scanned after every study session.
  - `raw`: trajectories remain mounted at probe, mirroring V2's Codex baseline ceiling.
- **Resumable data packs:** Pre-fetches Hugging Face `xiaowu0162/longmemeval-v2` trajectories and multi-GB screenshot tarballs with HTTP range resume, stall timeouts, and SHA-256 manifests.
- **Categories reported:** `static`, `dynamic`, `procedure`, `gotchas`, `static-abs`, `dynamic-abs`, `procedure-abs`.
- **Configurable probe attempts:** `probe_retries = 1` (fast/cheap) or `3` (paper-faithful to V2's Codex baseline), recorded in metadata.

---

## 5. Step-by-Step Checklist to Add a New Benchmark

1. Create `src/membench/benchmarks/<name>/adapter.py` implementing `BenchmarkAdapter` and register it in `src/membench/benchmarks/__init__.py`.
2. Implement `build_synthetic_pack()` with 2–3 tiny items covering all scoring paths (including abstention/rule/judge branches if applicable).
3. Add unit tests verifying:
   - Data-pack validation passes on valid data and fails on corrupt/missing files.
   - Gold answers do not leak into any compiled session.
   - `verify_probe_output` passes on reference outputs and fails on invalid/missing outputs.
   - `grade_probe` emits `grader_error` on empty/errored model responses instead of `correct: 0`.
4. Add an offline E2E test running `none` and `notes` via the stand-in gateway.
5. Document metrics, comparability rules, and dataset license in `src/membench/benchmarks/<name>/README.md`.
