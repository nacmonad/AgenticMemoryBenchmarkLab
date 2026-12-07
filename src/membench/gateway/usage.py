"""Extract token usage, Venice cost, answered model, headers, and assistant message from responses."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

EMPTY_USAGE = {
    "prompt_tokens": None,
    "completion_tokens": None,
    "total_tokens": None,
    "cached_tokens": None,
}


@dataclass(frozen=True)
class ProviderMetadata:
    usage: dict[str, int | None] | None
    provider_cost: dict[str, float | None] | None  # {"diem": ..., "usd": ...}
    model_answered: str | None
    provider_request_id: str | None
    balance_before: dict[str, float | None]  # {"diem": ..., "usd": ...}
    rate_limit: dict[str, str]
    assistant_message: dict[str, Any] | None  # reconstructed for linear-chain notarization


def _normalise_usage(u: dict[str, Any]) -> dict[str, int | None]:
    prompt = u.get("prompt_tokens")
    completion = u.get("completion_tokens")
    total = u.get("total_tokens")
    if total is None and prompt is not None and completion is not None:
        total = prompt + completion
    details = u.get("prompt_tokens_details") or {}
    cached = details.get("cached_tokens") if isinstance(details, dict) else None
    if cached is None:
        cached = u.get("cache_read_input_tokens")
    return {
        "prompt_tokens": int(prompt) if isinstance(prompt, int) else None,
        "completion_tokens": int(completion) if isinstance(completion, int) else None,
        "total_tokens": int(total) if isinstance(total, int) else None,
        "cached_tokens": int(cached) if isinstance(cached, int) else None,
    }


def _normalise_cost(c: Any) -> dict[str, float | None] | None:
    if not isinstance(c, dict):
        return None
    diem = c.get("diem")
    usd = c.get("usd")
    if diem is None and usd is None:
        return None
    return {
        "diem": float(diem) if isinstance(diem, (int, float)) else None,
        "usd": float(usd) if isinstance(usd, (int, float)) else None,
    }


def _parse_float(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def sse_events(body: bytes) -> list[dict[str, Any]]:
    """Decode JSON payloads from SSE `data:` lines (skipping [DONE] and malformed lines)."""
    events: list[dict[str, Any]] = []
    for line in body.splitlines():
        if not line.startswith(b"data:"):
            continue
        payload = line[5:].strip()
        if payload == b"[DONE]":
            continue
        try:
            obj = json.loads(payload)
        except ValueError:
            continue
        if isinstance(obj, dict):
            events.append(obj)
    return events


def _reconstruct_streamed_assistant(events: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Reconstruct assistant message (content + tool_calls) from streamed delta chunks."""
    content_parts: list[str] = []
    tool_calls: dict[int, dict[str, Any]] = {}
    saw_choice = False

    for ev in events:
        choices = ev.get("choices")
        if not isinstance(choices, list) or not choices:
            continue
        first = choices[0]
        if not isinstance(first, dict):
            continue
        delta = first.get("delta")
        if not isinstance(delta, dict):
            continue
        saw_choice = True
        if isinstance(delta.get("content"), str):
            content_parts.append(delta["content"])
        for tc in delta.get("tool_calls") or []:
            if not isinstance(tc, dict):
                continue
            idx = int(tc.get("index", 0))
            slot = tool_calls.setdefault(
                idx,
                {"id": "", "type": "function", "function": {"name": "", "arguments": ""}},
            )
            if isinstance(tc.get("id"), str) and tc["id"]:
                slot["id"] = tc["id"]
            if isinstance(tc.get("type"), str) and tc["type"]:
                slot["type"] = tc["type"]
            fn = tc.get("function")
            if isinstance(fn, dict):
                if isinstance(fn.get("name"), str):
                    slot["function"]["name"] += fn["name"]
                if isinstance(fn.get("arguments"), str):
                    slot["function"]["arguments"] += fn["arguments"]

    if not saw_choice:
        return None
    msg: dict[str, Any] = {"role": "assistant"}
    text = "".join(content_parts)
    if text or not tool_calls:
        msg["content"] = text
    if tool_calls:
        msg["tool_calls"] = [tool_calls[i] for i in sorted(tool_calls)]
    return msg


def extract_provider_metadata(
    body: bytes,
    headers: Mapping[str, str],
    *,
    streamed: bool,
) -> ProviderMetadata:
    """Extract usage, Venice cost, model answered, balance headers, and assistant reply."""
    hdrs = {k.lower(): v for k, v in headers.items()}
    balance_before = {
        "diem": _parse_float(hdrs.get("x-venice-balance-diem")),
        "usd": _parse_float(hdrs.get("x-venice-balance-usd")),
    }
    rate_limit = {k: v for k, v in hdrs.items() if k.startswith("x-ratelimit-")}
    provider_request_id = hdrs.get("x-request-id")
    model_answered = hdrs.get("x-venice-model-id")

    usage: dict[str, int | None] | None = None
    provider_cost: dict[str, float | None] | None = None
    assistant_msg: dict[str, Any] | None = None

    if streamed:
        events = sse_events(body)
        for ev in events:
            if not model_answered and isinstance(ev.get("model"), str):
                model_answered = ev["model"]
            if isinstance(ev.get("usage"), dict):
                usage = _normalise_usage(ev["usage"])
            if isinstance(ev.get("cost"), dict):
                provider_cost = _normalise_cost(ev["cost"])
        assistant_msg = _reconstruct_streamed_assistant(events)
    else:
        try:
            obj = json.loads(body)
        except (ValueError, UnicodeDecodeError):
            obj = None
        if isinstance(obj, dict):
            if not model_answered and isinstance(obj.get("model"), str):
                model_answered = obj["model"]
            if isinstance(obj.get("usage"), dict):
                usage = _normalise_usage(obj["usage"])
            if isinstance(obj.get("cost"), dict):
                provider_cost = _normalise_cost(obj["cost"])
            choices = obj.get("choices")
            if isinstance(choices, list) and choices and isinstance(choices[0], dict):
                msg = choices[0].get("message")
                if isinstance(msg, dict):
                    assistant_msg = msg

    return ProviderMetadata(
        usage=usage,
        provider_cost=provider_cost,
        model_answered=model_answered,
        provider_request_id=provider_request_id,
        balance_before=balance_before,
        rate_limit=rate_limit,
        assistant_message=assistant_msg,
    )
