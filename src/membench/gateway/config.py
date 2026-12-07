"""Gateway configuration, upstream definitions, and versioned model price sheets."""

from __future__ import annotations

import json
import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# Top-level chat parameters always allowed: what Pi 1.5.2's openai-completions provider
# sends by default. Anything outside this allow-list + extra_params is rejected.
BASE_CHAT_PARAMS = frozenset(
    {
        "model",
        "messages",
        "stream",
        "stream_options",
        "store",
        "max_completion_tokens",
        "tools",
    }
)

DEFAULT_EXTRA_CHAT_PARAMS = (
    "max_tokens",
    "temperature",
    "top_p",
    "seed",
    "stop",
    "tool_choice",
    "parallel_tool_calls",
    "response_format",
)

# Headers stripped from upstream responses before returning to sandboxes.
# Recorded by the gateway for accounting/reconciliation, never exposed to agents.
STRIPPED_RESPONSE_HEADER_PREFIXES = (
    "x-venice-",
    "x-ratelimit-",
    "x-balance-",
)
STRIPPED_RESPONSE_HEADERS = frozenset(
    {
        "x-request-id",
        "cf-ray",
        "cf-cache-status",
        "server",
        "set-cookie",
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailers",
        "transfer-encoding",
        "upgrade",
    }
)


@dataclass(frozen=True)
class ChatRules:
    extra_params: tuple[str, ...] = DEFAULT_EXTRA_CHAT_PARAMS
    require_stream_usage: bool = True
    max_output_tokens: int = 16384

    def allowed_params(self) -> frozenset[str]:
        return BASE_CHAT_PARAMS | set(self.extra_params)


DEFAULT_RULES = ChatRules()


@dataclass(frozen=True)
class ModelPrice:
    """Per-million-token pricing in USD/DIEM-equivalent."""

    input_per_m: float
    output_per_m: float
    cache_read_per_m: float | None = None
    cache_write_per_m: float | None = None
    prompt_floor_tokens: int = 0  # e.g., Venice bills ~1500-token floor on small requests

    def compute_usd(
        self,
        prompt_tokens: int,
        completion_tokens: int,
        cached_tokens: int = 0,
    ) -> float:
        effective_prompt = max(prompt_tokens, self.prompt_floor_tokens) if prompt_tokens > 0 else 0
        cached = max(0, min(cached_tokens, effective_prompt))
        uncached = max(0, effective_prompt - cached)
        cache_rate = self.cache_read_per_m if self.cache_read_per_m is not None else self.input_per_m
        cost = (
            (uncached * self.input_per_m)
            + (cached * cache_rate)
            + (max(0, completion_tokens) * self.output_per_m)
        ) / 1_000_000.0
        return round(cost, 8)

    def estimate_max_usd(self, est_prompt_tokens: int, est_output_tokens: int) -> float:
        return self.compute_usd(est_prompt_tokens, est_output_tokens, cached_tokens=0)

    def to_dict(self) -> dict[str, Any]:
        return {
            "input_per_m": self.input_per_m,
            "output_per_m": self.output_per_m,
            "cache_read_per_m": self.cache_read_per_m,
            "cache_write_per_m": self.cache_write_per_m,
            "prompt_floor_tokens": self.prompt_floor_tokens,
        }


@dataclass(frozen=True)
class PriceSheet:
    """Versioned model price sheet (frozen snapshot per batch/epoch)."""

    version: str = "unpriced"
    models: dict[str, ModelPrice] = field(default_factory=dict)

    def price_for(self, model: str) -> ModelPrice | None:
        return self.models.get(model)

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "models": {m: p.to_dict() for m, p in sorted(self.models.items())},
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PriceSheet:
        models: dict[str, ModelPrice] = {}
        for name, raw in (data.get("models") or {}).items():
            models[name] = ModelPrice(
                input_per_m=float(raw["input_per_m"]),
                output_per_m=float(raw["output_per_m"]),
                cache_read_per_m=float(raw["cache_read_per_m"])
                if raw.get("cache_read_per_m") is not None
                else None,
                cache_write_per_m=float(raw["cache_write_per_m"])
                if raw.get("cache_write_per_m") is not None
                else None,
                prompt_floor_tokens=int(raw.get("prompt_floor_tokens") or 0),
            )
        return cls(version=str(data.get("version") or "custom"), models=models)

    @classmethod
    def load(cls, path: Path) -> PriceSheet:
        if path.suffix == ".json":
            return cls.from_dict(json.loads(path.read_text(encoding="utf-8")))
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        return cls.from_dict(data)


@dataclass(frozen=True)
class UpstreamConfig:
    name: str
    base_url: str
    provider: str = "openai"  # "venice" | "openai" | "standin"
    wallet_id: str | None = None
    secret_env: str | None = None
    secret_value: str | None = None  # tests only; never serialized or logged
    auth_header: str = "Authorization"
    auth_prefix: str = "Bearer "
    daily_diem_limit: float | None = None
    daily_usd_limit: float | None = None
    safety_margin: float = 0.85  # default: admit up to 85% of daily allowance
    timeout_seconds: float = 600.0

    def resolve_secret(self) -> str | None:
        if self.secret_value is not None:
            return self.secret_value
        if self.secret_env:
            return os.environ.get(self.secret_env)
        return None


@dataclass(frozen=True)
class GatewayConfig:
    mode: str = "local"  # "local" | "notary"
    self_hosts: tuple[str, ...] = ()
    max_body_bytes: int = 8 * 1024 * 1024  # 8 MiB
    max_stored_bytes_per_session: int = 64 * 1024 * 1024  # 64 MiB
    rules: ChatRules = DEFAULT_RULES
    upstreams: dict[str, UpstreamConfig] = field(default_factory=dict)
    price_sheet: PriceSheet = field(default_factory=PriceSheet)
    enforce_linear_chain: bool = False  # default True in notary mode
    issue_signed_tokens: bool = False  # default True in notary mode

    def should_enforce_linear_chain(self, session_override: bool | None = None) -> bool:
        if session_override is not None:
            return session_override
        return self.enforce_linear_chain or self.mode == "notary"

    def should_issue_signed_tokens(self) -> bool:
        return self.issue_signed_tokens or self.mode == "notary"


def should_strip_response_header(name: str) -> bool:
    low = name.lower()
    if low in STRIPPED_RESPONSE_HEADERS:
        return True
    return any(low.startswith(prefix) for prefix in STRIPPED_RESPONSE_HEADER_PREFIXES)


def load_gateway_config(path: Path) -> GatewayConfig:
    """Load GatewayConfig from a TOML file."""
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    gw = raw.get("gateway") or {}
    mode = str(gw.get("mode") or "local")
    if mode not in {"local", "notary"}:
        raise ValueError(f"gateway.mode must be 'local' or 'notary', got {mode!r}")

    rules = ChatRules(
        extra_params=tuple(gw.get("extra_chat_params", DEFAULT_EXTRA_CHAT_PARAMS)),
        require_stream_usage=bool(gw.get("require_stream_usage", True)),
        max_output_tokens=int(gw.get("max_output_tokens", 16384)),
    )

    upstreams: dict[str, UpstreamConfig] = {}
    for name, u in (raw.get("upstreams") or {}).items():
        base_url = str(u["base_url"]).rstrip("/")
        upstreams[name] = UpstreamConfig(
            name=name,
            base_url=base_url,
            provider=str(u.get("provider") or ("venice" if "venice.ai" in base_url else "openai")),
            wallet_id=u.get("wallet_id") or name,
            secret_env=u.get("secret_env"),
            auth_header=str(u.get("auth_header") or "Authorization"),
            auth_prefix=str(u.get("auth_prefix", "Bearer ")),
            daily_diem_limit=float(u["daily_diem_limit"])
            if u.get("daily_diem_limit") is not None
            else None,
            daily_usd_limit=float(u["daily_usd_limit"])
            if u.get("daily_usd_limit") is not None
            else None,
            safety_margin=float(u.get("safety_margin", 0.85)),
            timeout_seconds=float(u.get("timeout_seconds", 600.0)),
        )

    price_sheet = PriceSheet()
    if gw.get("prices_file"):
        prices_path = (path.parent / gw["prices_file"]).resolve()
        price_sheet = PriceSheet.load(prices_path)
    elif raw.get("prices"):
        price_sheet = PriceSheet.from_dict(raw["prices"])

    return GatewayConfig(
        mode=mode,
        self_hosts=tuple(gw.get("self_hosts") or ()),
        max_body_bytes=int(gw.get("max_body_bytes", 8 * 1024 * 1024)),
        max_stored_bytes_per_session=int(gw.get("max_stored_bytes_per_session", 64 * 1024 * 1024)),
        rules=rules,
        upstreams=upstreams,
        price_sheet=price_sheet,
        enforce_linear_chain=bool(gw.get("enforce_linear_chain", mode == "notary")),
        issue_signed_tokens=bool(gw.get("issue_signed_tokens", mode == "notary")),
    )
