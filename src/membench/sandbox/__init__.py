"""Sandbox backends (Docker, Bubblewrap, and dev Subprocess) + canary leak scanner."""

from __future__ import annotations

from .base import ExecResult, SandboxBackend, SandboxError, SandboxSpec
from .bwrap import BubblewrapSandbox, is_bwrap_available
from .docker import DockerSandbox, build_sandbox_image, is_docker_available
from .leakscan import LeakHit, LeakReport, scan_sandbox_for_leaks
from .local import SubprocessSandbox


def create_sandbox(kind: str, spec: SandboxSpec) -> SandboxBackend:
    if kind == "docker":
        return DockerSandbox(spec)
    if kind == "bwrap":
        return BubblewrapSandbox(spec)
    if kind == "subprocess":
        return SubprocessSandbox(spec)
    raise SandboxError(f"unknown sandbox backend {kind!r} (expected 'docker', 'bwrap', or 'subprocess')")


__all__ = [
    "BubblewrapSandbox",
    "DockerSandbox",
    "ExecResult",
    "LeakHit",
    "LeakReport",
    "SandboxBackend",
    "SandboxError",
    "SandboxSpec",
    "SubprocessSandbox",
    "build_sandbox_image",
    "create_sandbox",
    "is_bwrap_available",
    "is_docker_available",
    "scan_sandbox_for_leaks",
]
