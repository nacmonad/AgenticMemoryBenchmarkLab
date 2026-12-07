"""Control-plane client helpers for registering sessions and inspecting gateway state."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import httpx


def resolve_admin_key(
    *,
    admin_key: str | None = None,
    admin_key_file: Path | None = None,
    home: Path | None = None,
) -> str:
    if admin_key:
        return admin_key
    env_val = os.environ.get("MEMBENCH_GATEWAY_ADMIN_KEY")
    if env_val:
        return env_val
    path = admin_key_file or ((home or Path.home() / "membench-home") / "gateway-admin.key")
    if not path.exists():
        raise FileNotFoundError(f"gateway admin key file not found: {path}")
    return path.read_text(encoding="utf-8").strip()


def model_policy(
    *,
    upstream: str,
    models: list[str],
    allowed_hosts: list[str] | None = None,
    batch: str | None = None,
    max_total_tokens: int | None = None,
    max_cost_usd: float | None = None,
    max_output_tokens: int | None = None,
    linear_chain: bool | None = None,
) -> dict[str, Any]:
    """Build a standard OpenAI-chat session policy dictionary."""
    route: dict[str, Any] = {
        "name": "model",
        "kind": "openai_chat",
        "methods": ["POST"],
        "path": "/v1/chat/completions",
        "upstream": upstream,
        "models": list(models),
    }
    if max_output_tokens is not None:
        route["max_output_tokens"] = max_output_tokens

    pol: dict[str, Any] = {
        "allowed_hosts": list(allowed_hosts or ["gateway"]),
        "routes": [route],
    }
    if batch is not None and (max_total_tokens is not None or max_cost_usd is not None):
        budget: dict[str, Any] = {"batch": batch}
        if max_total_tokens is not None:
            budget["max_total_tokens"] = max_total_tokens
        if max_cost_usd is not None:
            budget["max_cost_usd"] = max_cost_usd
        pol["budget"] = budget
    if linear_chain is not None:
        pol["linear_chain"] = linear_chain
    return pol


class GatewayControlClient:
    """Async client for the gateway control plane."""

    def __init__(self, control_url: str, admin_key: str, *, client: httpx.AsyncClient | None = None) -> None:
        self.control_url = control_url.rstrip("/")
        self.admin_key = admin_key
        self._external_client = client

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.admin_key}"}

    async def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        url = f"{self.control_url}{path}"
        if self._external_client is not None:
            resp = await self._external_client.request(method, url, headers=self._headers(), **kwargs)
            resp.raise_for_status()
            return resp.json()
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.request(method, url, headers=self._headers(), **kwargs)
            resp.raise_for_status()
            return resp.json()

    async def healthz(self) -> dict[str, Any]:
        return await self._request("GET", "/healthz")

    async def register_session(
        self,
        *,
        labels: dict[str, Any],
        policy: dict[str, Any],
        session_id: str | None = None,
        token: str | None = None,
        ttl_seconds: int | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"labels": labels, "policy": policy}
        if session_id is not None:
            payload["session_id"] = session_id
        if token is not None:
            payload["token"] = token
        if ttl_seconds is not None:
            payload["ttl_seconds"] = ttl_seconds
        return await self._request("POST", "/sessions", json=payload)

    async def revoke_session(self, token: str) -> dict[str, Any]:
        return await self._request("DELETE", f"/sessions/{token}")

    async def list_sessions(self, *, include_revoked: bool = False) -> dict[str, Any]:
        q = "?all=1" if include_revoked else ""
        return await self._request("GET", f"/sessions{q}")

    async def budget_status(self, batch: str) -> dict[str, Any]:
        return await self._request("GET", f"/budgets/{batch}")

    async def wallet_epoch_status(self, wallet_id: str, epoch_id: str) -> dict[str, Any]:
        return await self._request("GET", f"/wallets/{wallet_id}/epochs/{epoch_id}")

    async def sign_checkpoint(self) -> dict[str, Any]:
        return await self._request("POST", "/checkpoints/sign")
