"""Core data models for trials, sessions, checkpoints, and results."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class SessionSpec:
    """Declarative specification for one session in a multi-session trial."""

    index: int  # 1-based
    kind: str  # "study" | "teach" | "filler" | "probe"
    instruction: str
    images: list[Path] = field(default_factory=list)
    ro_mounts: dict[str, Path] = field(default_factory=dict)  # container_path -> host_path (read-only)
    rw_seed_files: dict[str, str] = field(default_factory=dict)  # relative path in /app -> text content
    rw_seed_dir: Path | None = None  # optional host dir copied into /app before session starts
    canaries: list[tuple[str, str]] = field(default_factory=list)  # (canary_id, literal)
    collect_artifacts: list[str] = field(default_factory=list)  # relative paths under /app to capture
    timeout_sec: float = 900.0


@dataclass(frozen=True)
class TrialSpec:
    """Declarative multi-session trial specification."""

    benchmark: str  # e.g. "lme2" | "sample-scenarios"
    item_id: str  # e.g. "cache-publish" | "0382ed92"
    variant: str = "mem"  # "mem" | "raw"
    category: str = "default"
    sessions: list[SessionSpec] = field(default_factory=list)
    oracle_text: str | None = None
    data_pack_hash: str = ""
    comparable_to_upstream: bool = True
    comparability_notes: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class PhaseTimings:
    start_ms: int = 0
    harness_ms: int = 0
    settle_ms: int = 0
    export_ms: int = 0
    stop_ms: int = 0

    def to_dict(self) -> dict[str, int]:
        return {
            "start_ms": self.start_ms,
            "harness_ms": self.harness_ms,
            "settle_ms": self.settle_ms,
            "export_ms": self.export_ms,
            "stop_ms": self.stop_ms,
        }


@dataclass(frozen=True)
class SessionResult:
    session_index: int
    kind: str
    harness: str
    status: str  # finished | waiting_for_allowance | budget_exceeded | memsys_failure | leak_detected | agent_timeout | infra_failure
    exit_code: int
    input_snapshot_hash: str | None
    output_snapshot_hash: str | None
    memory_export_path: Path | None
    memory_bytes: int
    memory_files: int
    phase_timings: PhaseTimings
    leak_report: dict[str, Any] | None
    artifacts: dict[str, Path]
    gateway_session_id: str | None
    memory_gateway_session_id: str | None
    error_detail: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_index": self.session_index,
            "kind": self.kind,
            "harness": self.harness,
            "status": self.status,
            "exit_code": self.exit_code,
            "input_snapshot_hash": self.input_snapshot_hash,
            "output_snapshot_hash": self.output_snapshot_hash,
            "memory_export_path": str(self.memory_export_path) if self.memory_export_path else None,
            "memory_bytes": self.memory_bytes,
            "memory_files": self.memory_files,
            "phase_timings": self.phase_timings.to_dict(),
            "leak_report": self.leak_report,
            "artifacts": {k: str(v) for k, v in sorted(self.artifacts.items())},
            "gateway_session_id": self.gateway_session_id,
            "memory_gateway_session_id": self.memory_gateway_session_id,
            "error_detail": self.error_detail,
        }


@dataclass(frozen=True)
class TrialResult:
    trial_id: str
    batch_id: str
    benchmark: str
    item_id: str
    variant: str
    condition: str
    memsys_name: str
    memsys_tree_hash: str
    harness: str
    probe_harness: str
    model: str
    status: str
    resume_from_session: int | None
    last_completed_snapshot: str | None
    forked_from_trial: str | None
    forked_from_snapshot: str | None
    sandbox_kind: str
    sandbox_isolated: bool
    sessions: list[SessionResult]
    trial_dir: Path

    def to_dict(self) -> dict[str, Any]:
        return {
            "trial_id": self.trial_id,
            "batch_id": self.batch_id,
            "benchmark": self.benchmark,
            "item_id": self.item_id,
            "variant": self.variant,
            "condition": self.condition,
            "memsys_name": self.memsys_name,
            "memsys_tree_hash": self.memsys_tree_hash,
            "harness": self.harness,
            "probe_harness": self.probe_harness,
            "model": self.model,
            "status": self.status,
            "resume_from_session": self.resume_from_session,
            "last_completed_snapshot": self.last_completed_snapshot,
            "forked_from_trial": self.forked_from_trial,
            "forked_from_snapshot": self.forked_from_snapshot,
            "sandbox_kind": self.sandbox_kind,
            "sandbox_isolated": self.sandbox_isolated,
            "sessions": [s.to_dict() for s in self.sessions],
            "trial_dir": str(self.trial_dir),
        }
