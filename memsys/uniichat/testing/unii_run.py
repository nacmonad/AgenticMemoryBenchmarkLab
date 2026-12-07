"""Run the UniiChat memory host (and optionally real Pi) outside a sandbox, for tests.
Import with memsys/uniichat/testing on sys.path (the tests do).

    with running_lab(tmp / "record", script) as lab:
        unii = UniiRun(tmp, lab)          # registers the memory's gateway token
        unii.lifecycle("start")
        unii.api("turn", text="...")
        unii.pi("the instruction")        # one Pi session with the extension
        unii.lifecycle("settle"); unii.lifecycle("export"); unii.lifecycle("stop")

Paths and the environment are those of the memsys contract (docs/contracts.md §6.4),
with /memlab replaced by a temporary folder; HOME is an empty folder, so a test can
check that nothing is written outside the memory folder.
"""
from __future__ import annotations

import json
import os
import subprocess
import tomllib
from pathlib import Path

import httpx

from unii_standins import compaction_input

from memlab.gateway.client import model_policy
from memlab.gateway.servers import STANDIN_MODEL

MEMSYS = Path(__file__).resolve().parents[1]
REPO = MEMSYS.parents[1]
BUN = Path(os.environ.get("MEMLAB_BUN_BIN", REPO / "tools" / "bun" / "bin" / "bun"))
PI = Path(os.environ.get("MEMLAB_PI_BIN", REPO / "tools" / "pi" / "bin" / "pi"))


class UniiRun:
    def __init__(self, root: Path, lab, params: dict | None = None):
        self.root = root
        self.lab = lab
        self.memlab = root / "memlab"
        self.memory = self.memlab / "memory"
        self.export_file = self.memlab / "memory-export.txt"
        self.socket = root / "unii.sock"
        self.log = root / "logs" / "uniichat-host.log"
        self.home = root / "home"
        for folder in (self.memory, self.home):
            folder.mkdir(parents=True, exist_ok=True)
        self.token = lab.register(labels={"component": "memory"}, policy=model_policy(STANDIN_MODEL))
        # not inherited from the caller: the manifest's commands must set what Bun needs
        # (e.g. no transpiler cache under HOME) for the HOME check to mean anything
        inherited = {k: v for k, v in os.environ.items() if not k.startswith("BUN_")}
        self.env = {
            **inherited,
            "PATH": f"{BUN.parent}:{inherited.get('PATH', '')}",
            "HOME": str(self.home),
            "MEMLAB_MEMORY_DIR": str(self.memory),
            "MEMLAB_MEMSYS_DIR": str(MEMSYS),
            "MEMLAB_MEMSYS_PARAMS": json.dumps(params or {}),
            "MEMLAB_MODEL_BASE_URL": lab.data_url + "/v1",
            "MEMLAB_MODEL": STANDIN_MODEL,
            "MEMLAB_MODEL_TOKEN": self.token,
            "MEMLAB_UNII_SOCKET": str(self.socket),
            "MEMLAB_UNII_LOG": str(self.log),
        }

    def lifecycle(self, phase: str, check: bool = True) -> subprocess.CompletedProcess:
        """One [lifecycle] command of memsys.toml, run as the session script runs it (bash -c,
        in the system's folder; bun on PATH)."""
        command = tomllib.loads((MEMSYS / "memsys.toml").read_text())["lifecycle"][phase]
        r = subprocess.run(["bash", "-c", command], cwd=MEMSYS, env=self.env,
                           capture_output=True, text=True, timeout=120)
        if check and r.returncode != 0:
            raise AssertionError(f"--{phase} exited {r.returncode}: {r.stderr}\nhost log:\n{self.host_log()}")
        return r

    def api(self, what: str, **body) -> dict:
        transport = httpx.HTTPTransport(uds=str(self.socket))
        with httpx.Client(transport=transport, timeout=120) as client:
            return client.post(f"http://unii/{what}", json=body).json()

    def host_log(self) -> str:
        return self.log.read_text() if self.log.exists() else "(no host log)"

    def pi(self, instruction: str, work: Path | None = None) -> subprocess.CompletedProcess:
        """One Pi session (--print, JSON events) with the UniiChat extension and prompt,
        on its own agent token. Fails, never skips, if Pi cannot load extensions."""
        agent_dir, work = self.root / "pi-agent", work or self.root / "work"
        agent_dir.mkdir(exist_ok=True)
        work.mkdir(exist_ok=True)
        token = self.lab.register(labels={"component": "agent"}, policy=model_policy(STANDIN_MODEL))
        (agent_dir / "models.json").write_text(json.dumps({"providers": {"memlab": {
            "baseUrl": self.lab.data_url + "/v1", "api": "openai-completions", "apiKey": "$MEMLAB_AGENT_TOKEN",
            "authHeader": True, "models": [{"id": STANDIN_MODEL}]}}}))
        (agent_dir / "settings.json").write_text(json.dumps({"compaction": {"enabled": False}}))
        env = {**self.env, "PI_CODING_AGENT_DIR": str(agent_dir), "MEMLAB_AGENT_TOKEN": token,
               "PI_OFFLINE": "1", "PI_SKIP_VERSION_CHECK": "1", "PI_TELEMETRY": "0"}
        r = subprocess.run([str(PI), "--print", "--mode", "json", "--no-session", "--no-extensions",
                            "-e", str(MEMSYS / "pi" / "extension.ts"),
                            "--append-system-prompt", str(MEMSYS / "pi" / "prompt.md"),
                            "--provider", "memlab", "--model", STANDIN_MODEL, "--", instruction],
                           cwd=work, env=env, capture_output=True, text=True, timeout=300)
        if "Cannot find module 'jiti'" in r.stderr + r.stdout:
            raise AssertionError(f"Pi at {PI} cannot load extensions (no jiti): run sh tools/install-pi.sh")
        if r.returncode != 0:
            raise AssertionError(f"pi exited {r.returncode}: {r.stderr[-3000:]}\nhost log:\n{self.host_log()}")
        return r


def compaction_requests(lab) -> list[dict]:
    return [r.body for r in lab.standin.received if compaction_input(r.body) is not None]


def agent_requests(lab) -> list[dict]:
    return [r.body for r in lab.standin.received if compaction_input(r.body) is None]


def gateway_log(lab) -> list[dict]:
    path = lab.record_dir / "gateway" / "requests.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
