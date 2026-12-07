"""PiHarness: reference HarnessAdapter for the Pi coding agent (pinned 1.5.2)."""

from __future__ import annotations

import json
import re
import shlex

from membench.harnesses.base import HarnessAdapter, HarnessSessionContext, register_harness
from membench.sandbox.base import SandboxBackend

PI_CONFIG_DIR = "/tmp/membench-pi-agent"
PROVIDER = "membench-gateway"
TOKEN_ENV = "MEMBENCH_GATEWAY_API_KEY"

PI_SETTINGS = {
    "compaction": {"enabled": False},
    "cacheWarming": "off",
    "enableInstallTelemetry": False,
    "defaultProjectTrust": "never",
    "retry": {"enabled": True, "maxRetries": 3, "baseDelayMs": 2000, "provider": {"maxRetries": 0}},
}

PI_STATIC_ENV = {
    "PI_OFFLINE": "1",
    "PI_SKIP_VERSION_CHECK": "1",
    "PI_TELEMETRY": "0",
    "JITI_FS_CACHE": "false",
}

PI_FLAGS = "--no-extensions --no-skills --no-prompt-templates --no-themes --no-approve"
_EXT_FAIL_RE = re.compile(r'(Extension error \(|Failed to load extension ")/memlab/memsys/')


@register_harness
class PiHarness(HarnessAdapter):
    name = "pi"
    version_pin = "1.5.2"
    required_runtimes = ("node>=22.19",)

    def __init__(self, *, pi_bin: str = "pi") -> None:
        self.pi_bin = pi_bin

    def prepare_session(self, sandbox: SandboxBackend, ctx: HarnessSessionContext) -> dict[str, str]:
        cfg_dir = PI_CONFIG_DIR
        sandbox.write_file(f"{cfg_dir}/settings.json", json.dumps(PI_SETTINGS, indent=2))

        models_cfg = {
            "providers": {
                PROVIDER: {
                    "baseUrl": f"{ctx.gateway_data_url.rstrip('/')}/v1",
                    "api": "openai-completions",
                    "apiKey": TOKEN_ENV,
                    "models": [
                        {
                            "id": ctx.model,
                            "name": ctx.model,
                            "reasoning": False,
                            "input": ["text", "image"],
                            "cost": {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0},
                            "contextWindow": ctx.context_window,
                            "maxTokens": ctx.max_tokens,
                        }
                    ],
                }
            }
        }
        sandbox.write_file(f"{cfg_dir}/models.json", json.dumps(models_cfg, indent=2))

        # Wire AGENTS.md if memsys declares one (points directly to /memlab/memory/<agents_md>)
        agents_md_name = str(ctx.memsys_harness_cfg.get("agents_md") or "").strip()
        if agents_md_name:
            host_agents = sandbox.resolve_sandbox_path(f"{cfg_dir}/AGENTS.md")
            host_agents.parent.mkdir(parents=True, exist_ok=True)
            if host_agents.exists() or host_agents.is_symlink():
                host_agents.unlink()
            # Ensure target exists inside /memlab/memory so Pi loads it cleanly
            host_mem_target = sandbox.resolve_sandbox_path(f"/memlab/memory/{agents_md_name}")
            host_mem_target.parent.mkdir(parents=True, exist_ok=True)
            if not host_mem_target.exists():
                host_mem_target.write_text("", encoding="utf-8")
            target_str = (
                str(host_mem_target) if not sandbox.isolated else f"{ctx.memory_dir}/{agents_md_name}"
            )
            host_agents.symlink_to(target_str)

        # Write session prompt under /run/membench so /tmp stays clean for leak scanning
        sandbox.write_file("/run/membench/instruction.md", ctx.instruction_text)
        self._instr_path = (
            str(sandbox.resolve_sandbox_path("/run/membench/instruction.md"))
            if not sandbox.isolated
            else "/run/membench/instruction.md"
        )

        env = dict(PI_STATIC_ENV)
        env["PI_CODING_AGENT_DIR"] = (
            str(sandbox.resolve_sandbox_path(cfg_dir)) if not sandbox.isolated else cfg_dir
        )
        env[TOKEN_ENV] = ctx.agent_token
        return env

    def build_command(self, ctx: HarnessSessionContext) -> str:
        parts = [
            shlex.quote(self.pi_bin),
            PI_FLAGS,
            "--provider",
            shlex.quote(PROVIDER),
            "--model",
            shlex.quote(ctx.model),
        ]
        for ext in ctx.memsys_harness_cfg.get("extensions") or []:
            parts.extend(["-e", shlex.quote(f"{ctx.memsys_dir}/{ext}")])

        prompt_rel = ctx.memsys_harness_cfg.get("append_system_prompt")
        if prompt_rel:
            parts.extend(["--append-system-prompt", shlex.quote(f"{ctx.memsys_dir}/{prompt_rel}")])

        instr_path = getattr(self, "_instr_path", "/run/membench/instruction.md")
        parts.extend(["-p", f'"$(cat {shlex.quote(instr_path)})"'])
        return " ".join(parts)

    def detect_extension_failure(self, stdout: str, stderr: str) -> str | None:
        combined = f"{stdout}\n{stderr}"
        m = _EXT_FAIL_RE.search(combined)
        if m:
            return f"Pi extension load/runtime error detected: {m.group(0)}"
        return None
