"""CLI subcommands for `membench memsys`."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .manifest import default_memsys_root, list_memsys, load_memsys, validate_memsys


def register_memsys_cli(subparsers: argparse._SubParsersAction) -> None:
    ms = subparsers.add_parser("memsys", help="List and validate memory system plugins")
    ms_sub = ms.add_subparsers(dest="memsys_cmd", required=True)

    ls = ms_sub.add_parser("list", help="List available memory system plugins")
    ls.add_argument("--root", type=Path, default=None)
    ls.set_defaults(func=_cmd_list)

    val = ms_sub.add_parser("validate", help="Run static validation on memory system plugin(s)")
    val.add_argument("name", nargs="?", default=None, help="Plugin name (omit with --all)")
    val.add_argument("--all", action="store_true", help="Validate every plugin under memsys/")
    val.add_argument("--root", type=Path, default=None)
    val.set_defaults(func=_cmd_validate)


def _cmd_list(args: argparse.Namespace) -> int:
    root = args.root or default_memsys_root()
    rows = []
    for name in list_memsys(root):
        m = load_memsys(name, root=root)
        rows.append(
            {
                "name": m.name,
                "family": m.family,
                "calls_model": m.manifest.calls_model,
                "harnesses": sorted(m.manifest.harnesses.keys()),
                "tree_hash": m.tree_hash[:12],
            }
        )
    print(json.dumps(rows, indent=2))
    return 0


def _cmd_validate(args: argparse.Namespace) -> int:
    root = args.root or default_memsys_root()
    names = list_memsys(root) if args.all else ([args.name] if args.name else [])
    if not names:
        print("error: provide a plugin name or --all")
        return 2
    ok = True
    for name in names:
        errs = validate_memsys(root / name)
        if errs:
            ok = False
            print(f"[FAIL] {name}:")
            for e in errs:
                print(f"  - {e}")
        else:
            print(f"[OK]   {name}")
    return 0 if ok else 1
