"""CLI subcommands for `membench batch` (launch, resume across DIEM epochs, status)."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from datetime import UTC, datetime
from pathlib import Path

from membench.benchmarks import get_benchmark
from membench.core import RunConfig
from membench.gateway.client import GatewayControlClient, resolve_admin_key
from membench.harnesses import get_harness
from membench.memsys import load_memsys

from .batch import BatchConfig, load_batch_config
from .planner import AllowanceScheduler, build_interleaved_cells


def register_batch_cli(subparsers: argparse._SubParsersAction) -> None:
    p = subparsers.add_parser("batch", help="Launch, resume, and inspect allowance-scheduled batches")
    sub = p.add_subparsers(dest="batch_cmd", required=True)

    run = sub.add_parser("launch", help="Launch a new batch (or resume an existing batch-id)")
    run.add_argument("config", type=Path, help="Batch TOML file")
    run.add_argument(
        "--home",
        type=Path,
        default=Path(os.environ.get("MEMBENCH_HOME", Path.home() / "membench-home")),
    )
    run.add_argument("--batch-id", default=None, help="Explicit batch ID (default: <name>-<timestamp>)")
    run.add_argument("--include-budget-exceeded", action="store_true")
    run.add_argument("--dry-run", action="store_true")
    run.set_defaults(func=_cmd_launch)

    st = sub.add_parser("status", help="Inspect cell statuses for a batch")
    st.add_argument("batch_id")
    st.add_argument(
        "--home",
        type=Path,
        default=Path(os.environ.get("MEMBENCH_HOME", Path.home() / "membench-home")),
    )
    st.set_defaults(func=_cmd_status)


def _resolve_conditions(cfg: BatchConfig):
    memsys_map = {}
    cond_pairs = []
    for cname in cfg.conditions:
        if cname in cfg.variants:
            v = cfg.variants[cname]
            m = load_memsys(v.system, param_overrides=v.params)
        else:
            m = load_memsys(cname)
        memsys_map[cname] = m
        cond_pairs.append((cname, m.name))
    return memsys_map, cond_pairs


def _cmd_launch(args: argparse.Namespace) -> int:
    cfg = load_batch_config(args.config)
    home = args.home.expanduser().resolve()
    batch_id = args.batch_id or f"{cfg.name}-{datetime.now(UTC).strftime('%Y%m%d-%H%M%S')}"

    bench = get_benchmark(cfg.benchmark)
    items = cfg.items or bench.list_items(cfg.data_pack)
    memsys_map, cond_pairs = _resolve_conditions(cfg)

    specs = {
        (item_id, cfg.variant): bench.compile_trial(
            cfg.data_pack,
            item_id,
            variant=cfg.variant,
            tier=cfg.tier,
            session_bytes=cfg.session_bytes,
            trajectories_per_session=cfg.trajectories_per_session,
        )
        for item_id in items
    }

    scheduler = AllowanceScheduler(
        home=home,
        batch_id=batch_id,
        wallet_id=cfg.wallet_id,
        daily_diem_allowance=cfg.daily_diem_allowance,
        safety_margin=cfg.safety_margin,
        batch_max_cost_usd=cfg.max_cost_usd,
        per_question_max_cost_usd=cfg.per_question_max_cost_usd,
    )
    cells = scheduler.load_cells() or build_interleaved_cells(
        items=items, variant=cfg.variant, conditions=cond_pairs, attempts=cfg.attempts
    )

    if args.dry_run:
        print(
            json.dumps(
                {
                    "batch_id": batch_id,
                    "cells": len(cells),
                    "order_preview": [c.cell_id for c in cells[:10]],
                    "daily_diem_allowance": cfg.daily_diem_allowance,
                },
                indent=2,
            )
        )
        return 0

    admin_key = resolve_admin_key(home=home)
    ctrl = GatewayControlClient(cfg.gateway_control_url, admin_key)
    run_cfg = RunConfig(
        home=home,
        batch_id=batch_id,
        model=cfg.model,
        upstream=cfg.upstream,
        gateway_tcp_host=cfg.gateway_tcp_host,
        gateway_tcp_port=cfg.gateway_tcp_port,
        sandbox_kind=cfg.sandbox,
        docker_image=cfg.docker_image,
        context_window=cfg.context_window,
        max_tokens=cfg.max_tokens,
        max_total_tokens=cfg.max_total_tokens,
        max_cost_usd=cfg.max_cost_usd,
    )
    harness = get_harness(cfg.harness)
    probe_harness = get_harness(cfg.probe_harness) if cfg.probe_harness else None

    report = asyncio.run(
        scheduler.run_epoch(
            cells=cells,
            specs=specs,
            memsys_map=memsys_map,
            harness=harness,
            probe_harness=probe_harness,
            run_config=run_cfg,
            control_client=ctrl,
            include_budget_exceeded=args.include_budget_exceeded,
        )
    )
    print(json.dumps(report.to_dict(), indent=2))
    return 0


def _cmd_status(args: argparse.Namespace) -> int:
    home = args.home.expanduser().resolve()
    state_file = home / "record" / "batches" / args.batch_id / "batch-state.json"
    if not state_file.is_file():
        print(f"error: batch state not found at {state_file}")
        return 2
    data = json.loads(state_file.read_text(encoding="utf-8"))
    counts: dict[str, int] = {}
    for c in data.get("cells") or []:
        st = c.get("status", "unknown")
        counts[st] = counts.get(st, 0) + 1
    print(json.dumps({"batch_id": args.batch_id, "total_cells": len(data.get("cells") or []), "counts": counts}, indent=2))
    return 0
