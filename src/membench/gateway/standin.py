"""Deterministic OpenAI/Venice stand-in provider server for offline CI and replay tests."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route as StarletteRoute

from .cassette import CassettePlayer


@dataclass(frozen=True)
class StandinReply:
    content: str = "ok"
    tool_calls: list[dict[str, Any]] | None = None
    model: str | None = None
    prompt_tokens: int = 120
    completion_tokens: int = 24
    cached_tokens: int = 0
    cost_diem: float | None = 0.0001
    cost_usd: float | None = 0.0
    status: int = 200
    error_body: dict[str, Any] | None = None
    headers: dict[str, str] = field(default_factory=dict)
    include_usage: bool = True


ReplyHandler = Callable[[dict[str, Any], dict[str, str]], StandinReply]


def _default_handler(req: dict[str, Any], _headers: dict[str, str]) -> StandinReply:
    return StandinReply(content="standin-ok", model=req.get("model"))


def _sse_chunk(payload: dict[str, Any]) -> bytes:
    return f"data: {json.dumps(payload)}\n\n".encode()


def build_standin_app(
    *,
    handler: ReplyHandler | None = None,
    cassette_path: Path | None = None,
    expected_auth: str | None = None,
    venice_headers: bool = True,
    starting_diem_balance: float = 10.0,
) -> Starlette:
    """Create an OpenAI/Venice-compatible stand-in ASGI app.

    Supports scripted callables OR deterministic cassette replay, including simulated
    Venice `cost`, `x-venice-balance-*`, `x-request-id`, and HTTP `402` responses.
    """
    player = CassettePlayer(cassette_path) if cassette_path else None
    reply_fn = handler or _default_handler
    state = {"diem_balance": starting_diem_balance, "seen_auth": []}

    async def chat_completions(request: Request) -> Response:
        auth = request.headers.get("authorization")
        state["seen_auth"].append(auth)
        if expected_auth is not None and auth != expected_auth:
            return JSONResponse(
                {"error": {"code": "AUTHENTICATION_FAILED", "message": "bad upstream auth"}},
                status_code=401,
            )

        req = await request.json()
        if player is not None:
            try:
                entry = player.lookup(req)
            except KeyError as exc:
                return JSONResponse(
                    {"error": {"type": "cassette_miss", "message": str(exc)}},
                    status_code=500,
                )
            return Response(
                content=entry.response_body,
                status_code=entry.status,
                headers=entry.headers,
                media_type=entry.content_type,
            )

        reply = reply_fn(req, dict(request.headers.items()))
        req_id = f"venice_req_{uuid.uuid4().hex[:12]}"
        headers = dict(reply.headers)
        if venice_headers:
            headers.setdefault("x-request-id", req_id)
            headers.setdefault("x-venice-balance-diem", f"{state['diem_balance']:.6f}")
            headers.setdefault("x-venice-balance-usd", "0.000000")
            headers.setdefault("x-ratelimit-remaining-requests", "99")
            if reply.model or req.get("model"):
                headers.setdefault("x-venice-model-id", str(reply.model or req.get("model")))

        if reply.status != 200:
            body = reply.error_body or {
                "error": {"code": "UPSTREAM_ERROR", "message": f"standin status {reply.status}"}
            }
            return JSONResponse(body, status_code=reply.status, headers=headers)

        if reply.cost_diem is not None:
            state["diem_balance"] = max(0.0, state["diem_balance"] - reply.cost_diem)

        model = reply.model or str(req.get("model") or "standin-model")
        usage_obj = {
            "prompt_tokens": reply.prompt_tokens,
            "completion_tokens": reply.completion_tokens,
            "total_tokens": reply.prompt_tokens + reply.completion_tokens,
            "prompt_tokens_details": {"cached_tokens": reply.cached_tokens},
        }
        cost_obj = (
            {"diem": reply.cost_diem, "usd": reply.cost_usd}
            if (reply.cost_diem is not None or reply.cost_usd is not None)
            else None
        )

        if req.get("stream"):
            chunks: list[bytes] = []
            delta: dict[str, Any] = {"role": "assistant"}
            if reply.tool_calls:
                delta["tool_calls"] = [
                    {
                        "index": i,
                        "id": tc.get("id", f"call_{i}"),
                        "type": "function",
                        "function": tc.get("function", {}),
                    }
                    for i, tc in enumerate(reply.tool_calls)
                ]
            else:
                delta["content"] = reply.content
            chunks.append(
                _sse_chunk(
                    {
                        "id": f"chatcmpl-{req_id}",
                        "object": "chat.completion.chunk",
                        "model": model,
                        "choices": [{"index": 0, "delta": delta, "finish_reason": None}],
                    }
                )
            )
            final_chunk: dict[str, Any] = {
                "id": f"chatcmpl-{req_id}",
                "object": "chat.completion.chunk",
                "model": model,
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
            }
            want_usage = bool((req.get("stream_options") or {}).get("include_usage"))
            if reply.include_usage and want_usage:
                final_chunk["usage"] = usage_obj
            if cost_obj is not None:
                final_chunk["cost"] = cost_obj
            chunks.append(_sse_chunk(final_chunk))
            chunks.append(b"data: [DONE]\n\n")
            return Response(
                content=b"".join(chunks),
                status_code=200,
                headers=headers,
                media_type="text/event-stream",
            )

        msg: dict[str, Any] = {"role": "assistant", "content": reply.content}
        if reply.tool_calls:
            msg["tool_calls"] = reply.tool_calls
        payload: dict[str, Any] = {
            "id": f"chatcmpl-{req_id}",
            "object": "chat.completion",
            "model": model,
            "choices": [{"index": 0, "message": msg, "finish_reason": "stop"}],
        }
        if reply.include_usage:
            payload["usage"] = usage_obj
        if cost_obj is not None:
            payload["cost"] = cost_obj
        return JSONResponse(payload, status_code=200, headers=headers)

    app = Starlette(
        routes=[
            StarletteRoute("/v1/chat/completions", chat_completions, methods=["POST"]),
        ]
    )
    app.state.standin = state
    return app
