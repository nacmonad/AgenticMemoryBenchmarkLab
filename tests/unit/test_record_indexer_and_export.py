"""Unit tests for SQLite record indexer and privacy-scrubbed public JSON exporter."""

from __future__ import annotations

import json
from pathlib import Path

from membench.gateway.store import SqliteGatewayStore
from membench.record import export_public_snapshot, rebuild_index


def test_indexer_and_public_export_scrubs_host_paths(tmp_path: Path) -> None:
    home = tmp_path / "home"
    batch = "b-idx-1"
    tid = "lme2-synth-web-static-mem__notes__abcd1234"
    tdir = home / "record" / "batches" / batch / "trials" / tid
    s1 = tdir / "session-01-study"
    s2 = tdir / "session-02-probe"
    s1.mkdir(parents=True)
    s2.mkdir(parents=True)

    # Seed gateway store with one verified hash-chained request + ledger entry
    gw_dir = home / "record" / "gateway"
    store = SqliteGatewayStore(gw_dir / "gateway.sqlite", jsonl_dir=gw_dir)
    store.register_session(
        token="mlt_test_token_1",
        session_id="sess_agent_1",
        labels={"batch": batch, "trial": tid, "component": "agent"},
        policy_dict={"allowed_hosts": ["gateway"], "routes": []},
        linear_chain=True,
    )
    store.append_request("sess_agent_1", {"id": "req_1", "status": 200, "charged_tokens": 1200})
    store.append_ledger(
        "sess_agent_1",
        {
            "id": "req_1",
            "wallet_id": "venice-main",
            "epoch_id": "2026-12-07",
            "labels": {"batch": batch, "trial": tid, "component": "agent"},
            "charged_tokens": 1200,
            "usage": {"prompt_tokens": 1000, "completion_tokens": 200, "total_tokens": 1200, "cached_tokens": 400},
            "charged_diem": 0.0042,
            "charged_usd": 0.0,
        },
    )

    (s1 / "memory-export.txt").write_text("=== NOTES.md ===\nFound at /home/secretuser/work/file.txt\n", encoding="utf-8")
    (s2 / "memory-diff.patch").write_text("--- s1\n+++ s2\n+Export Ledger CSV\n", encoding="utf-8")

    trial_doc = {
        "trial_id": tid,
        "batch_id": batch,
        "benchmark": "lme2",
        "item_id": "synth-web-static",
        "variant": "mem",
        "condition": "notes",
        "memsys_name": "notes",
        "memsys_tree_hash": "a" * 64,
        "harness": "pi",
        "probe_harness": "pi",
        "model": "z-ai-glm-5-3-flash",
        "status": "finished",
        "resume_from_session": None,
        "last_completed_snapshot": "b" * 64,
        "forked_from_trial": None,
        "forked_from_snapshot": None,
        "sandbox_kind": "docker",
        "sandbox_isolated": True,
        "sessions": [
            {
                "session_index": 1,
                "kind": "study",
                "harness": "pi",
                "status": "finished",
                "exit_code": 0,
                "input_snapshot_hash": None,
                "output_snapshot_hash": "b" * 64,
                "memory_bytes": 128,
                "memory_files": 1,
                "phase_timings": {"start_ms": 10, "harness_ms": 500, "settle_ms": 20, "export_ms": 5, "stop_ms": 5},
                "leak_report": {"clean": True, "leak": 0},
                "artifacts": {},
                "gateway_session_id": "sess_agent_1",
                "memory_gateway_session_id": None,
                "error_detail": None,
            },
            {
                "session_index": 2,
                "kind": "probe",
                "harness": "pi",
                "status": "finished",
                "exit_code": 0,
                "input_snapshot_hash": "b" * 64,
                "output_snapshot_hash": "b" * 64,
                "memory_bytes": 128,
                "memory_files": 1,
                "phase_timings": {"start_ms": 10, "harness_ms": 300, "settle_ms": 0, "export_ms": 5, "stop_ms": 5},
                "leak_report": None,
                "artifacts": {},
                "gateway_session_id": "sess_agent_1",
                "memory_gateway_session_id": None,
                "error_detail": None,
            },
        ],
    }
    (tdir / "trial-result.json").write_text(json.dumps(trial_doc), encoding="utf-8")

    gdir = home / "record" / "batches" / batch / "grades"
    gdir.mkdir(parents=True)
    (gdir / "lme2.jsonl").write_text(
        json.dumps(
            {
                "trial": tid,
                "grade_status": "graded",
                "correct": 1,
                "category": "static",
                "domain": "web",
                "question_id": "synth-web-static",
                "question_type": "static-environment",
                "question_text": "What is the export button?",
                "eval_function": "norm_phrase_set_match",
                "output_valid": 1,
                "output_status": "finished",
                "memory_context_items": 3,
                "memory_context_tokens": 500,
                "context_token_counter": "estimate",
                "trimmed": False,
                "synthetic": True,
                "comparable_to_upstream": False,
                "reader": {"model": "qwen3-5-35b-a3b", "response_boxed": "Export Ledger CSV", "is_unknown": False},
                "judge": None,
            }
        )
        + "\n",
        encoding="utf-8",
    )

    idx_info = rebuild_index(home)
    assert idx_info["trials"] == 1
    assert idx_info["sessions"] == 2

    pub_dir = tmp_path / "public-export"
    exp_info = export_public_snapshot(home, pub_dir)
    assert exp_info["trials_exported"] == 1
    assert exp_info["leaderboard_rows"] == 1

    summary = json.loads((pub_dir / "summary.json").read_text(encoding="utf-8"))
    assert summary["stats"]["graded_trials"] == 1
    assert summary["leaderboard"][0]["accuracy"] == 1.0
    assert summary["leaderboard"][0]["verification_tier"] == "Notarized"

    # Privacy scrubbing: host username path must NOT appear in exported JSON
    trial_json_txt = (pub_dir / "trials" / f"{tid}.json").read_text(encoding="utf-8")
    assert "/home/secretuser" not in trial_json_txt
    assert "<redacted-path>" in trial_json_txt
