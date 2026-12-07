"""CLI subcommands for `membench gateway`."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path

from .config import load_gateway_config
from .servers import build_runtime, serve_gateway
from .store import SqliteGatewayStore, verify_hash_chain
from .venice import fetch_venice_price_sheet


def register_gateway_cli(subparsers: argparse._SubParsersAction) -> None:
    gw = subparsers.add_parser("gateway", help="Run or inspect the stateless membench gateway")
    gw_sub = gw.add_subparsers(dest="gateway_cmd", required=True)

    serve = gw_sub.add_parser("serve", help="Start data-plane and control-plane gateway listeners")
    serve.add_argument("--config", type=Path, required=True, help="Gateway TOML configuration file")
    serve.add_argument(
        "--home",
        type=Path,
        default=Path(os.environ.get("MEMBENCH_HOME", Path.home() / "membench-home")),
        help="MEMBENCH_HOME root (default: ~/membench-home)",
    )
    serve.add_argument("--data-host", default="127.0.0.1")
    serve.add_argument("--data-port", type=int, default=8787)
    serve.add_argument("--control-host", default="127.0.0.1")
    serve.add_argument("--control-port", type=int, default=8788)
    serve.add_argument("--unsafe-control-host", action="store_true")
    serve.add_argument("--cassette-out", type=Path, default=None)
    serve.set_defaults(func=_cmd_serve)

    verify = gw_sub.add_parser("verify-chain", help="Verify per-session hash chains in gateway.sqlite")
    verify.add_argument(
        "--home",
        type=Path,
        default=Path(os.environ.get("MEMBENCH_HOME", Path.home() / "membench-home")),
    )
    verify.add_argument("--session-id", default=None, help="Verify one session (default: all sessions)")
    verify.set_defaults(func=_cmd_verify_chain)

    prices = gw_sub.add_parser("snapshot-prices", help="Snapshot live model pricing from Venice GET /models")
    prices.add_argument("--base-url", default="https://api.venice.ai/api/v1")
    prices.add_argument("--api-key-env", default="VENICE_API_KEY")
    prices.add_argument("--out", type=Path, required=True)
    prices.add_argument("--prompt-floor-tokens", type=int, default=1500)
    prices.set_defaults(func=_cmd_snapshot_prices)


def _cmd_serve(args: argparse.Namespace) -> int:
    cfg = load_gateway_config(args.config)
    rt = build_runtime(
        config=cfg,
        record_dir=args.home / "record",
        cassette_out=args.cassette_out,
    )
    print(
        f"membench gateway ({cfg.mode}) listening: data=http://{args.data_host}:{args.data_port} "
        f"control=http://{args.control_host}:{args.control_port} signer={rt.signer.key_id}",
        flush=True,
    )
    asyncio.run(
        serve_gateway(
            runtime=rt,
            data_host=args.data_host,
            data_port=args.data_port,
            control_host=args.control_host,
            control_port=args.control_port,
            unsafe_control_host=args.unsafe_control_host,
        )
    )
    return 0


def _cmd_verify_chain(args: argparse.Namespace) -> int:
    db = args.home / "record" / "gateway" / "gateway.sqlite"
    if not db.exists():
        print(f"error: gateway database not found at {db}")
        return 2
    store = SqliteGatewayStore(db)
    sessions = store.list_sessions(active_only=False)
    if args.session_id:
        sessions = [s for s in sessions if s.session_id == args.session_id]
    all_ok = True
    for s in sessions:
        r_ok, r_msg = verify_hash_chain(store.get_session_requests(s.session_id))
        l_ok, l_msg = verify_hash_chain(store.get_session_ledger(s.session_id))
        status = "OK" if (r_ok and l_ok) else "FAIL"
        print(f"[{status}] {s.session_id}: requests=({r_msg}) ledger=({l_msg})")
        if not (r_ok and l_ok):
            all_ok = False
    return 0 if all_ok else 1


def _cmd_snapshot_prices(args: argparse.Namespace) -> int:
    key = os.environ.get(args.api_key_env)
    if not key:
        print(f"error: env var {args.api_key_env} is not set")
        return 2
    sheet = asyncio.run(
        fetch_venice_price_sheet(
            args.base_url,
            key,
            save_to=args.out,
            prompt_floor_tokens=args.prompt_floor_tokens,
        )
    )
    print(json.dumps({"version": sheet.version, "models": len(sheet.models), "saved_to": str(args.out)}))
    return 0
