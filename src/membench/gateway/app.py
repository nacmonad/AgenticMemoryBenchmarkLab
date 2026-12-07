"""Strictly stateless Starlette ASGI applications for Gateway v2 (data plane & control plane).

Workers hold zero mutable state in RAM: all sessions, atomic budget/allowance reservations,
linear conversation turn locks, and per-session hash chains live in `GatewayStore`, while
request/response bodies live content-addressed in `BlobStore`.
"""

from __future__ import annotations

import hmac
import secrets
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route as StarletteRoute

from .blobs import BlobStore
from .config import GatewayConfig, should_strip_response_header
from .crypto import (
    SIGNED_TOKEN_PREFIX,
    Ed25519Signer,
    generate_opaque_token,
    sha256_hex,
    token_prefix,
)
from .policy import (
    PolicyError,
    classify_upstream_error,
    evaluate_request,
    hash_messages,
    parse_policy,
)
from .store import GatewayStore, SessionRecord, utc_epoch_id, utc_now_iso
from .usage import EMPTY_USAGE, extract_provider_metadata

HOP_BY_HOP_REQUEST_HEADERS = frozenset(
    {
        "host",
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailers",
        "transfer-encoding",
        "upgrade",
        "content-length",
        "authorization",
    }
)


@dataclass
class GatewayRuntime:
    """Immutable shared dependencies for stateless gateway handlers."""

    config: GatewayConfig
    store: GatewayStore
    blobs: BlobStore
    signer: Ed25519Signer
    admin_key: str
    http_client: httpx.AsyncClient
    cassette_recorder: Any | None = None  # optional CassetteRecorder hook


def _openai_error(status: int, code: str, message: str, *, extra: dict[str, Any] | None = None) -> JSONResponse:
    err: dict[str, Any] = {"type": code, "code": code, "message": message}
    if extra:
        err.update(extra)
    return JSONResponse({"error": err}, status_code=status)


def _bearer_token(request: Request) -> str | None:
    auth = request.headers.get("authorization") or ""
    if not auth.lower().startswith("bearer "):
        return None
    tok = auth[7:].strip()
    return tok or None


def _new_request_id() -> str:
    return f"req_{int(time.time() * 1000)}_{uuid.uuid4().hex[:10]}"


def _authenticate_session(rt: GatewayRuntime, token: str | None) -> SessionRecord | None:
    if not token:
        return None
    if token.startswith(SIGNED_TOKEN_PREFIX):
        claims = rt.signer.verify_signed_token(token)
        if claims is None:
            return None
        exp = claims.get("exp")
        if isinstance(exp, (int, float)) and time.time() > exp:
            return None
    return rt.store.get_session(token)


def _compute_money(
    *,
    rt: GatewayRuntime,
    model: str | None,
    usage: dict[str, int | None] | None,
    provider_cost: dict[str, float | None] | None,
    est_prompt: int,
    est_output: int,
    usage_estimated: bool,
    status: int,
) -> tuple[dict[str, float] | None, float, float, str]:
    """Return (priced_cost, charged_diem, charged_usd, cost_source)."""
    priced: dict[str, float] | None = None
    mp = rt.config.price_sheet.price_for(model) if model else None
    if mp is not None:
        if usage is not None and usage.get("prompt_tokens") is not None:
            p_tok = usage["prompt_tokens"] or 0
            c_tok = usage["completion_tokens"] or 0
            cached = usage["cached_tokens"] or 0
            p_usd = mp.compute_usd(p_tok, c_tok, cached_tokens=cached)
            priced = {"usd": p_usd, "diem": p_usd}
        elif usage_estimated:
            p_usd = mp.estimate_max_usd(est_prompt, est_output)
            priced = {"usd": p_usd, "diem": p_usd}

    if provider_cost is not None:
        diem = float(provider_cost.get("diem") or 0.0)
        usd = float(provider_cost.get("usd") or 0.0)
        return priced, diem, usd, "provider_cost"

    if status == 200 and priced is not None:
        src = "priced_estimate" if usage_estimated else "price_sheet"
        return priced, priced["diem"], 0.0, src

    return priced, 0.0, 0.0, "none"


def build_data_app(rt: GatewayRuntime) -> Starlette:
    """Build the stateless OpenAI-compatible data-plane ASGI app."""

    async def handle_proxy(request: Request) -> Response:
        ts_start = utc_now_iso()
        t0 = time.monotonic()
        req_id = _new_request_id()
        token = _bearer_token(request)
        session = _authenticate_session(rt, token)

        if session is None:
            rt.store.append_request(
                "unauthenticated",
                {
                    "id": req_id,
                    "ts_start": ts_start,
                    "ts_end": utc_now_iso(),
                    "token_prefix": token_prefix(token) if token else None,
                    "labels": {},
                    "route": None,
                    "method": request.method,
                    "path": request.url.path,
                    "model": None,
                    "stream": None,
                    "status": 401,
                    "denied": "membench_unknown_session",
                    "usage": EMPTY_USAGE,
                    "request_body": None,
                    "response_body": None,
                    "upstream": None,
                    "latency_ms": int((time.monotonic() - t0) * 1000),
                    "budget_batch": None,
                    "request_bytes": 0,
                    "charged_tokens": 0,
                    "usage_missing": True,
                    "usage_estimated": False,
                },
            )
            return _openai_error(401, "membench_unknown_session", "no active session for this token")

        # Read body with strict size bound
        chunks: list[bytes] = []
        total_bytes = 0
        too_large = False
        async for chunk in request.stream():
            total_bytes += len(chunk)
            if total_bytes > rt.config.max_body_bytes:
                too_large = True
                break
            chunks.append(chunk)

        if too_large:
            rt.store.append_request(
                session.session_id,
                {
                    "id": req_id,
                    "ts_start": ts_start,
                    "ts_end": utc_now_iso(),
                    "token_prefix": session.token_prefix,
                    "labels": session.labels,
                    "route": None,
                    "method": request.method,
                    "path": request.url.path,
                    "model": None,
                    "stream": None,
                    "status": 413,
                    "denied": "membench_body_too_large",
                    "usage": EMPTY_USAGE,
                    "request_body": None,
                    "response_body": None,
                    "upstream": None,
                    "latency_ms": int((time.monotonic() - t0) * 1000),
                    "budget_batch": (session.policy_dict.get("budget") or {}).get("batch"),
                    "request_bytes": total_bytes,
                    "charged_tokens": 0,
                    "usage_missing": True,
                    "usage_estimated": False,
                },
            )
            return _openai_error(
                413,
                "membench_body_too_large",
                f"request body exceeded {rt.config.max_body_bytes} bytes",
            )

        body = b"".join(chunks)
        policy = parse_policy(session.policy_dict, rt.config)
        decision = evaluate_request(
            policy,
            request.method,
            request.url.path,
            body,
            rules=rt.config.rules,
            price_sheet=rt.config.price_sheet,
        )

        def _log_denial(status: int, code: str, message: str, *, route_name: str | None = None) -> JSONResponse:
            req_ref = None
            if rt.store.try_consume_body_quota(
                session.token_hash, len(body), rt.config.max_stored_bytes_per_session
            ):
                req_ref = rt.blobs.put(body, ext="req")
            rt.store.append_request(
                session.session_id,
                {
                    "id": req_id,
                    "ts_start": ts_start,
                    "ts_end": utc_now_iso(),
                    "token_prefix": session.token_prefix,
                    "labels": session.labels,
                    "route": route_name or (decision.route.name if decision.route else None),
                    "method": request.method,
                    "path": request.url.path,
                    "model": decision.model,
                    "stream": decision.stream,
                    "status": status,
                    "denied": code,
                    "usage": EMPTY_USAGE,
                    "request_body": req_ref,
                    "response_body": None,
                    "upstream": decision.route.upstream if decision.route else None,
                    "latency_ms": int((time.monotonic() - t0) * 1000),
                    "budget_batch": policy.budget.batch if policy.budget else None,
                    "request_bytes": len(body),
                    "charged_tokens": 0,
                    "usage_missing": True,
                    "usage_estimated": False,
                },
            )
            return _openai_error(status, code, message)

        if not decision.allowed or decision.route is None:
            return _log_denial(decision.status, decision.code or "membench_denied", decision.message)

        route = decision.route
        upstream = rt.config.upstreams.get(route.upstream)
        if upstream is None:
            return _log_denial(502, "membench_upstream_missing", f"upstream {route.upstream!r} missing")

        # Enforce linear conversation chain atomically in store when enabled
        linear_enabled = rt.config.should_enforce_linear_chain(session.linear_chain)
        linear_locked = False
        linear_turn_index = 0
        messages_list: list[dict[str, Any]] = []
        if linear_enabled:
            raw_msgs = (decision.parsed_request or {}).get("messages")
            if not isinstance(raw_msgs, list) or not raw_msgs:
                return _log_denial(400, "membench_bad_request", "linear session requires non-empty messages list")
            messages_list = raw_msgs
            prefix_hash: str | None = None
            if session.turn_index > 0 and len(messages_list) >= session.last_messages_count:
                prefix_hash = hash_messages(messages_list[: session.last_messages_count])
            ok, linear_turn_index, err_msg = rt.store.begin_linear_turn(
                token_hash=session.token_hash,
                messages_count=len(messages_list),
                prefix_hash_at_prev_len=prefix_hash,
            )
            if not ok:
                return _log_denial(409, "membench_conversation_fork", err_msg)
            linear_locked = True

        # Atomic reservation for batch budget + wallet daily epoch allowance
        epoch_id = utc_epoch_id()
        res = rt.store.reserve_spend(
            budget_key=policy.budget.batch if policy.budget else None,
            max_total_tokens=policy.budget.max_total_tokens if policy.budget else None,
            max_cost_usd=policy.budget.max_cost_usd if policy.budget else None,
            wallet_id=upstream.wallet_id,
            epoch_id=epoch_id,
            wallet_diem_limit=upstream.daily_diem_limit,
            wallet_usd_limit=upstream.daily_usd_limit,
            wallet_safety_margin=upstream.safety_margin,
            est_tokens=decision.est_total_tokens,
            est_cost_usd=decision.est_cost_usd,
        )
        if not res.ok or res.reservation_id is None:
            if linear_locked:
                rt.store.finish_linear_turn(
                    token_hash=session.token_hash,
                    turn_index=linear_turn_index,
                    next_messages_count=None,
                    next_expected_prefix_hash=None,
                    succeeded=False,
                )
            return _log_denial(res.denial_status, res.denial_code or "membench_budget_exhausted", res.denial_message)

        reservation_id = res.reservation_id

        # Build upstream headers (replacing Authorization, dropping hop-by-hop)
        fwd_headers: dict[str, str] = {}
        for k, v in request.headers.items():
            if k.lower() in HOP_BY_HOP_REQUEST_HEADERS:
                continue
            fwd_headers[k] = v
        secret = upstream.resolve_secret()
        if secret is not None:
            fwd_headers[upstream.auth_header] = f"{upstream.auth_prefix}{secret}"

        target_url = f"{upstream.base_url}{request.url.path}"
        if request.url.query:
            target_url += f"?{request.url.query}"

        def _finalize(
            *,
            status: int,
            resp_headers: dict[str, str],
            resp_body: bytes,
            denied: str | None = None,
            upstream_error_code: str | None = None,
        ) -> None:
            meta = extract_provider_metadata(resp_body, resp_headers, streamed=bool(decision.stream))
            usage = meta.usage
            usage_missing = usage is None
            usage_estimated = False
            if status == 200 and usage is not None and usage.get("total_tokens") is not None:
                charged_tokens = int(usage["total_tokens"] or 0)
            elif status == 200:
                charged_tokens = decision.est_total_tokens
                usage_estimated = True
            else:
                charged_tokens = 0

            priced_cost, charged_diem, charged_usd, cost_source = _compute_money(
                rt=rt,
                model=decision.model,
                usage=usage,
                provider_cost=meta.provider_cost,
                est_prompt=decision.est_prompt_tokens,
                est_output=decision.est_output_tokens,
                usage_estimated=usage_estimated,
                status=status,
            )

            charge_state = "settled" if (status == 200 and not usage_estimated) else (
                "estimated" if usage_estimated else "released"
            )
            rt.store.settle_spend(
                reservation_id=reservation_id,
                actual_tokens=charged_tokens,
                actual_diem=charged_diem,
                actual_usd=charged_usd,
                state=charge_state,
            )

            if linear_locked:
                if status == 200 and meta.assistant_message is not None:
                    extended = list(messages_list) + [meta.assistant_message]
                    rt.store.finish_linear_turn(
                        token_hash=session.token_hash,
                        turn_index=linear_turn_index,
                        next_messages_count=len(extended),
                        next_expected_prefix_hash=hash_messages(extended),
                        succeeded=True,
                    )
                else:
                    rt.store.finish_linear_turn(
                        token_hash=session.token_hash,
                        turn_index=linear_turn_index,
                        next_messages_count=None,
                        next_expected_prefix_hash=None,
                        succeeded=False,
                    )

            # Store verbatim bodies within per-session quota
            req_ref: str | None = None
            resp_ref: str | None = None
            body_not_stored = False
            total_blob = len(body) + len(resp_body)
            if rt.store.try_consume_body_quota(
                session.token_hash, total_blob, rt.config.max_stored_bytes_per_session
            ):
                req_ref = rt.blobs.put(body, ext="req")
                resp_ref = rt.blobs.put(resp_body, ext="resp")
            else:
                body_not_stored = True

            ts_end = utc_now_iso()
            latency_ms = int((time.monotonic() - t0) * 1000)

            rt.store.append_request(
                session.session_id,
                {
                    "id": req_id,
                    "ts_start": ts_start,
                    "ts_end": ts_end,
                    "token_prefix": session.token_prefix,
                    "labels": session.labels,
                    "route": route.name,
                    "method": request.method,
                    "path": request.url.path,
                    "model": decision.model,
                    "model_answered": meta.model_answered,
                    "stream": decision.stream,
                    "status": status,
                    "denied": denied,
                    "upstream_error_code": upstream_error_code,
                    "provider_request_id": meta.provider_request_id,
                    "usage": usage or EMPTY_USAGE,
                    "request_body": req_ref,
                    "response_body": resp_ref,
                    "body_not_stored": body_not_stored,
                    "upstream": route.upstream,
                    "wallet_id": upstream.wallet_id,
                    "epoch_id": epoch_id,
                    "latency_ms": latency_ms,
                    "budget_batch": policy.budget.batch if policy.budget else None,
                    "request_bytes": len(body),
                    "response_bytes": len(resp_body),
                    "charged_tokens": charged_tokens,
                    "usage_missing": usage_missing,
                    "usage_estimated": usage_estimated,
                },
            )

            rt.store.append_ledger(
                session.session_id,
                {
                    "id": req_id,
                    "ts": ts_end,
                    "reservation_id": reservation_id,
                    "charge_state": charge_state,
                    "labels": session.labels,
                    "upstream": route.upstream,
                    "wallet_id": upstream.wallet_id,
                    "epoch_id": epoch_id,
                    "model_requested": decision.model,
                    "model_answered": meta.model_answered,
                    "provider_request_id": meta.provider_request_id,
                    "price_version": rt.config.price_sheet.version,
                    "usage": usage or EMPTY_USAGE,
                    "usage_estimated": usage_estimated,
                    "charged_tokens": charged_tokens,
                    "provider_cost": meta.provider_cost,
                    "priced_cost": priced_cost,
                    "charged_diem": charged_diem,
                    "charged_usd": charged_usd,
                    "cost_source": cost_source,
                    "balance_before": meta.balance_before,
                    "rate_limit": meta.rate_limit,
                    "status": status,
                    "denied": denied,
                    "upstream_error_code": upstream_error_code,
                },
            )

            if rt.cassette_recorder is not None and status == 200 and decision.parsed_request is not None:
                rt.cassette_recorder.record(
                    request_json=decision.parsed_request,
                    status=status,
                    content_type=resp_headers.get("content-type", "application/json"),
                    response_body=resp_body,
                )

        # Forward to upstream
        try:
            upstream_req = rt.http_client.build_request(
                request.method,
                target_url,
                headers=fwd_headers,
                content=body,
                timeout=upstream.timeout_seconds,
            )
            upstream_resp = await rt.http_client.send(upstream_req, stream=True)
        except httpx.HTTPError as exc:
            _finalize(
                status=502,
                resp_headers={},
                resp_body=str(exc).encode("utf-8"),
                denied="membench_upstream_error",
            )
            return _openai_error(502, "membench_upstream_error", f"upstream request failed: {exc}")

        raw_resp_headers = dict(upstream_resp.headers.items())
        downstream_headers = {
            k: v
            for k, v in raw_resp_headers.items()
            if not should_strip_response_header(k) and k.lower() != "content-length"
        }

        if upstream_resp.status_code != 200:
            err_body = await upstream_resp.aread()
            await upstream_resp.aclose()
            violation, upstream_code = classify_upstream_error(upstream_resp.status_code, err_body)
            _finalize(
                status=upstream_resp.status_code,
                resp_headers=raw_resp_headers,
                resp_body=err_body,
                denied=violation,
                upstream_error_code=upstream_code,
            )
            if violation == "membench_allowance_exhausted":
                return _openai_error(
                    402,
                    "membench_allowance_exhausted",
                    f"upstream allowance exhausted ({upstream_code or 'HTTP 402'})",
                    extra={"upstream_code": upstream_code},
                )
            return Response(
                content=err_body,
                status_code=upstream_resp.status_code,
                headers=downstream_headers,
                media_type=raw_resp_headers.get("content-type"),
            )

        if decision.stream:
            collected: list[bytes] = []

            async def _stream_gen() -> AsyncIterator[bytes]:
                try:
                    async for chunk in upstream_resp.aiter_bytes():
                        collected.append(chunk)
                        yield chunk
                finally:
                    await upstream_resp.aclose()
                    _finalize(
                        status=upstream_resp.status_code,
                        resp_headers=raw_resp_headers,
                        resp_body=b"".join(collected),
                    )

            return StreamingResponse(
                _stream_gen(),
                status_code=upstream_resp.status_code,
                headers=downstream_headers,
                media_type=raw_resp_headers.get("content-type", "text/event-stream"),
            )

        resp_body = await upstream_resp.aread()
        await upstream_resp.aclose()
        _finalize(
            status=upstream_resp.status_code,
            resp_headers=raw_resp_headers,
            resp_body=resp_body,
        )
        return Response(
            content=resp_body,
            status_code=upstream_resp.status_code,
            headers=downstream_headers,
            media_type=raw_resp_headers.get("content-type", "application/json"),
        )

    return Starlette(
        routes=[
            StarletteRoute("/{path:path}", handle_proxy, methods=["GET", "POST", "PUT", "PATCH", "DELETE"]),
        ]
    )


def build_control_app(rt: GatewayRuntime) -> Starlette:
    """Build the authenticated control-plane ASGI app (sessions, budgets, checkpoints)."""

    def _require_admin(request: Request) -> JSONResponse | None:
        tok = _bearer_token(request)
        if not tok or not hmac.compare_digest(tok, rt.admin_key):
            return _openai_error(401, "membench_control_unauthorized", "invalid or missing admin key")
        return None

    async def healthz(request: Request) -> Response:
        if err := _require_admin(request):
            return err
        return JSONResponse(
            {
                "status": "ok",
                "mode": rt.config.mode,
                "signer_key_id": rt.signer.key_id,
                "signer_public_key": rt.signer.public_key_b64(),
                "price_version": rt.config.price_sheet.version,
                "upstreams": sorted(rt.config.upstreams.keys()),
            }
        )

    async def create_session(request: Request) -> Response:
        if err := _require_admin(request):
            return err
        try:
            body = await request.json()
        except ValueError:
            return _openai_error(400, "membench_bad_request", "body must be JSON")
        if not isinstance(body, dict):
            return _openai_error(400, "membench_bad_request", "body must be an object")

        labels = body.get("labels") or {}
        if not isinstance(labels, dict):
            return _openai_error(400, "membench_bad_request", "labels must be an object")

        try:
            policy = parse_policy(body.get("policy") or {}, rt.config)
        except PolicyError as exc:
            return _openai_error(400, "membench_policy_invalid", str(exc))

        session_id = str(body.get("session_id") or f"sess_{uuid.uuid4().hex[:16]}")
        linear_chain = rt.config.should_enforce_linear_chain(policy.linear_chain)

        provided_token = body.get("token")
        if provided_token:
            token = str(provided_token)
        elif rt.config.should_issue_signed_tokens():
            claims: dict[str, Any] = {
                "sid": session_id,
                "labels": labels,
                "linear_chain": linear_chain,
                "iat": int(time.time()),
            }
            if isinstance(body.get("ttl_seconds"), (int, float)) and body["ttl_seconds"] > 0:
                claims["exp"] = int(time.time() + body["ttl_seconds"])
            token = rt.signer.issue_signed_token(claims)
        else:
            token = generate_opaque_token()

        rec = rt.store.register_session(
            token=token,
            session_id=session_id,
            labels=labels,
            policy_dict=policy.to_dict(),
            linear_chain=linear_chain,
        )
        return JSONResponse(
            {
                "token": token,
                "session_id": rec.session_id,
                "token_prefix": rec.token_prefix,
                "linear_chain": rec.linear_chain,
                "registered_at": rec.created_at,
            },
            status_code=201,
        )

    async def list_sessions(request: Request) -> Response:
        if err := _require_admin(request):
            return err
        active_only = request.query_params.get("all") != "1"
        sessions = rt.store.list_sessions(active_only=active_only)
        return JSONResponse(
            {
                "sessions": [
                    {
                        "session_id": s.session_id,
                        "token_prefix": s.token_prefix,
                        "labels": s.labels,
                        "linear_chain": s.linear_chain,
                        "created_at": s.created_at,
                        "revoked_at": s.revoked_at,
                        "turn_index": s.turn_index,
                        "req_seq": s.req_seq,
                        "req_chain_head": s.req_chain_head,
                        "ledger_seq": s.ledger_seq,
                        "ledger_chain_head": s.ledger_chain_head,
                    }
                    for s in sessions
                ]
            }
        )

    async def delete_session(request: Request) -> Response:
        if err := _require_admin(request):
            return err
        token = request.path_params["token"]
        revoked = rt.store.revoke_session(token)
        if not revoked:
            return _openai_error(404, "membench_unknown_session", "session not found or already revoked")
        return JSONResponse({"revoked": True, "token_hash": sha256_hex(token)})

    async def get_budget(request: Request) -> Response:
        if err := _require_admin(request):
            return err
        batch = request.path_params["batch"]
        return JSONResponse(rt.store.get_budget_status(batch))

    async def get_wallet_epoch(request: Request) -> Response:
        if err := _require_admin(request):
            return err
        wallet_id = request.path_params["wallet_id"]
        epoch_id = request.path_params["epoch_id"]
        return JSONResponse(rt.store.get_wallet_epoch_status(wallet_id, epoch_id))

    async def sign_checkpoint(request: Request) -> Response:
        if err := _require_admin(request):
            return err
        cp = rt.store.sign_checkpoint(rt.signer)
        return JSONResponse(cp)

    return Starlette(
        routes=[
            StarletteRoute("/healthz", healthz, methods=["GET"]),
            StarletteRoute("/sessions", create_session, methods=["POST"]),
            StarletteRoute("/sessions", list_sessions, methods=["GET"]),
            StarletteRoute("/sessions/{token:path}", delete_session, methods=["DELETE"]),
            StarletteRoute("/budgets/{batch:path}", get_budget, methods=["GET"]),
            StarletteRoute("/wallets/{wallet_id}/epochs/{epoch_id}", get_wallet_epoch, methods=["GET"]),
            StarletteRoute("/checkpoints/sign", sign_checkpoint, methods=["POST"]),
        ]
    )


def ensure_admin_key(path: Path | None = None, env_var: str = "MEMBENCH_GATEWAY_ADMIN_KEY") -> str:
    """Resolve admin key from env or key file (creating 0600 key file if absent)."""
    import os

    val = os.environ.get(env_var)
    if val:
        if path is not None:
            _write_secret_file(path, val)
        return val
    if path is not None and path.exists():
        return path.read_text(encoding="utf-8").strip()
    key = f"mbk_{secrets.token_urlsafe(32)}"
    if path is not None:
        _write_secret_file(path, key)
    return key


def _write_secret_file(path: Path, secret: str) -> None:
    import os

    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, (secret + "\n").encode("utf-8"))
    finally:
        os.close(fd)
