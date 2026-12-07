"""Venice AI API helpers: live model pricing snapshots, rate limits, and epoch reconciliation."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from .config import ModelPrice, PriceSheet


def parse_venice_models_to_price_sheet(
    models_payload: dict[str, Any],
    *,
    version: str | None = None,
    prompt_floor_tokens: int = 1500,
) -> PriceSheet:
    """Build a versioned PriceSheet from Venice's `GET /models` response."""
    models: dict[str, ModelPrice] = {}
    for item in models_payload.get("data") or []:
        if not isinstance(item, dict):
            continue
        model_id = item.get("id")
        spec = item.get("model_spec") or {}
        pricing = spec.get("pricing") if isinstance(spec, dict) else None
        if not isinstance(model_id, str) or not isinstance(pricing, dict):
            continue
        inp = pricing.get("input") or {}
        out = pricing.get("output") or {}
        cache_in = pricing.get("cache_input") or {}
        cache_wr = pricing.get("cache_write") or {}
        if "usd" not in inp or "usd" not in out:
            continue
        models[model_id] = ModelPrice(
            input_per_m=float(inp["usd"]),
            output_per_m=float(out["usd"]),
            cache_read_per_m=float(cache_in["usd"]) if "usd" in cache_in else None,
            cache_write_per_m=float(cache_wr["usd"]) if "usd" in cache_wr else None,
            prompt_floor_tokens=prompt_floor_tokens,
        )
    ver = version or f"venice-{datetime.now(UTC).strftime('%Y-%m-%dT%H%M%SZ')}"
    return PriceSheet(version=ver, models=models)


async def fetch_venice_price_sheet(
    base_url: str,
    api_key: str,
    *,
    save_to: Path | None = None,
    prompt_floor_tokens: int = 1500,
) -> PriceSheet:
    """Fetch live model IDs and pricing from Venice `GET /models`."""
    url = f"{base_url.rstrip('/')}/models"
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.get(url, headers={"Authorization": f"Bearer {api_key}"})
        resp.raise_for_status()
        payload = resp.json()
    sheet = parse_venice_models_to_price_sheet(payload, prompt_floor_tokens=prompt_floor_tokens)
    if save_to is not None:
        save_to.parent.mkdir(parents=True, exist_ok=True)
        save_to.write_text(json.dumps(sheet.to_dict(), indent=2, sort_keys=True), encoding="utf-8")
    return sheet


async def fetch_venice_rate_limits(base_url: str, api_key: str) -> dict[str, Any]:
    """Query `GET /api_keys/rate_limits` (works with inference keys) for live balances & nextEpochBegins."""
    url = f"{base_url.rstrip('/')}/api_keys/rate_limits"
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.get(url, headers={"Authorization": f"Bearer {api_key}"})
        resp.raise_for_status()
        return resp.json()


async def fetch_venice_billing_balance(base_url: str, admin_api_key: str) -> dict[str, Any]:
    """Query `GET /billing/balance` (requires admin/billing-capable key)."""
    url = f"{base_url.rstrip('/')}/billing/balance"
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.get(url, headers={"Authorization": f"Bearer {admin_api_key}"})
        resp.raise_for_status()
        return resp.json()


async def fetch_venice_usage_history(
    base_url: str,
    admin_api_key: str,
    *,
    start_date: str | None = None,
    end_date: str | None = None,
    limit: int = 500,
) -> list[dict[str, Any]]:
    """Query `GET /billing/usage-history` for provider-side reconciliation."""
    url = f"{base_url.rstrip('/')}/billing/usage-history"
    params: dict[str, Any] = {"limit": limit}
    if start_date:
        params["startDate"] = start_date
    if end_date:
        params["endDate"] = end_date
    async with httpx.AsyncClient(timeout=60.0) as client:
        resp = await client.get(url, params=params, headers={"Authorization": f"Bearer {admin_api_key}"})
        resp.raise_for_status()
        data = resp.json()
    if isinstance(data, list):
        return data
    if isinstance(data, dict) and isinstance(data.get("data"), list):
        return data["data"]
    return []


def reconcile_epoch_statement(
    *,
    wallet_id: str,
    epoch_id: str,
    gateway_ledger: list[dict[str, Any]],
    provider_usage_rows: list[dict[str, Any]],
    out_path: Path | None = None,
) -> dict[str, Any]:
    """Reconcile gateway ledger entries against Venice usage-history rows by provider_request_id."""
    gw_by_req_id: dict[str, dict[str, Any]] = {}
    gw_unmatched_no_id: list[dict[str, Any]] = []
    gw_total_diem = 0.0
    gw_total_usd = 0.0
    gw_total_priced_usd = 0.0

    for entry in gateway_ledger:
        gw_total_diem += float(entry.get("charged_diem") or 0.0)
        gw_total_usd += float(entry.get("charged_usd") or 0.0)
        gw_total_priced_usd += float((entry.get("priced_cost") or {}).get("usd") or 0.0)
        pid = entry.get("provider_request_id")
        if isinstance(pid, str) and pid:
            gw_by_req_id[pid] = entry
        else:
            gw_unmatched_no_id.append(entry)

    prov_by_req_id: dict[str, dict[str, Any]] = {}
    prov_total_diem = 0.0
    prov_total_usd = 0.0
    for row in provider_usage_rows:
        currency = str(row.get("currency") or "").upper()
        amount = float(row.get("amount") or 0.0)
        if currency == "DIEM":
            prov_total_diem += amount
        elif currency == "USD":
            prov_total_usd += amount
        details = row.get("inferenceDetails") or {}
        req_id = details.get("requestId") if isinstance(details, dict) else None
        if not req_id:
            req_id = row.get("requestId")
        if isinstance(req_id, str) and req_id:
            prov_by_req_id[req_id] = row

    matched_ids = sorted(set(gw_by_req_id) & set(prov_by_req_id))
    only_in_gateway = sorted(set(gw_by_req_id) - set(prov_by_req_id))
    only_in_provider = sorted(set(prov_by_req_id) - set(gw_by_req_id))

    matches = []
    for rid in matched_ids:
        g = gw_by_req_id[rid]
        p = prov_by_req_id[rid]
        matches.append(
            {
                "provider_request_id": rid,
                "gateway_id": g.get("id"),
                "gateway_charged_diem": g.get("charged_diem"),
                "gateway_charged_usd": g.get("charged_usd"),
                "provider_currency": p.get("currency"),
                "provider_amount": p.get("amount"),
            }
        )

    statement = {
        "wallet_id": wallet_id,
        "epoch_id": epoch_id,
        "generated_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "gateway_totals": {
            "entries": len(gateway_ledger),
            "charged_diem": round(gw_total_diem, 8),
            "charged_usd": round(gw_total_usd, 8),
            "priced_usd": round(gw_total_priced_usd, 8),
        },
        "provider_totals": {
            "entries": len(provider_usage_rows),
            "diem": round(prov_total_diem, 8),
            "usd": round(prov_total_usd, 8),
        },
        "delta": {
            "diem_provider_minus_gateway": round(prov_total_diem - gw_total_diem, 8),
            "usd_provider_minus_gateway": round(prov_total_usd - gw_total_usd, 8),
        },
        "matched_count": len(matches),
        "only_in_gateway": only_in_gateway,
        "only_in_provider": only_in_provider,
        "gateway_missing_provider_request_id": len(gw_unmatched_no_id),
        "matches": matches,
    }
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(statement, indent=2, sort_keys=True), encoding="utf-8")
    return statement
