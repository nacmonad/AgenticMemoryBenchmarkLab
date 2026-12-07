"""Top-level CLI entrypoint for membench."""

from __future__ import annotations

import argparse
import sys

from membench import __version__
from membench.benchmarks.lme2.cli import register_lme2_cli
from membench.gateway.cli import register_gateway_cli
from membench.memsys.cli import register_memsys_cli
from membench.record.cli import register_record_cli
from membench.scheduler.cli import register_batch_cli


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="membench",
        description="Extensible memory benchmarking platform for agent harnesses.",
    )
    parser.add_argument("--version", action="version", version=f"membench {__version__}")
    sub = parser.add_subparsers(dest="command")
    register_gateway_cli(sub)
    register_memsys_cli(sub)
    register_lme2_cli(sub)
    register_batch_cli(sub)
    register_record_cli(sub)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if hasattr(args, "func"):
        return int(args.func(args))
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
