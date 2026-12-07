# Contributing a Harness (`HarnessAdapter`)

**Pi** is the reference harness in `membench`, but the platform is explicitly designed to run any coding-agent harness (Claude Code, OpenCode, Codex CLI, OpenClaw, Hermes, or custom agents) against the same benchmarks and memory systems.

Because harnesses are decoupled from memory systems and benchmarks, adding a harness never requires editing the gateway, sandbox, scheduler, or benchmark adapters.

---

## 1. What a Harness Adapter Owns

A harness adapter lives under `src/membench/harnesses/<name>/` and translates between the session runner and a specific agent binary inside the sandbox:

1. **Fresh per-session config:** Rebuilds the harness's config/settings directory before every session so no harness-internal state leaks between sessions (disabling built-in compaction, auto-memory, telemetry, version checks, and unrelated extensions/skills).
2. **Gateway wiring:** Points the harness's OpenAI-compatible (or provider-compatible) endpoint at `ctx.gateway_data_url` with `ctx.agent_token` as its API key, and pins `ctx.model`, `ctx.context_window`, and `ctx.max_tokens`.
3. **Memory-system attachment:** Reads the `[harness.<name>]` section of the active `memsys.toml` (and optional prompt block / `AGENTS.md` / extensions / MCP config) and wires them into the harness invocation.
4. **Command generation:** Returns the exact shell command for the harness step, which the session runner wraps inside the memory system's lifecycle (`start → harness → settle → export → stop`).
5. **Exit & failure parsing:** Distinguishes clean exit, harness/extension errors, model-provider errors, and `402` allowance stops (remember: many harnesses exit `0` even when the LLM returned an error — the runner cross-checks the gateway log!).

---

## 2. The `HarnessAdapter` Interface

```python
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class HarnessSessionContext:
    session_index: int              # 1-based session number
    instruction_text: str           # User prompt for this session
    instruction_images: list[Path]  # Paths inside sandbox (if multimodal)
    workdir: Path                   # /app inside sandbox
    memory_dir: Path                # /memlab/memory (sole persistent channel)
    memsys_dir: Path                # /memlab/memsys/<name> (read-only/fresh each session)
    memsys_harness_cfg: dict        # Parsed [harness.<name>] table from memsys.toml
    gateway_data_url: str           # e.g. http://127.0.0.1:8787 (sandbox-local forwarder)
    agent_token: str                # Ephemeral gateway session token (component="agent")
    model: str                      # Pinned model ID
    context_window: int
    max_tokens: int


class HarnessAdapter(ABC):
    name: str                       # e.g. "pi", "claude-code", "opencode", "openclaw"
    version_pin: str                # Exact pinned CLI version, e.g. "1.5.2"
    required_runtimes: tuple[str, ...]  # e.g. ("node>=22.19",)

    @abstractmethod
    def prepare_session(self, sandbox, ctx: HarnessSessionContext) -> dict[str, str]:
        """Write fresh config files inside the sandbox and return harness-only env vars."""

    @abstractmethod
    def build_command(self, ctx: HarnessSessionContext) -> str:
        """Return the shell command that runs one non-interactive session."""

    def detect_extension_failure(self, stdout: str, stderr: str) -> str | None:
        """Return an error reason if a memsys extension/hook failed to load."""
        return None
```

---

## 3. Hard Rules Every Harness Must Obey

To keep results scientifically valid and comparable across harnesses:

1. **No cross-session state outside `/memlab/memory`:**
   - Disable built-in session resumption, persistent caches (e.g. `JITI_FS_CACHE=false` for Pi), auto-memory directories (e.g. `~/.claude/projects/*/memory` for Claude Code), and update checks.
   - Write ephemeral harness config into a per-session scratch folder (e.g. `/tmp/membench-harness-cfg/`) that is wiped before the next session.
2. **Disable built-in compaction (unless explicitly being benchmarked as a memory system):**
   - Built-in context compaction silently transforms memory behavior and confounds the memory system under test.
3. **Never leak `MEMLAB_MODEL_TOKEN`:**
   - The runner deliberately withholds the memory system's model token (`component="memory"`) from the harness process environment. Do not attempt to read or forward it.
4. **Streaming usage must be enabled:**
   - If the harness streams chat completions, ensure `stream_options: { include_usage: true }` is sent so the gateway's budget and ledger count real tokens.
5. **Prompt-block compatibility (important for SoulVault `soul-log`):**
   - Every harness adapter **must** support injecting an appended system prompt / `AGENTS.md` / `CLAUDE.md` block from `memsys.toml`. This guarantees that prompt-block memory systems (like `notes` and SoulVault's `soul-log`) work identically across every harness and can be tested in **cross-harness transfer trials** (Study in Harness A → Probe in Harness B).

---

## 4. Reference Example: `PiHarness` (`src/membench/harnesses/pi/`)

- **Pinned binary:** Pi `1.5.2` bundled inside the Docker image with Node ≥ 22.19 (never resolving host `nvm` Node).
- **Config rebuilt per session:** `/tmp/membench-pi-agent/{settings.json,models.json}` with:
  - `compaction.enabled = false`, `cacheWarming = "off"`, `enableInstallTelemetry = false`, `defaultProjectTrust = "never"`.
  - Env: `PI_OFFLINE=1`, `PI_SKIP_VERSION_CHECK=1`, `PI_TELEMETRY=0`, `JITI_FS_CACHE=false`.
  - Flags: `--no-extensions --no-skills --no-prompt-templates --no-themes --no-approve`, adding `-e <ext>` only for extensions listed in `[harness.pi].extensions`.
- **Attachment mapping:**
  - `[harness.pi].extensions` → `-e /memlab/memsys/<name>/<path>`
  - `[harness.pi].append_system_prompt` → `--append-system-prompt`
  - `[harness.pi].agents_md` → symlinked/copied as Pi's global `AGENTS.md` pointing into `/memlab/memory/<file>`

---

## 5. Step-by-Step Checklist to Add a New Harness

1. Create `src/membench/harnesses/<name>/adapter.py` implementing `HarnessAdapter` and register it in `src/membench/harnesses/__init__.py`.
2. Add a pinned install script or Dockerfile layer in `src/membench/sandbox/docker/` (pin exact version + SHA-256 or npm/pip lockfile).
3. Add a `[harness.<name>]` section to `memsys/none/memsys.toml` and `memsys/notes/memsys.toml` so floor and baseline notes work immediately.
4. Add two tests under `tests/`:
   - **Unit test:** verifies config generation, gateway URL/token injection, compaction-off, and command flags.
   - **Offline E2E smoke test:** runs one synthetic LongMemEval-V2 `mem` trial (`none` and `notes`) through the stand-in gateway inside `BubblewrapSandbox` or `DockerSandbox`, verifying `0` leak hits and valid `memory_module_output.json`.
5. Document any harness-specific caveats (e.g., API dialect differences if Anthropic Messages API needs a gateway translator route) in a short `src/membench/harnesses/<name>/README.md`.
