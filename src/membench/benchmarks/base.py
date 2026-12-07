"""Extensible BenchmarkAdapter base contract and registry."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from membench.core.models import TrialSpec


class BenchmarkAdapter(ABC):
    """Base contract for benchmark adapters (LongMemEval-V2 and researcher-contributed tasks)."""

    name: str
    upstream_license: str

    @abstractmethod
    def build_synthetic_pack(self, out_dir: Path) -> Path:
        """Write a small deterministic offline synthetic data pack for CI/smoke tests."""

    @abstractmethod
    def validate_data_pack(self, pack_dir: Path, **opts: Any) -> dict[str, Any]:
        """Validate hashes, schema, and assets of a data pack; raise ValueError on failure."""

    @abstractmethod
    def list_items(self, pack_dir: Path, **filters: Any) -> list[str]:
        """Return item IDs in deterministic order."""

    @abstractmethod
    def compile_trial(self, pack_dir: Path, item_id: str, variant: str = "mem", **opts: Any) -> TrialSpec:
        """Compile one benchmark item into a Session DAG TrialSpec (gold answer strictly excluded)."""

    @abstractmethod
    def verify_probe_output(self, artifact_dir: Path, spec: TrialSpec) -> dict[str, Any]:
        """Gold-free output validity check run after probe exit."""


_BENCHMARKS: dict[str, type[BenchmarkAdapter]] = {}


def register_benchmark(cls: type[BenchmarkAdapter]) -> type[BenchmarkAdapter]:
    _BENCHMARKS[cls.name] = cls
    return cls


def get_benchmark(name: str, **kwargs: Any) -> BenchmarkAdapter:
    if name not in _BENCHMARKS:
        raise KeyError(f"unknown benchmark {name!r} (registered: {sorted(_BENCHMARKS)})")
    return _BENCHMARKS[name](**kwargs)


def list_benchmarks() -> list[str]:
    return sorted(_BENCHMARKS)
