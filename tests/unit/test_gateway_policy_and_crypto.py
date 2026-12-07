"""Unit tests for Gateway v2 policy, crypto, pricing, and Venice reconciliation."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from membench.gateway.config import GatewayConfig, ModelPrice, PriceSheet, UpstreamConfig, load_gateway_config
from membench.gateway.crypto import GENESIS_HASH, Ed25519Signer, hash_chain_entry, merkle_root
from membench.gateway.policy import (
    PolicyError,
    classify_upstream_error,
    evaluate_request,
    parse_policy,
)
from membench.gateway.store import verify_hash_chain
from membench.gateway.venice import parse_venice_models_to_price_sheet, reconcile_epoch_statement


def _cfg() -> GatewayConfig:
    return GatewayConfig(
        mode="local",
        self_hosts=("gateway", "127.0.0.1"),
        upstreams={"venice": UpstreamConfig(name="venice", base_url="https://api.venice.ai/api/v1")},
        price_sheet=PriceSheet(
            version="test-v1",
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


def _policy(cfg: GatewayConfig, *, budgeted: bool = True):
    raw = {
        "allowed_hosts": ["gateway"],
        "routes": [
            {
                "name": "model",
                "kind": "openai_chat",
                "methods": ["POST"],
                "path": "/v1/chat/completions",
                "upstream": "venice",
                "models": ["z-ai-glm-5-3-flash"],
                "max_output_tokens": 4096,
            }
        ],
    }
    if budgeted:
        raw["budget"] = {"batch": "b1", "max_total_tokens": 100_000, "max_cost_usd": 1.0}
    return parse_policy(raw, cfg)


def test_parse_policy_rejects_bypass_host() -> None:
    cfg = _cfg()
    with pytest.raises(PolicyError, match="without the gateway"):
        parse_policy(
            {
                "allowed_hosts": ["gateway", "evil.example.com"],
                "routes": [
                    {
                        "kind": "openai_chat",
                        "path": "/v1/chat/completions",
                        "upstream": "venice",
                        "models": ["z-ai-glm-5-3-flash"],
                    }
                ],
            },
            cfg,
        )


def test_evaluate_policy_rules() -> None:
    cfg = _cfg()
    pol = _policy(cfg)

    # Duplicate JSON key rejected
    dup_body = b'{"model":"z-ai-glm-5-3-flash","model":"evil","messages":[]}'
    d = evaluate_request(pol, "POST", "/v1/chat/completions", dup_body)
    assert not d.allowed and d.status == 400 and d.code == "membench_bad_request"

    # Unpinned model rejected
    d = evaluate_request(
        pol,
        "POST",
        "/v1/chat/completions",
        json.dumps({"model": "other-model", "messages": []}).encode(),
    )
    assert not d.allowed and d.status == 403 and d.code == "membench_model_denied"

    # Disallowed provider parameter (venice_parameters) rejected
    d = evaluate_request(
        pol,
        "POST",
        "/v1/chat/completions",
        json.dumps(
            {
                "model": "z-ai-glm-5-3-flash",
                "messages": [],
                "venice_parameters": {"enable_web_search": "on"},
            }
        ).encode(),
    )
    assert not d.allowed and d.status == 403 and d.code == "membench_param_denied"

    # Output tokens over cap rejected
    d = evaluate_request(
        pol,
        "POST",
        "/v1/chat/completions",
        json.dumps({"model": "z-ai-glm-5-3-flash", "messages": [], "max_tokens": 99999}).encode(),
    )
    assert not d.allowed and d.status == 403 and d.code == "membench_param_denied"

    # Remote image URL rejected; inline data: URL allowed
    remote_img = {
        "model": "z-ai-glm-5-3-flash",
        "messages": [
            {"role": "user", "content": [{"type": "image_url", "image_url": {"url": "https://a.test/x.png"}}]}
        ],
    }
    d = evaluate_request(pol, "POST", "/v1/chat/completions", json.dumps(remote_img).encode())
    assert not d.allowed and d.status == 403 and d.code == "membench_param_denied"

    inline_img = {
        "model": "z-ai-glm-5-3-flash",
        "messages": [
            {
                "role": "user",
                "content": [{"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}],
            }
        ],
    }
    d = evaluate_request(
        pol, "POST", "/v1/chat/completions", json.dumps(inline_img).encode(), price_sheet=cfg.price_sheet
    )
    assert d.allowed and d.est_cost_usd > 0

    # Provider-side tool rejected
    d = evaluate_request(
        pol,
        "POST",
        "/v1/chat/completions",
        json.dumps({"model": "z-ai-glm-5-3-flash", "messages": [], "tools": [{"type": "web_search"}]}).encode(),
    )
    assert not d.allowed and d.status == 403 and d.code == "membench_tool_denied"

    # Budgeted streaming without stream_options.include_usage rejected
    d = evaluate_request(
        pol,
        "POST",
        "/v1/chat/completions",
        json.dumps({"model": "z-ai-glm-5-3-flash", "messages": [], "stream": True}).encode(),
    )
    assert not d.allowed and d.status == 400 and d.code == "membench_usage_required"


def test_model_pricing_floor_and_cache() -> None:
    mp = ModelPrice(input_per_m=1.0, output_per_m=2.0, cache_read_per_m=0.25, prompt_floor_tokens=1500)
    # 100 prompt tokens billed at 1500 floor => 1500 * 1.0 / 1e6 = 0.0015; 500 output => 0.001
    assert mp.compute_usd(prompt_tokens=100, completion_tokens=500) == pytest.approx(0.0025)
    # 2000 prompt with 1000 cached => (1000 * 1.0 + 1000 * 0.25) / 1e6 = 0.00125
    assert mp.compute_usd(prompt_tokens=2000, completion_tokens=0, cached_tokens=1000) == pytest.approx(0.00125)


def test_venice_402_classification() -> None:
    for code in ("INSUFFICIENT_BALANCE", "API_KEY_DIEM_SPEND_LIMIT_EXCEEDED", "API_KEY_USD_SPEND_LIMIT_EXCEEDED"):
        body = json.dumps({"error": {"code": code, "message": "limit"}}).encode()
        violation, up_code = classify_upstream_error(402, body)
        assert violation == "membench_allowance_exhausted"
        assert up_code == code

    violation, up_code = classify_upstream_error(500, b'{"error":{"code":"SERVER_ERROR"}}')
    assert violation is None and up_code == "SERVER_ERROR"


def test_ed25519_signed_tokens_and_hash_chain(tmp_path: Path) -> None:
    signer = Ed25519Signer.load_or_create(tmp_path / "notary.pem")
    reloaded = Ed25519Signer.load_or_create(tmp_path / "notary.pem")
    assert signer.key_id == reloaded.key_id

    tok = signer.issue_signed_token({"sid": "sess_1", "role": "agent"})
    claims = reloaded.verify_signed_token(tok)
    assert claims is not None and claims["sid"] == "sess_1"
    # Tampered token must fail verification
    assert reloaded.verify_signed_token(tok[:-2] + "XX") is None

    # Hash chain + tamper detection
    e1 = {"id": "1", "seq_no": 1, "prev_hash": GENESIS_HASH, "tokens": 10}
    e1["entry_hash"] = hash_chain_entry(GENESIS_HASH, e1)
    e2 = {"id": "2", "seq_no": 2, "prev_hash": e1["entry_hash"], "tokens": 20}
    e2["entry_hash"] = hash_chain_entry(e1["entry_hash"], e2)
    ok, _ = verify_hash_chain([e1, e2])
    assert ok
    e2_tampered = dict(e2, tokens=999)
    ok_bad, _ = verify_hash_chain([e1, e2_tampered])
    assert not ok_bad

    assert merkle_root([e1["entry_hash"], e2["entry_hash"]]) == merkle_root([e2["entry_hash"], e1["entry_hash"]])


def test_venice_price_sheet_and_reconciliation(tmp_path: Path) -> None:
    models_payload = {
        "data": [
            {
                "id": "z-ai-glm-5-3-flash",
                "model_spec": {
                    "pricing": {
                        "input": {"usd": 0.10, "diem": 0.10},
                        "output": {"usd": 0.40, "diem": 0.40},
                        "cache_input": {"usd": 0.025, "diem": 0.025},
                    }
                },
            }
        ]
    }
    sheet = parse_venice_models_to_price_sheet(models_payload, version="venice-test")
    assert sheet.price_for("z-ai-glm-5-3-flash") is not None
    assert sheet.price_for("z-ai-glm-5-3-flash").cache_read_per_m == 0.025

    gw_ledger = [
        {"id": "req_1", "provider_request_id": "v_1", "charged_diem": 0.05, "charged_usd": 0.0, "priced_cost": {"usd": 0.048}},
        {"id": "req_2", "provider_request_id": "v_2", "charged_diem": 0.03, "charged_usd": 0.0, "priced_cost": {"usd": 0.030}},
    ]
    prov_rows = [
        {"currency": "DIEM", "amount": 0.05, "inferenceDetails": {"requestId": "v_1"}},
        {"currency": "DIEM", "amount": 0.02, "inferenceDetails": {"requestId": "v_3"}},
    ]
    stmt = reconcile_epoch_statement(
        wallet_id="w1",
        epoch_id="2026-12-07",
        gateway_ledger=gw_ledger,
        provider_usage_rows=prov_rows,
        out_path=tmp_path / "stmt.json",
    )
    assert stmt["matched_count"] == 1
    assert stmt["only_in_gateway"] == ["v_2"]
    assert stmt["only_in_provider"] == ["v_3"]
    assert stmt["delta"]["diem_provider_minus_gateway"] == pytest.approx(-0.01)
    assert (tmp_path / "stmt.json").exists()


def test_load_example_gateway_config() -> None:
    cfg_path = Path(__file__).resolve().parents[2] / "configs" / "gateway.example.toml"
    cfg = load_gateway_config(cfg_path)
    assert cfg.mode == "local"
    assert "venice-main" in cfg.upstreams
    assert cfg.price_sheet.price_for("z-ai-glm-5-3-flash") is not None
