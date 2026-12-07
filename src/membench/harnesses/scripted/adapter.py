"""ScriptedHarness: minimal stdlib Python agent harness for deterministic offline E2E tests.

Obeys the exact same `HarnessAdapter` contract as `PiHarness`:
- Loads appended system prompt + `AGENTS.md` from `/memlab/memory`
- Calls the gateway `/v1/chat/completions` over HTTP using `agent_token`
- Executes tool calls (`write_file`, `read_file`, `bash`) in a multi-turn loop inside the sandbox
- Never sees `MEMLAB_MODEL_TOKEN` (enforced by lifecycle wrapper)
"""

from __future__ import annotations

import json
import shlex
import sys

from membench.harnesses.base import HarnessAdapter, HarnessSessionContext, register_harness
from membench.sandbox.base import SandboxBackend

_DRIVER_SCRIPT = r'''
import json, os, subprocess, sys, urllib.error, urllib.request
from pathlib import Path

cfg = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
base_url = cfg["gateway_data_url"].rstrip("/")
token = os.environ["MEMBENCH_AGENT_TOKEN"]
model = cfg["model"]
workdir = Path(cfg["workdir"])
memory_dir = Path(cfg["memory_dir"])

sys_parts = []
if cfg.get("append_system_prompt"):
    p = Path(cfg["append_system_prompt"])
    if p.is_file():
        sys_parts.append(p.read_text(encoding="utf-8"))
if cfg.get("agents_md"):
    ap = memory_dir / cfg["agents_md"]
    if ap.is_file():
        txt = ap.read_text(encoding="utf-8").strip()
        if txt:
            sys_parts.append(f"### Memory ({cfg['agents_md']})\n{txt}")

messages = []
if sys_parts:
    messages.append({"role": "system", "content": "\n\n".join(sys_parts)})
messages.append({"role": "user", "content": cfg["instruction_text"]})

tools = [
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Write text content to a path (relative to workdir or absolute under /memlab/memory or /tmp)",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read a text file",
            "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "bash",
            "description": "Run a shell command in workdir",
            "parameters": {"type": "object", "properties": {"cmd": {"type": "string"}}, "required": ["cmd"]},
        },
    },
]

def resolve_path(raw_path: str) -> Path:
    if raw_path.startswith("/memlab/memory/"):
        return memory_dir / raw_path[len("/memlab/memory/"):]
    if raw_path.startswith("/app/"):
        return workdir / raw_path[len("/app/"):]
    if raw_path.startswith("/tmp/") and cfg.get("tmp_dir"):
        return Path(cfg["tmp_dir"]) / raw_path[len("/tmp/"):]
    p = Path(raw_path)
    return p if p.is_absolute() else (workdir / p)

for _turn in range(16):
    body = json.dumps({
        "model": model,
        "messages": messages,
        "tools": tools,
        "stream": False,
        "max_tokens": cfg["max_tokens"],
    }).encode("utf-8")
    req = urllib.request.Request(
        f"{base_url}/v1/chat/completions",
        data=body,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        err_txt = e.read().decode("utf-8", errors="replace")
        sys.stderr.write(f"HTTP {e.code}: {err_txt}\n")
        sys.exit(42 if e.code == 402 else (43 if e.code == 429 else 1))

    msg = data["choices"][0]["message"]
    messages.append(msg)
    tcalls = msg.get("tool_calls") or []
    if not tcalls:
        print(msg.get("content") or "")
        sys.exit(0)

    for tc in tcalls:
        fn = tc["function"]["name"]
        args = json.loads(tc["function"].get("arguments") or "{}")
        if fn == "write_file":
            try:
                target = resolve_path(args["path"])
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(args["content"], encoding="utf-8")
                result = f"wrote {args['path']}"
            except OSError as exc:
                result = f"error writing {args['path']}: {exc}"
        elif fn == "read_file":
            target = resolve_path(args["path"])
            result = target.read_text(encoding="utf-8") if target.is_file() else f"missing: {args['path']}"
        elif fn == "bash":
            r = subprocess.run(["bash", "-c", args["cmd"]], cwd=str(workdir), capture_output=True, text=True)
            result = f"rc={r.returncode}\n{r.stdout}{r.stderr}"
        else:
            result = f"unknown tool {fn}"
        messages.append({"role": "tool", "tool_call_id": tc["id"], "content": result})

sys.exit(0)
'''.strip()


@register_harness
class ScriptedHarness(HarnessAdapter):
    name = "scripted"
    version_pin = "1.0.0"
    required_runtimes = ("python3",)

    def prepare_session(self, sandbox: SandboxBackend, ctx: HarnessSessionContext) -> dict[str, str]:
        sandbox.write_file("/run/membench/scripted-driver.py", _DRIVER_SCRIPT)
        prompt_rel = ctx.memsys_harness_cfg.get("append_system_prompt")
        memsys_base = str(ctx.host_memsys_dir) if ctx.host_memsys_dir is not None else ctx.memsys_dir
        cfg = {
            "gateway_data_url": ctx.gateway_data_url,
            "model": ctx.model,
            "max_tokens": ctx.max_tokens,
            "workdir": str(ctx.host_app_dir) if ctx.host_app_dir is not None else ctx.workdir,
            "memory_dir": str(ctx.host_memory_dir) if ctx.host_memory_dir is not None else ctx.memory_dir,
            "tmp_dir": str(ctx.host_tmp_dir) if ctx.host_tmp_dir is not None else "/tmp",
            "instruction_text": ctx.instruction_text,
            "append_system_prompt": f"{memsys_base}/{prompt_rel}" if prompt_rel else None,
            "agents_md": ctx.memsys_harness_cfg.get("agents_md") or "",
        }
        sandbox.write_file("/run/membench/scripted-cfg.json", json.dumps(cfg, indent=2))
        self._driver_path = (
            str(sandbox.resolve_sandbox_path("/run/membench/scripted-driver.py"))
            if not sandbox.isolated
            else "/run/membench/scripted-driver.py"
        )
        self._cfg_path = (
            str(sandbox.resolve_sandbox_path("/run/membench/scripted-cfg.json"))
            if not sandbox.isolated
            else "/run/membench/scripted-cfg.json"
        )
        return {"MEMBENCH_AGENT_TOKEN": ctx.agent_token}

    def build_command(self, ctx: HarnessSessionContext) -> str:
        py = shlex.quote(sys.executable) if ctx.host_tmp_dir is not None else "python3"
        return f"{py} {shlex.quote(self._driver_path)} {shlex.quote(self._cfg_path)}"
