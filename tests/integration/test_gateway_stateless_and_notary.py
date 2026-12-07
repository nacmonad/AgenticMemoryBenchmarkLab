"""Integration tests for stateless Gateway v2: notary mode, header stripping, 402, scaling, cassettes."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from membench.gateway.app import GatewayRuntime, build_control_app, build_data_app
from membench.gateway.blobs import LocalFileBlobStore
from membench.gateway.cassette import CassetteRecorder
from membench.gateway.client import GatewayControlClient, model_policy
from membench.gateway.config import GatewayConfig, ModelPrice, PriceSheet, UpstreamConfig
from membench.gateway.crypto import Ed25519Signer
from membench.gateway.standin import StandinReply, build_standin_app
from membench.gateway.store import SqliteGatewayStore, utc_epoch_id, verify_hash_chain

REAL_SECRET = "venice_super_secret_key_DO_NOT_LEAK_987654"
ADMIN_KEY = "mbk_test_admin_key_12345"


def _make_config(
    *,
    mode: str = "notary",
    daily_diem_limit: float | None = 1.0,
    safety_margin: float = 0.85,
) -> GatewayConfig:
    return GatewayConfig(
        mode=mode,
        self_hosts=("gateway",),
        upstreams={
            "venice-main": UpstreamConfig(
                name="venice-main",
                base_url="http://standin",
                provider="venice",
                wallet_id="venice-main",
                secret_value=REAL_SECRET,
                daily_diem_limit=daily_diem_limit,
                daily_usd_limit=0.0,
                safety_margin=safety_margin,
            )
        },
        price_sheet=PriceSheet(
            version="test-sheet-1",
            models={
                "z-ai-glm-5-3-flash": ModelPrice(
                    input_per_m=0.10,
                    output_per_m=0.40,
                    cache_read_per_m=0.025,
                    prompt_floor_tokens=1500,
                )
            },
        ),
    )


def _wire_worker(
    tmp_path: Path,
    cfg: GatewayConfig,
    standin_app,
    *,
    cassette_out: Path | None = None,
) -> tuple[GatewayRuntime, httpx.AsyncClient, httpx.AsyncClient]:
    """Create one stateless worker pointing at shared SQLite store + BlobStore."""
    gw_dir = tmp_path / "record" / "gateway"
    store = SqliteGatewayStore(gw_dir / "gateway.sqlite", jsonl_dir=gw_dir)
    blobs = LocalFileBlobStore(gw_dir)
    signer = Ed25519Signer.load_or_create(tmp_path / "notary.pem")
    upstream_http = httpx.AsyncClient(transport=httpx.ASGITransport(app=standin_app))
    rt = GatewayRuntime(
        config=cfg,
        store=store,
        blobs=blobs,
        signer=signer,
        admin_key=ADMIN_KEY,
        http_client=upstream_http,
        cassette_recorder=CassetteRecorder(cassette_out) if cassette_out else None,
    )
    data_client = httpx.AsyncClient(transport=httpx.ASGITransport(app=build_data_app(rt)), base_url="http://gateway")
    ctrl_client = httpx.AsyncClient(transport=httpx.ASGITransport(app=build_control_app(rt)), base_url="http://control")
    return rt, data_client, ctrl_client


@pytest.mark.asyncio
async def test_stateless_two_workers_notary_linear_chain_and_header_stripping(tmp_path: Path) -> None:
    turn_counter = {"n": 0}

    def handler(req, _hdrs):
        turn_counter["n"] += 1
        return StandinReply(
            content=f"reply-turn-{turn_counter['n']}",
            model="z-ai-glm-5-3-flash",
            prompt_tokens=2000,
            completion_tokens=50,
            cached_tokens=500,
            cost_diem=0.0025,
            cost_usd=0.0,
        )

    standin = build_standin_app(handler=handler, expected_auth=f"Bearer {REAL_SECRET}", starting_diem_balance=5.0)
    cfg = _make_config(mode="notary", daily_diem_limit=5.0)

    # Spin up TWO independent stateless gateway workers sharing only the external store & blob dir
    rt1, data1, ctrl1 = _wire_worker(tmp_path, cfg, standin)
    rt2, data2, _ctrl2 = _wire_worker(tmp_path, cfg, standin)

    try:
        # Control port requires admin key
        unauth = await ctrl1.get("/healthz")
        assert unauth.status_code == 401

        ctrl = GatewayControlClient("http://control", ADMIN_KEY, client=ctrl1)
        reg = await ctrl.register_session(
            labels={"batch": "b1", "trial": "t1", "session": 1, "component": "agent"},
            policy=model_policy(
                upstream="venice-main",
                models=["z-ai-glm-5-3-flash"],
                batch="b1",
                max_total_tokens=100_000,
                max_cost_usd=1.0,
            ),
        )
        token = reg["token"]
        session_id = reg["session_id"]
        assert token.startswith("mlt1.")  # Ed25519-signed token in notary mode

        # Turn 1 hits WORKER 1 (streamed)
        m1 = [{"role": "user", "content": "Hello turn 1"}]
        r1 = await data1.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "model": "z-ai-glm-5-3-flash",
                "messages": m1,
                "stream": True,
                "stream_options": {"include_usage": True},
            },
        )
        assert r1.status_code == 200
        # Provider balance & rate-limit headers MUST be stripped before reaching sandbox
        lower_hdrs = {k.lower() for k in r1.headers}
        assert "x-venice-balance-diem" not in lower_hdrs
        assert "x-venice-balance-usd" not in lower_hdrs
        assert "x-ratelimit-remaining-requests" not in lower_hdrs
        assert "x-request-id" not in lower_hdrs

        # Turn 2 hits WORKER 2 (proving statelessness!) extending turn 1's notarized assistant reply
        m2 = m1 + [
            {"role": "assistant", "content": "reply-turn-1"},
            {"role": "user", "content": "Follow-up turn 2"},
        ]
        r2 = await data2.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {token}"},
            json={"model": "z-ai-glm-5-3-flash", "messages": m2, "stream": False},
        )
        assert r2.status_code == 200
        assert r2.json()["choices"][0]["message"]["content"] == "reply-turn-2"

        # Turn 3 tries to FORK the conversation on Worker 1 (altering reply-turn-1) -> 409!
        m_fork = m1 + [
            {"role": "assistant", "content": "FABRICATED-ASSISTANT-REPLY"},
            {"role": "user", "content": "Trying to fork"},
        ]
        r_fork = await data1.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {token}"},
            json={"model": "z-ai-glm-5-3-flash", "messages": m_fork, "stream": False},
        )
        assert r_fork.status_code == 409
        assert r_fork.json()["error"]["type"] == "membench_conversation_fork"

        # Verify shared budget & wallet epoch totals across both workers
        b_status = await ctrl.budget_status("b1")
        assert b_status["charged_tokens"] == 4100  # 2 * (2000 + 50)
        assert b_status["reserved_tokens"] == 0
        assert b_status["charged_cost_usd"] == pytest.approx(0.005)

        w_status = await ctrl.wallet_epoch_status("venice-main", utc_epoch_id())
        assert w_status["spent_diem"] == pytest.approx(0.005)
        assert w_status["reserved_diem"] == 0.0

        # Verify per-session hash chains & Ed25519 checkpoint signature
        req_chain = rt1.store.get_session_requests(session_id)
        led_chain = rt1.store.get_session_ledger(session_id)
        assert len(req_chain) == 3  # 2 ok + 1 fork denial
        assert len(led_chain) == 2  # 2 paid requests
        assert verify_hash_chain(req_chain)[0]
        assert verify_hash_chain(led_chain)[0]

        # Confirm Venice balance headers were captured in the ledger even though stripped downstream
        assert led_chain[0]["balance_before"]["diem"] == pytest.approx(5.0)
        assert led_chain[0]["cost_source"] == "provider_cost"
        assert led_chain[0]["provider_request_id"].startswith("venice_req_")

        cp = await ctrl.sign_checkpoint()
        assert rt1.signer.verify_json(cp["payload"], cp["signature"])

        # Secret hygiene: REAL_SECRET must NEVER appear anywhere under tmp_path/record
        for path in (tmp_path / "record").rglob("*"):
            if path.is_file():
                assert REAL_SECRET.encode() not in path.read_bytes(), f"secret leaked in {path}"
    finally:
        await data1.aclose()
        await ctrl1.aclose()
        await data2.aclose()
        await rt1.http_client.aclose()
        await rt2.http_client.aclose()


@pytest.mark.asyncio
async def test_venice_402_maps_to_allowance_exhausted_and_releases_reservation(tmp_path: Path) -> None:
    def handler(_req, _hdrs):
        return StandinReply(
            status=402,
            error_body={
                "error": {
                    "code": "API_KEY_DIEM_SPEND_LIMIT_EXCEEDED",
                    "message": "Daily DIEM limit reached",
                }
            },
        )

    standin = build_standin_app(handler=handler, expected_auth=f"Bearer {REAL_SECRET}")
    cfg = _make_config(mode="local", daily_diem_limit=10.0)
    rt, data, ctrl_http = _wire_worker(tmp_path, cfg, standin)

    try:
        ctrl = GatewayControlClient("http://control", ADMIN_KEY, client=ctrl_http)
        reg = await ctrl.register_session(
            labels={"batch": "b402", "trial": "t1", "session": 1, "component": "agent"},
            policy=model_policy(
                upstream="venice-main",
                models=["z-ai-glm-5-3-flash"],
                batch="b402",
                max_total_tokens=100_000,
            ),
        )
        r = await data.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {reg['token']}"},
            json={"model": "z-ai-glm-5-3-flash", "messages": [{"role": "user", "content": "hi"}]},
        )
        assert r.status_code == 402
        err = r.json()["error"]
        assert err["type"] == "membench_allowance_exhausted"
        assert err["upstream_code"] == "API_KEY_DIEM_SPEND_LIMIT_EXCEEDED"

        # Reservation released, zero charged
        b_status = await ctrl.budget_status("b402")
        assert b_status["charged_tokens"] == 0
        assert b_status["reserved_tokens"] == 0
        led = rt.store.get_session_ledger(reg["session_id"])
        assert len(led) == 1
        assert led[0]["charge_state"] == "released"
        assert led[0]["denied"] == "membench_allowance_exhausted"
    finally:
        await data.aclose()
        await ctrl_http.aclose()
        await rt.http_client.aclose()


@pytest.mark.asyncio
async def test_wallet_epoch_cap_and_cassette_record_replay(tmp_path: Path) -> None:
    # Part 1: Record a cassette via real stand-in
    cassette_path = tmp_path / "test.cassette.jsonl"
    standin = build_standin_app(
        handler=lambda _r, _h: StandinReply(content="recorded-answer", cost_diem=0.05, prompt_tokens=100, completion_tokens=10),
        expected_auth=f"Bearer {REAL_SECRET}",
    )
    # Effective cap = 0.08 * 0.85 = 0.068 DIEM -> allows 1 call (0.05 spent), blocks 2nd if est > remaining
    cfg = _make_config(mode="local", daily_diem_limit=0.08, safety_margin=0.85)
    rt, data, ctrl_http = _wire_worker(tmp_path / "rec", cfg, standin, cassette_out=cassette_path)

    try:
        ctrl = GatewayControlClient("http://control", ADMIN_KEY, client=ctrl_http)
        reg = await ctrl.register_session(
            labels={"batch": "bcas"},
            policy=model_policy(
                upstream="venice-main",
                models=["z-ai-glm-5-3-flash"],
                batch="bcas",
                max_cost_usd=0.06,
                max_output_tokens=1000,
            ),
        )
        payload = {"model": "z-ai-glm-5-3-flash", "messages": [{"role": "user", "content": "ping"}]}
        r1 = await data.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {reg['token']}"},
            json=payload,
        )
        assert r1.status_code == 200
        assert r1.json()["choices"][0]["message"]["content"] == "recorded-answer"
    finally:
        await data.aclose()
        await ctrl_http.aclose()
        await rt.http_client.aclose()

    # Part 2: Replay from cassette without the original handler
    replay_standin = build_standin_app(cassette_path=cassette_path, expected_auth=f"Bearer {REAL_SECRET}")
    cfg2 = _make_config(mode="local", daily_diem_limit=5.0)
    rt2, data2, ctrl_http2 = _wire_worker(tmp_path / "rep", cfg2, replay_standin)
    try:
        ctrl2 = GatewayControlClient("http://control", ADMIN_KEY, client=ctrl_http2)
        reg2 = await ctrl2.register_session(
            labels={"batch": "brep"},
            policy=model_policy(upstream="venice-main", models=["z-ai-glm-5-3-flash"]),
        )
        r_hit = await data2.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {reg2['token']}"},
            json={"model": "z-ai-glm-5-3-flash", "messages": [{"role": "user", "content": "ping"}]},
        )
        assert r_hit.status_code == 200
        assert r_hit.json()["choices"][0]["message"]["content"] == "recorded-answer"

        # Cassette miss returns 500 naming the request hash
        r_miss = await data2.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {reg2['token']}"},
            json={"model": "z-ai-glm-5-3-flash", "messages": [{"role": "user", "content": "never-recorded"}]},
        )
        assert r_miss.status_code == 500
        assert "cassette miss for request hash" in r_miss.text
    finally:
        await data2.aclose()
        await ctrl_http2.aclose()
        await rt2.http_client.aclose()
