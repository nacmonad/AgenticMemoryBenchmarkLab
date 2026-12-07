"""Session lifecycle script builder: `start -> harness -> settle -> export -> stop`.

Enforces:
- `LIFECYCLE_ONLY_ENV` (`MEMLAB_MODEL_BASE_URL`, `MEMLAB_MODEL`, `MEMLAB_MODEL_TOKEN`) is
  exposed ONLY to lifecycle phases and explicitly unset before the agent harness starts.
- Per-phase wall-clock timings recorded to `/memlab/memsys-timings.json`.
- Any failing lifecycle phase writes `/memlab/memsys-status.json` so failures never hide as 0 scores.
- Default memory text export written to `/memlab/memory-export.txt` if `export` hook is omitted.
"""

from __future__ import annotations

import json
import shlex
from pathlib import Path
from typing import Any

from .manifest import MemorySystem

MEMORY_DIR = "/memlab/memory"
MEMSYS_SANDBOX_ROOT = "/memlab/memsys"
EXPORT_FILE = "/memlab/memory-export.txt"
STATUS_FILE = "/memlab/memsys-status.json"
TIMINGS_FILE = "/memlab/memsys-timings.json"

LIFECYCLE_ONLY_ENV = frozenset(
    {
        "MEMLAB_MODEL_BASE_URL",
        "MEMLAB_MODEL",
        "MEMLAB_MODEL_TOKEN",
    }
)


def build_session_env(
    *,
    memsys: MemorySystem,
    session_index: int,
    memory_dir: str = MEMORY_DIR,
    memsys_dir: str | None = None,
    model_base_url: str | None = None,
    model: str | None = None,
    memory_token: str | None = None,
) -> dict[str, str]:
    env = {
        "MEMLAB_MEMORY_DIR": memory_dir,
        "MEMLAB_MEMSYS_DIR": memsys_dir or f"{MEMSYS_SANDBOX_ROOT}/{memsys.name}",
        "MEMLAB_MEMSYS_PARAMS": json.dumps(memsys.params, sort_keys=True),
        "MEMLAB_SESSION": str(session_index),
    }
    if memsys.manifest.calls_model and model_base_url and model and memory_token:
        env["MEMLAB_MODEL_BASE_URL"] = model_base_url
        env["MEMLAB_MODEL"] = model
        env["MEMLAB_MODEL_TOKEN"] = memory_token
    return env


def build_session_script(
    *,
    memsys: MemorySystem,
    harness_cmd: str,
    harness_env: dict[str, str],
    workdir: str = "/app",
    memory_dir: str = MEMORY_DIR,
    memsys_dir: str | None = None,
    export_file: str = EXPORT_FILE,
    status_file: str = STATUS_FILE,
    timings_file: str = TIMINGS_FILE,
) -> str:
    """Compose one supervised bash script wrapping the harness inside memsys lifecycle hooks."""
    lc = memsys.manifest.lifecycle
    timeout_sec = int(memsys.params.get("settle_timeout_sec", 600))
    ms_dir = memsys_dir or f"{MEMSYS_SANDBOX_ROOT}/{memsys.name}"

    unset_lifecycle = " ".join(sorted(LIFECYCLE_ONLY_ENV))
    harness_exports = "\n".join(f"  export {k}={shlex.quote(v)}" for k, v in sorted(harness_env.items()))

    lines = [
        "set -uo pipefail",
        f"MEMLAB_STATUS_FILE={shlex.quote(status_file)}",
        f"MEMLAB_TIMINGS_FILE={shlex.quote(timings_file)}",
        f"MEMLAB_EXPORT_FILE={shlex.quote(export_file)}",
        f"MEMLAB_MEMSYS_DIR={shlex.quote(ms_dir)}",
        f"MEMLAB_MEMORY_DIR={shlex.quote(memory_dir)}",
        f"MEMLAB_WORKDIR={shlex.quote(workdir)}",
        'rm -f "$MEMLAB_STATUS_FILE" "$MEMLAB_TIMINGS_FILE"',
        "START_MS=0; HARNESS_MS=0; SETTLE_MS=0; EXPORT_MS=0; STOP_MS=0",
        "HARNESS_RC=0",
        "now_ms() { python3 -c 'import time; print(int(time.time()*1000))'; }",
        "write_status() {",
        "  python3 - \"$1\" \"$2\" \"$3\" \"$MEMLAB_STATUS_FILE\" <<'PY'",
        "import json, sys",
        "phase, rc, errfile, out = sys.argv[1:5]",
        "tail = ''",
        "try:",
        "    tail = open(errfile, encoding='utf-8', errors='replace').read()[-2000:]",
        "except OSError:",
        "    pass",
        "open(out, 'w', encoding='utf-8').write(json.dumps({'phase': phase, 'exit': int(rc), 'stderr_tail': tail}))",
        "PY",
        "}",
        "write_timings() {",
        "  python3 - \"$START_MS\" \"$HARNESS_MS\" \"$SETTLE_MS\" \"$EXPORT_MS\" \"$STOP_MS\" \"$MEMLAB_TIMINGS_FILE\" <<'PY'",
        "import json, sys",
        "s, h, se, ex, st, out = sys.argv[1:7]",
        "open(out, 'w', encoding='utf-8').write(json.dumps({'start_ms': int(s), 'harness_ms': int(h), 'settle_ms': int(se), 'export_ms': int(ex), 'stop_ms': int(st)}))",
        "PY",
        "}",
        "run_phase() {",
        '  local phase="$1"; shift',
        '  local cmd="$1"',
        '  local errf="/tmp/.memlab-${phase}.err"',
        '  local t0=$(now_ms)',
        f'  (cd "$MEMLAB_MEMSYS_DIR" && timeout {timeout_sec} bash -c "$cmd") 2> >(tee "$errf" >&2)',
        "  local rc=$?",
        '  local dt=$(( $(now_ms) - t0 ))',
        '  case "$phase" in',
        "    start) START_MS=$dt ;;",
        "    settle) SETTLE_MS=$dt ;;",
        "    export) EXPORT_MS=$dt ;;",
        "    stop) STOP_MS=$dt ;;",
        "  esac",
        "  if [ $rc -ne 0 ]; then",
        '    write_status "$phase" "$rc" "$errf"',
        "    write_timings",
        "    return $rc",
        "  fi",
        "  return 0",
        "}",
    ]

    if lc.start:
        lines.append(f"run_phase start {shlex.quote(lc.start)} || exit $?")

    # Harness executes in a subshell with LIFECYCLE_ONLY_ENV explicitly unset
    lines.extend(
        [
            "H_T0=$(now_ms)",
            "(",
            f"  unset {unset_lifecycle}",
            harness_exports,
            '  cd "$MEMLAB_WORKDIR"',
            f"  {harness_cmd}",
            ")",
            "HARNESS_RC=$?",
            "HARNESS_MS=$(( $(now_ms) - H_T0 ))",
        ]
    )

    if lc.settle:
        lines.append(f"run_phase settle {shlex.quote(lc.settle)} || {{ write_timings; exit $?; }}")

    if lc.export:
        lines.append(f"run_phase export {shlex.quote(lc.export)} || {{ write_timings; exit $?; }}")
    else:
        lines.extend(
            [
                "EX_T0=$(now_ms)",
                'python3 - "$MEMLAB_MEMORY_DIR" "$MEMLAB_EXPORT_FILE" <<\'PY\'',
                "import os, sys",
                "from pathlib import Path",
                "mem = Path(sys.argv[1])",
                "out = Path(sys.argv[2])",
                "parts = []",
                "if mem.is_dir():",
                "    for dp, dns, fns in os.walk(mem):",
                "        dns.sort()",
                "        for fn in sorted(fns):",
                "            p = Path(dp) / fn",
                "            if not p.is_file(): continue",
                "            rel = p.relative_to(mem).as_posix()",
                "            txt = p.read_bytes().decode('utf-8', errors='replace')",
                "            parts.append(f'=== {rel} ===\\n{txt.rstrip()}\\n')",
                "out.parent.mkdir(parents=True, exist_ok=True)",
                "out.write_text('\\n'.join(parts), encoding='utf-8')",
                "PY",
                "EXPORT_MS=$(( $(now_ms) - EX_T0 ))",
            ]
        )

    if lc.stop:
        lines.append(f"run_phase stop {shlex.quote(lc.stop)} || {{ write_timings; exit $?; }}")

    lines.extend(["write_timings", "exit $HARNESS_RC"])
    return "\n".join(lines) + "\n"


def read_json_if_exists(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
        return obj if isinstance(obj, dict) else None
    except ValueError:
        return None
