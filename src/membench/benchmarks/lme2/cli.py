"""CLI subcommands for `membench lme2`."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path

from membench.gateway.client import GatewayControlClient, resolve_admin_key

from .datapack import build_subset_pack, validate_pack
from .grade import (
    OUTPUT_FILE,
    JudgeConfig,
    ReaderConfig,
    append_grade_line,
    grade_lme2_probe,
    load_latest_grades,
)
from .synth import build_synthetic_pack


def register_lme2_cli(subparsers: argparse._SubParsersAction) -> None:
    p = subparsers.add_parser("lme2", help="LongMemEval-V2 data packs and host-side grading")
    sub = p.add_subparsers(dest="lme2_cmd", required=True)

    syn = sub.add_parser("synth", help="Generate an offline synthetic LME-V2 data pack")
    syn.add_argument("--out", type=Path, required=True)
    syn.set_defaults(func=_cmd_synth)

    val = sub.add_parser("validate", help="Validate SHA-256 hashes and upstream V2 schema of a data pack")
    val.add_argument("--data-root", type=Path, required=True)
    val.add_argument("--tier", default="small", choices=["small", "medium"])
    val.add_argument("--no-screenshots", action="store_true")
    val.set_defaults(func=_cmd_validate)

    subp = sub.add_parser("subset", help="Build a validated subset data pack from a local LME-V2 data root")
    subp.add_argument("--data-root", type=Path, required=True)
    subp.add_argument("--out", type=Path, required=True)
    subp.add_argument("--tier", default="small", choices=["small", "medium"])
    subp.add_argument("--questions", type=int, default=3)
    subp.add_argument("--domain", default="both", choices=["web", "enterprise", "both"])
    subp.add_argument("--max-trajectories", type=int, default=None)
    subp.add_argument("--seed", type=int, default=0)
    subp.add_argument("--no-screenshots", action="store_true")
    subp.set_defaults(func=_cmd_subset)

    grd = sub.add_parser("grade", help="Grade finished LME-V2 probes in a batch through Gateway v2")
    grd.add_argument("--batch", required=True)
    grd.add_argument("--data-root", type=Path, required=True)
    grd.add_argument(
        "--home",
        type=Path,
        default=Path(os.environ.get("MEMBENCH_HOME", Path.home() / "membench-home")),
    )
    grd.add_argument("--tier", default="small", choices=["small", "medium"])
    grd.add_argument("--reader-model", required=True)
    grd.add_argument("--judge-model", required=True)
    grd.add_argument("--upstream", default="venice-main")
    grd.add_argument("--judge-upstream", default=None)
    grd.add_argument("--reader-top-k", default="20", help="Integer or 'none'")
    grd.add_argument("--judge-reasoning-effort", default="medium", help="Value or 'none'")
    grd.add_argument("--gateway-data-url", default="http://127.0.0.1:8787")
    grd.add_argument("--gateway-control-url", default="http://127.0.0.1:8788")
    grd.add_argument("--regrade", action="store_true")
    grd.add_argument("--retry-errors", action="store_true", help="Re-grade trials whose latest status is grader_error")
    grd.set_defaults(func=_cmd_grade)


def _cmd_synth(args: argparse.Namespace) -> int:
    out = build_synthetic_pack(args.out)
    print(json.dumps({"synthetic_pack": str(out)}))
    return 0


def _cmd_validate(args: argparse.Namespace) -> int:
    summary = validate_pack(args.data_root, tier=args.tier, check_screenshots=not args.no_screenshots)
    print(json.dumps(summary, indent=2))
    return 0


def _cmd_subset(args: argparse.Namespace) -> int:
    out = build_subset_pack(
        data_root=args.data_root,
        out_dir=args.out,
        tier=args.tier,
        questions_count=args.questions,
        domain=args.domain,
        max_trajectories=args.max_trajectories,
        seed=args.seed,
        check_screenshots=not args.no_screenshots,
    )
    print(json.dumps({"subset_pack": str(out)}))
    return 0


def _cmd_grade(args: argparse.Namespace) -> int:
    home = args.home.expanduser().resolve()
    trials_dir = home / "record" / "batches" / args.batch / "trials"
    if not trials_dir.is_dir():
        print(f"error: no trials directory at {trials_dir}")
        return 2

    existing = load_latest_grades(home, args.batch)
    admin_key = resolve_admin_key(home=home)
    ctrl = GatewayControlClient(args.gateway_control_url, admin_key)

    top_k = None if str(args.reader_top_k).lower() == "none" else int(args.reader_top_k)
    effort = None if str(args.judge_reasoning_effort).lower() == "none" else str(args.judge_reasoning_effort)
    reader = ReaderConfig(model=args.reader_model, upstream=args.upstream, top_k=top_k)
    judge = JudgeConfig(model=args.judge_model, upstream=args.judge_upstream, reasoning_effort=effort)

    async def _run() -> list[dict]:
        graded = []
        for tdir in sorted(trials_dir.iterdir()):
            res_file = tdir / "trial-result.json"
            if not res_file.is_file():
                continue
            tr = json.loads(res_file.read_text(encoding="utf-8"))
            if tr.get("benchmark") != "lme2" or tr.get("status") != "finished":
                continue
            tid = tr["trial_id"]
            prev = existing.get(tid)
            if (
                not args.regrade
                and prev is not None
                and not (args.retry_errors and prev.get("grade_status") == "grader_error")
            ):
                continue
            probe_sess = tr["sessions"][-1]
            out_path = Path(probe_sess["artifacts"].get(OUTPUT_FILE) or (tdir / "missing.json"))
            rec = await grade_lme2_probe(
                data_root=args.data_root,
                question_id=tr["item_id"],
                tier=args.tier,
                variant=tr["variant"],
                condition=tr["condition"],
                batch_id=args.batch,
                trial_id=tid,
                probe_session_index=int(probe_sess["session_index"]),
                output_path=out_path,
                reader=reader,
                judge=judge,
                gateway_data_url=args.gateway_data_url,
                control_client=ctrl,
            )
            append_grade_line(home, args.batch, rec)
            graded.append(rec)
        return graded

    results = asyncio.run(_run())
    ok = sum(1 for r in results if r["grade_status"] == "graded" and r["correct"] == 1)
    errs = sum(1 for r in results if r["grade_status"] == "grader_error")
    print(json.dumps({"graded_now": len(results), "correct": ok, "grader_errors": errs}))
    return 0 if errs == 0 else 1
