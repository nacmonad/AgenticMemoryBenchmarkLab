"""CLI subcommand for `membench index` (SQLite rebuild + privacy-scrubbed public JSON export)."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from .export_public import export_public_snapshot
from .indexer import rebuild_index


def register_record_cli(subparsers: argparse._SubParsersAction) -> None:
    p = subparsers.add_parser("index", help="Rebuild disposable results.sqlite and export public JSON snapshots")
    p.add_argument(
        "--home",
        type=Path,
        default=Path(os.environ.get("MEMBENCH_HOME", Path.home() / "membench-home")),
    )
    p.add_argument("--rebuild", action="store_true", help="Rebuild results.sqlite from scratch")
    p.add_argument("--export-public", type=Path, default=None, help="Write privacy-scrubbed JSON bundles for web/")
    p.add_argument("--daily-pool-diem", type=float, default=10.0)
    p.set_defaults(func=_cmd_index)


def _cmd_index(args: argparse.Namespace) -> int:
    home = args.home.expanduser().resolve()
    out: dict = {}
    if args.rebuild or not (home / "results.sqlite").is_file():
        out["index"] = rebuild_index(home)
    if args.export_public is not None:
        out["export"] = export_public_snapshot(
            home, args.export_public, daily_pool_diem=args.daily_pool_diem
        )
    print(json.dumps(out, indent=2))
    return 0
