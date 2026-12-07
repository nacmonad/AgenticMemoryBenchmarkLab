"""Batch TOML manifest loader for launching and resuming benchmark matrices."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class VariantSpec:
    name: str
    system: str
    params: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class BatchConfig:
    name: str
    benchmark: str  # e.g. "lme2"
    data_pack: Path
    variant: str = "mem"  # "mem" | "raw"
    tier: str = "small"
    items: list[str] = field(default_factory=list)  # empty => all items in data_pack
    conditions: list[str] = field(default_factory=lambda: ["none", "notes"])
    variants: dict[str, VariantSpec] = field(default_factory=dict)
    attempts: int = 1
    harness: str = "pi"
    probe_harness: str | None = None
    sandbox: str = "docker"
    docker_image: str = "membench-pi:1.5.2"
    model: str = ""
    upstream: str = "venice-main"
    wallet_id: str = "venice-main"
    context_window: int = 128000
    max_tokens: int = 16384
    gateway_tcp_host: str = "127.0.0.1"
    gateway_tcp_port: int = 8787
    gateway_control_url: str = "http://127.0.0.1:8788"
    daily_diem_allowance: float = 5.0
    safety_margin: float = 0.85
    max_total_tokens: int | None = None
    max_cost_usd: float | None = None
    per_question_max_cost_usd: float | None = None
    session_bytes: int = 200_000
    trajectories_per_session: int | None = None


def load_batch_config(path: Path) -> BatchConfig:
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    model_tbl = raw.get("model") or {}
    gw_tbl = raw.get("gateway") or {}
    bud_tbl = raw.get("budget") or {}
    lme_tbl = raw.get("lme2") or {}

    variants: dict[str, VariantSpec] = {}
    for vname, vraw in (raw.get("variants") or {}).items():
        variants[vname] = VariantSpec(
            name=vname,
            system=str(vraw["system"]),
            params=dict(vraw.get("params") or {}),
        )

    data_host = str(gw_tbl.get("data_address") or "127.0.0.1:8787")
    host, _, port_str = data_host.rpartition(":")
    if not host:
        host, port_str = "127.0.0.1", "8787"

    return BatchConfig(
        name=str(raw["name"]),
        benchmark=str(raw.get("benchmark") or "lme2"),
        data_pack=Path(str(raw["data_pack"])).expanduser(),
        variant=str(raw.get("variant") or "mem"),
        tier=str(raw.get("tier") or "small"),
        items=list(raw.get("items") or []),
        conditions=list(raw.get("conditions") or ["none", "notes"]),
        variants=variants,
        attempts=int(raw.get("attempts") or 1),
        harness=str(raw.get("harness") or "pi"),
        probe_harness=raw.get("probe_harness"),
        sandbox=str(raw.get("sandbox") or "docker"),
        docker_image=str(raw.get("docker_image") or "membench-pi:1.5.2"),
        model=str(model_tbl.get("id") or ""),
        upstream=str(model_tbl.get("upstream") or "venice-main"),
        wallet_id=str(model_tbl.get("wallet_id") or model_tbl.get("upstream") or "venice-main"),
        context_window=int(model_tbl.get("context_window") or 128000),
        max_tokens=int(model_tbl.get("max_tokens") or 16384),
        gateway_tcp_host=host,
        gateway_tcp_port=int(port_str),
        gateway_control_url=str(gw_tbl.get("control_url") or "http://127.0.0.1:8788"),
        daily_diem_allowance=float(bud_tbl.get("daily_diem_allowance") or 5.0),
        safety_margin=float(bud_tbl.get("safety_margin") or 0.85),
        max_total_tokens=int(bud_tbl["max_total_tokens"])
        if bud_tbl.get("max_total_tokens") is not None
        else None,
        max_cost_usd=float(bud_tbl["max_cost_usd"]) if bud_tbl.get("max_cost_usd") is not None else None,
        per_question_max_cost_usd=float(bud_tbl["per_question_max_cost_usd"])
        if bud_tbl.get("per_question_max_cost_usd") is not None
        else None,
        session_bytes=int(lme_tbl.get("session_bytes") or 200_000),
        trajectories_per_session=int(lme_tbl["trajectories_per_session"])
        if lme_tbl.get("trajectories_per_session") is not None
        else None,
    )
