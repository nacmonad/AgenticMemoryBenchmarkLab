"""Dual-listener Uvicorn server runner for Gateway v2 (data port + loopback control port)."""

from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
import uvicorn

from .app import GatewayRuntime, build_control_app, build_data_app, ensure_admin_key
from .blobs import LocalFileBlobStore
from .cassette import CassetteRecorder
from .config import GatewayConfig
from .crypto import Ed25519Signer
from .store import SqliteGatewayStore

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})


def build_runtime(
    *,
    config: GatewayConfig,
    record_dir: Path,
    admin_key: str | None = None,
    admin_key_file: Path | None = None,
    signer_key_file: Path | None = None,
    cassette_out: Path | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> GatewayRuntime:
    """Assemble a stateless GatewayRuntime backed by SQLite WAL + LocalFileBlobStore."""
    gw_dir = Path(record_dir) / "gateway"
    gw_dir.mkdir(parents=True, exist_ok=True)
    store = SqliteGatewayStore(gw_dir / "gateway.sqlite", jsonl_dir=gw_dir)
    blobs = LocalFileBlobStore(gw_dir)
    signer = Ed25519Signer.load_or_create(signer_key_file or (gw_dir.parent.parent / "gateway-notary.pem"))
    key = admin_key or ensure_admin_key(admin_key_file or (gw_dir.parent.parent / "gateway-admin.key"))
    recorder = CassetteRecorder(cassette_out) if cassette_out else None
    client = http_client or httpx.AsyncClient(follow_redirects=False)
    return GatewayRuntime(
        config=config,
        store=store,
        blobs=blobs,
        signer=signer,
        admin_key=key,
        http_client=client,
        cassette_recorder=recorder,
    )


async def serve_gateway(
    *,
    runtime: GatewayRuntime,
    data_host: str = "127.0.0.1",
    data_port: int = 8787,
    control_host: str = "127.0.0.1",
    control_port: int = 8788,
    unsafe_control_host: bool = False,
) -> None:
    """Run data-plane and control-plane servers concurrently until cancelled."""
    if control_host not in LOOPBACK_HOSTS and not unsafe_control_host:
        raise ValueError(
            f"refusing to bind control port to non-loopback host {control_host!r} "
            "(pass --unsafe-control-host to override)"
        )

    data_app = build_data_app(runtime)
    control_app = build_control_app(runtime)

    data_srv = uvicorn.Server(
        uvicorn.Config(data_app, host=data_host, port=data_port, log_level="warning", access_log=False)
    )
    ctrl_srv = uvicorn.Server(
        uvicorn.Config(control_app, host=control_host, port=control_port, log_level="warning", access_log=False)
    )

    try:
        await asyncio.gather(data_srv.serve(), ctrl_srv.serve())
    finally:
        await runtime.http_client.aclose()
