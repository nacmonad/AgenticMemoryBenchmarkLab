"""Extensible HarnessAdapter base contract and registry."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from membench.sandbox.base import SandboxBackend


@dataclass(frozen=True)
class HarnessSessionContext:
    session_index: int
    instruction_text: str
    instruction_images: list[Path] = field(default_factory=list)
    workdir: str = "/app"
    memory_dir: str = "/memlab/memory"
    memsys_dir: str = "/memlab/memsys/none"
    memsys_harness_cfg: dict[str, Any] = field(default_factory=dict)
    gateway_data_url: str = "http://127.0.0.1:8787"
    agent_token: str = ""
    model: str = ""
    context_window: int = 128000
    max_tokens: int = 16384
    # Sandbox path prefix overrides (used only by non-isolated SubprocessSandbox)
    host_app_dir: Path | None = None
    host_memory_dir: Path | None = None
    host_memsys_dir: Path | None = None
    host_tmp_dir: Path | None = None


class HarnessAdapter(ABC):
    """Base contract for agent harnesses (Pi, Claude Code, OpenCode, OpenClaw, Scripted)."""

    name: str
    version_pin: str
    required_runtimes: tuple[str, ...] = ()

    @abstractmethod
    def prepare_session(self, sandbox: SandboxBackend, ctx: HarnessSessionContext) -> dict[str, str]:
        """Write fresh per-session harness config into sandbox and return harness-only env vars."""

    @abstractmethod
    def build_command(self, ctx: HarnessSessionContext) -> str:
        """Return the shell command that executes one non-interactive session."""

    def detect_extension_failure(self, stdout: str, stderr: str) -> str | None:
        """Return an error string if a memsys extension/hook failed to load."""
        return None


_REGISTRY: dict[str, type[HarnessAdapter]] = {}


def register_harness(cls: type[HarnessAdapter]) -> type[HarnessAdapter]:
    _REGISTRY[cls.name] = cls
    return cls


def get_harness(name: str, **kwargs: Any) -> HarnessAdapter:
    if name not in _REGISTRY:
        raise KeyError(f"unknown harness {name!r} (registered: {sorted(_REGISTRY)})")
    return _REGISTRY[name](**kwargs)


def list_harnesses() -> list[str]:
    return sorted(_REGISTRY)
