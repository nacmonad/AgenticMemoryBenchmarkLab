"""Sandbox backend abstractions and factory."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path


class SandboxError(RuntimeError):
    """Raised on sandbox infrastructure failure."""


@dataclass(frozen=True)
class SandboxSpec:
    """Declarative sandbox environment for a single session."""

    session_root: Path  # Under MEMBENCH_HOME/sandboxes/<trial>/<session>/ (NEVER /tmp)
    gateway_tcp_host: str = "127.0.0.1"
    gateway_tcp_port: int = 8787
    sandbox_gateway_port: int = 8787
    ro_mounts: dict[str, Path] = field(default_factory=dict)  # container_path -> host_path (read-only)
    workdir: str = "/app"
    docker_image: str = "membench-pi:1.5.2"
    allow_network: bool = False  # Always False for benchmark isolation; only gateway socket allowed
    extra_env: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class ExecResult:
    exit_code: int
    stdout: str
    stderr: str
    timed_out: bool = False
    duration_ms: int = 0


class SandboxBackend(ABC):
    """Abstract single-session sandbox (fresh filesystem per session, sole persistence in /memlab/memory)."""

    name: str
    isolated: bool = True  # True for Docker/Bubblewrap; False for dev-only SubprocessSandbox

    def __init__(self, spec: SandboxSpec) -> None:
        self.spec = spec
        self.root = Path(spec.session_root).resolve()
        self.app_dir = self.root / "app"
        self.memory_dir = self.root / "memlab" / "memory"
        self.memsys_dir = self.root / "memlab" / "memsys"
        self.memlab_dir = self.root / "memlab"
        self.tmp_dir = self.root / "tmp"
        self.home_dir = self.root / "home"
        self.sock_dir = self.root / "run"

    def _prepare_host_dirs(self) -> None:
        for d in (
            self.app_dir,
            self.memory_dir,
            self.memsys_dir,
            self.tmp_dir,
            self.home_dir,
            self.sock_dir,
        ):
            d.mkdir(parents=True, exist_ok=True)
        (self.root / ".memlab-sandbox").write_text("membench-v2\n", encoding="utf-8")

    @property
    def gateway_url_in_sandbox(self) -> str:
        return f"http://127.0.0.1:{self.spec.sandbox_gateway_port}"

    @abstractmethod
    async def start(self) -> None: ...

    @abstractmethod
    async def exec(
        self,
        command: str,
        *,
        env: dict[str, str] | None = None,
        cwd: str | None = None,
        timeout_sec: float = 600.0,
    ) -> ExecResult: ...

    @abstractmethod
    async def stop(self) -> None: ...

    def resolve_sandbox_path(self, container_path: str) -> Path:
        """Map canonical sandbox paths (/app, /memlab, /tmp, /home) to host paths."""
        p = container_path.lstrip("/")
        if p == "app" or p.startswith("app/"):
            rel = p[4:] if p.startswith("app/") else ""
            return self.app_dir / rel
        if p == "memlab" or p.startswith("memlab/"):
            rel = p[7:] if p.startswith("memlab/") else ""
            return self.memlab_dir / rel
        if p == "tmp" or p.startswith("tmp/"):
            rel = p[4:] if p.startswith("tmp/") else ""
            return self.tmp_dir / rel
        if p == "home" or p.startswith("home/"):
            rel = p[5:] if p.startswith("home/") else ""
            return self.home_dir / rel
        if p == "run/membench" or p.startswith("run/membench/"):
            rel = p[13:] if p.startswith("run/membench/") else ""
            return self.sock_dir / rel
        raise SandboxError(f"unsupported sandbox path mapping: {container_path!r}")

    def write_file(self, container_path: str, content: str | bytes) -> Path:
        target = self.resolve_sandbox_path(container_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            target.write_bytes(content)
        else:
            target.write_text(content, encoding="utf-8")
        return target

    def read_file(self, container_path: str) -> bytes | None:
        target = self.resolve_sandbox_path(container_path)
        return target.read_bytes() if target.is_file() else None
