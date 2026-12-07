"""Registered BenchmarkAdapter for LongMemEval-V2 (`lme2`)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from membench.benchmarks.base import BenchmarkAdapter, register_benchmark
from membench.core.models import TrialSpec

from . import upstream
from .compile import DEFAULT_SESSION_BYTES, OUTPUT_FILE, compile_lme2_trial
from .datapack import validate_pack
from .grade import verify_output_file
from .synth import build_synthetic_pack


@register_benchmark
class LongMemEvalV2Adapter(BenchmarkAdapter):
    name = "lme2"
    upstream_license = "Apache-2.0"

    def build_synthetic_pack(self, out_dir: Path) -> Path:
        return build_synthetic_pack(out_dir)

    def validate_data_pack(self, pack_dir: Path, **opts: Any) -> dict[str, Any]:
        tier = str(opts.get("tier", "small"))
        check_screenshots = bool(opts.get("check_screenshots", True))
        return validate_pack(pack_dir, tier=tier, check_screenshots=check_screenshots)

    def list_items(self, pack_dir: Path, **filters: Any) -> list[str]:
        pub = upstream.public_data()
        qs = pub.load_questions(Path(pack_dir).resolve())
        domain = filters.get("domain")
        if domain and domain != "both":
            qs = [q for q in qs if q.get("domain") == domain]
        return [q["id"] for q in qs]

    def compile_trial(self, pack_dir: Path, item_id: str, variant: str = "mem", **opts: Any) -> TrialSpec:
        return compile_lme2_trial(
            pack_dir,
            item_id,
            variant=variant,
            tier=str(opts.get("tier", "small")),
            session_bytes=int(opts.get("session_bytes", DEFAULT_SESSION_BYTES)),
            trajectories_per_session=opts.get("trajectories_per_session"),
        )

    def verify_probe_output(self, artifact_dir: Path, spec: TrialSpec) -> dict[str, Any]:
        return verify_output_file(Path(artifact_dir) / OUTPUT_FILE)
