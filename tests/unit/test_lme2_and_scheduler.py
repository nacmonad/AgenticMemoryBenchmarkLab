"""Unit tests for LongMemEval-V2 data packs, RO-mount compiler, cost estimator, and interleaving."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from membench.benchmarks import get_benchmark, list_benchmarks
from membench.benchmarks.lme2 import (
    build_subset_pack,
    build_synthetic_pack,
    compile_lme2_trial,
    validate_pack,
)
from membench.gateway.config import ModelPrice, PriceSheet
from membench.scheduler import CostEstimator, build_interleaved_cells, load_batch_config


def test_lme2_synthetic_pack_validates_and_detects_tampering(tmp_path: Path) -> None:
    assert "lme2" in list_benchmarks()
    pack = build_synthetic_pack(tmp_path / "synth")
    summary = validate_pack(pack, tier="small", check_screenshots=True)
    assert summary["questions"] == 3
    assert summary["trajectories"] == 4

    # Corrupting any file must fail SHA-256 verification
    q_file = pack / "questions.jsonl"
    q_file.write_text(q_file.read_text(encoding="utf-8") + " ", encoding="utf-8")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        validate_pack(pack, tier="small")


def test_lme2_subset_pack_marks_trimmed_honestly(tmp_path: Path) -> None:
    full = build_synthetic_pack(tmp_path / "full")
    sub = build_subset_pack(
        data_root=full,
        out_dir=tmp_path / "sub",
        tier="small",
        questions_count=2,
        max_trajectories=1,  # each synth question has 2 -> triggers trimmed=True
        seed=0,
    )
    manifest = json.loads((sub / "membench-pack.json").read_text(encoding="utf-8"))
    assert manifest["any_trimmed"] is True
    assert len(manifest["questions"]) == 2
    assert all(q["trimmed"] is True and len(q["dropped"]) == 1 for q in manifest["questions"])
    validate_pack(sub, tier="small", check_screenshots=True)


def test_lme2_compile_ro_mounts_mem_vs_raw_and_no_answer_leak(tmp_path: Path) -> None:
    pack = build_synthetic_pack(tmp_path / "synth")
    bench = get_benchmark("lme2")
    assert len(bench.list_items(pack)) == 3

    # mem variant: trajectories mounted in study session(s), ABSENT at probe, canaries attached
    mem_spec = compile_lme2_trial(pack, "synth-web-static", variant="mem", trajectories_per_session=1)
    assert len(mem_spec.sessions) == 3  # 2 study sessions + 1 probe
    assert mem_spec.sessions[0].kind == "study"
    assert "/app/trajectories/synth-traj-web-1" in mem_spec.sessions[0].ro_mounts
    assert len(mem_spec.sessions[0].canaries) >= 2
    probe = mem_spec.sessions[-1]
    assert probe.kind == "probe"
    assert not any(k.startswith("/app/trajectories") for k in probe.ro_mounts)
    assert "/app/question_image.png" in probe.ro_mounts
    q_json = json.loads(probe.rw_seed_files["question.json"])
    assert "answer" not in q_json and "eval_function" not in q_json

    # raw variant: trajectories mounted directly at probe (no study sessions)
    raw_spec = compile_lme2_trial(pack, "synth-web-static", variant="raw")
    assert len(raw_spec.sessions) == 1
    assert raw_spec.sessions[0].kind == "probe"
    assert "/app/trajectories/synth-traj-web-1" in raw_spec.sessions[0].ro_mounts
    assert "/app/trajectories/synth-traj-web-2" in raw_spec.sessions[0].ro_mounts


def test_interleaved_cell_ordering_and_cost_estimator(tmp_path: Path) -> None:
    cells = build_interleaved_cells(
        items=["q1", "q2"],
        variant="mem",
        conditions=[("none", "none"), ("notes", "notes"), ("uniichat", "uniichat")],
        attempts=2,
    )
    # Must advance conditions together per item before moving to next item/attempt
    assert [c.cell_id for c in cells[:6]] == [
        "q1__mem__none__a1",
        "q1__mem__notes__a1",
        "q1__mem__uniichat__a1",
        "q2__mem__none__a1",
        "q2__mem__notes__a1",
        "q2__mem__uniichat__a1",
    ]

    pack = build_synthetic_pack(tmp_path / "synth")
    spec = compile_lme2_trial(pack, "synth-web-static", variant="mem", trajectories_per_session=1)
    sheet = PriceSheet(version="v1", models={"m": ModelPrice(input_per_m=0.10, output_per_m=0.40)})
    est = CostEstimator(price_sheet=sheet)
    c_none = est.estimate_trial_cost(spec=spec, memsys_name="none", model="m")
    c_uni = est.estimate_trial_cost(spec=spec, memsys_name="uniichat", model="m")
    assert c_uni > c_none > 0

    est.record_observed_cost("synth-web-static", "notes", "m", 0.12)
    # Resuming at session 3 of 3 estimates ~1/3 of historical cost * safety_factor
    c_rem = est.estimate_trial_cost(spec=spec, memsys_name="notes", model="m", start_from_session=3)
    assert c_rem == pytest.approx(0.12 * (1 / 3) * 1.15, rel=1e-3)


def test_load_example_lme2_batch_config() -> None:
    cfg = load_batch_config(Path(__file__).resolve().parents[2] / "configs" / "lme2-venice.example.toml")
    assert cfg.benchmark == "lme2"
    assert cfg.conditions == ["none", "notes", "uniichat"]
    assert cfg.per_question_max_cost_usd == 0.50
