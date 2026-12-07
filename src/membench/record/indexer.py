"""Deterministic SQLite indexer rebuilding `results.sqlite` solely from immutable `record/`."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from membench.gateway.store import SqliteGatewayStore, verify_hash_chain
from membench.memsys import default_memsys_root, load_memsys


def _load_schema() -> str:
    return (Path(__file__).parent / "schema.sql").read_text(encoding="utf-8")


def _load_batch_grades(batch_dir: Path) -> dict[str, dict[str, Any]]:
    latest: dict[str, dict[str, Any]] = {}
    grades_dir = batch_dir / "grades"
    if not grades_dir.is_dir():
        return latest
    for f in sorted(grades_dir.glob("*.jsonl")):
        for line in f.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            tid = obj.get("trial")
            if isinstance(tid, str):
                latest[tid] = obj
    return latest


def _resolve_memsys_family(memsys_name: str, memsys_root: Path | None) -> str:
    try:
        m = load_memsys(memsys_name, root=memsys_root)
        return m.family
    except Exception:  # noqa: BLE001
        return memsys_name


def _verification_tier(trial: dict[str, Any], chain_verified: bool) -> str:
    if trial.get("verification_tier") in {"Official", "Notarized", "Self-Reported"}:
        return str(trial["verification_tier"])
    if bool(trial.get("sandbox_isolated")) and chain_verified:
        return "Notarized"
    return "Self-Reported"


def rebuild_index(
    home: Path,
    *,
    db_path: Path | None = None,
    memsys_root: Path | None = None,
) -> dict[str, Any]:
    """Rebuild disposable `results.sqlite` from scratch from `home/record/`."""
    home = Path(home).resolve()
    record_dir = home / "record"
    out_db = Path(db_path).resolve() if db_path else (home / "results.sqlite")
    tmp_db = out_db.with_suffix(".sqlite.tmp")
    if tmp_db.exists():
        tmp_db.unlink()

    gw_db = record_dir / "gateway" / "gateway.sqlite"
    gw_store = SqliteGatewayStore(gw_db) if gw_db.is_file() else None

    # Pre-index gateway ledger entries by (trial_id, component) & session hash chain status
    ledger_by_trial: dict[str, list[dict[str, Any]]] = {}
    chain_ok_by_session: dict[str, tuple[bool, str]] = {}
    wallet_epoch_counts: dict[tuple[str, str], int] = {}

    if gw_store is not None:
        with gw_store._connect() as gconn:
            for row in gconn.execute("SELECT session_id, req_chain_head FROM sessions").fetchall():
                sid = row["session_id"]
                reqs = gw_store.get_session_requests(sid)
                ok, _ = verify_hash_chain(reqs)
                chain_ok_by_session[sid] = (ok, row["req_chain_head"])
            for row in gconn.execute("SELECT record_json FROM ledger_log").fetchall():
                le = json.loads(row["record_json"])
                labels = le.get("labels") or {}
                tid = labels.get("trial")
                if isinstance(tid, str):
                    ledger_by_trial.setdefault(tid, []).append(le)
                wid, eid = le.get("wallet_id"), le.get("epoch_id")
                if wid and eid:
                    wallet_epoch_counts[(wid, eid)] = wallet_epoch_counts.get((wid, eid), 0) + 1

    conn = sqlite3.connect(tmp_db)
    conn.executescript(_load_schema())

    # Copy wallet_epochs snapshot
    if gw_store is not None:
        with gw_store._connect() as gconn:
            for row in gconn.execute("SELECT * FROM wallet_epochs").fetchall():
                wid, eid = row["wallet_id"], row["epoch_id"]
                conn.execute(
                    """
                    INSERT OR REPLACE INTO wallet_epochs
                    (wallet_id, epoch_id, spent_diem, reserved_diem, spent_usd, reserved_usd, request_count)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        wid,
                        eid,
                        float(row["spent_diem"]),
                        float(row["reserved_diem"]),
                        float(row["spent_usd"]),
                        float(row["reserved_usd"]),
                        wallet_epoch_counts.get((wid, eid), 0),
                    ),
                )

    batches_dir = record_dir / "batches"
    indexed_trials = 0
    indexed_sessions = 0
    mroot = memsys_root or default_memsys_root()

    if batches_dir.is_dir():
        for batch_dir in sorted(batches_dir.iterdir()):
            if not batch_dir.is_dir():
                continue
            grades = _load_batch_grades(batch_dir)
            trials_dir = batch_dir / "trials"
            if not trials_dir.is_dir():
                continue

            for tdir in sorted(trials_dir.iterdir()):
                tfile = tdir / "trial-result.json"
                if not tfile.is_file():
                    continue
                tr = json.loads(tfile.read_text(encoding="utf-8"))
                tid = tr["trial_id"]
                sessions = tr.get("sessions") or []

                # Aggregate spend across agent / memory / grader components from gateway ledger
                agent_tok = mem_tok = grd_tok = cached_tok = 0
                agent_diem = mem_diem = grd_diem = 0.0
                for le in ledger_by_trial.get(tid, []):
                    comp = (le.get("labels") or {}).get("component") or "agent"
                    toks = int(le.get("charged_tokens") or 0)
                    cached = int((le.get("usage") or {}).get("cached_tokens") or 0)
                    money = float(le.get("charged_diem") or 0.0) + float(le.get("charged_usd") or 0.0)
                    cached_tok += cached
                    if comp == "memory":
                        mem_tok += toks
                        mem_diem += money
                    elif comp == "grader":
                        grd_tok += toks
                        grd_diem += money
                    else:
                        agent_tok += toks
                        agent_diem += money

                # Per-session rows + leak & chain integrity
                all_leaks_clean = True
                all_chains_ok = len(sessions) > 0
                max_mem_bytes = 0
                max_mem_files = 0

                for s in sessions:
                    lr = s.get("leak_report")
                    s_leak_clean = True if lr is None else bool(lr.get("clean", True))
                    if not s_leak_clean:
                        all_leaks_clean = False

                    gsid = s.get("gateway_session_id")
                    chain_head = None
                    if gsid and gsid in chain_ok_by_session:
                        ok, head = chain_ok_by_session[gsid]
                        chain_head = head
                        if not ok:
                            all_chains_ok = False
                    elif gsid:
                        all_chains_ok = False

                    mb = int(s.get("memory_bytes") or 0)
                    mf = int(s.get("memory_files") or 0)
                    max_mem_bytes = max(max_mem_bytes, mb)
                    max_mem_files = max(max_mem_files, mf)

                    pt = s.get("phase_timings") or {}
                    conn.execute(
                        """
                        INSERT OR REPLACE INTO sessions (
                            trial_id, session_index, kind, harness, status, exit_code,
                            input_snapshot_hash, output_snapshot_hash, memory_bytes, memory_files,
                            start_ms, harness_ms, settle_ms, export_ms, stop_ms,
                            leak_clean, gateway_session_id, memory_gateway_session_id,
                            chain_head, error_detail
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            tid,
                            int(s["session_index"]),
                            str(s["kind"]),
                            str(s["harness"]),
                            str(s["status"]),
                            int(s["exit_code"]),
                            s.get("input_snapshot_hash"),
                            s.get("output_snapshot_hash"),
                            mb,
                            mf,
                            int(pt.get("start_ms", 0)),
                            int(pt.get("harness_ms", 0)),
                            int(pt.get("settle_ms", 0)),
                            int(pt.get("export_ms", 0)),
                            int(pt.get("stop_ms", 0)),
                            1 if s_leak_clean else 0,
                            gsid,
                            s.get("memory_gateway_session_id"),
                            chain_head,
                            s.get("error_detail"),
                        ),
                    )
                    indexed_sessions += 1

                g = grades.get(tid)
                grade_status = g.get("grade_status") if g else (
                    "awaiting_grade" if tr.get("status") == "finished" else None
                )
                category = (g.get("category") if g else None) or tr.get("category") or "default"
                comparable = int(bool(g.get("comparable_to_upstream"))) if g else 0
                trimmed = int(bool(g.get("trimmed"))) if g else 0
                synthetic = int(bool(g.get("synthetic"))) if g else 0

                conn.execute(
                    """
                    INSERT OR REPLACE INTO trials (
                        trial_id, batch_id, benchmark, item_id, variant, category,
                        condition, memsys_name, memsys_family, memsys_tree_hash,
                        harness, probe_harness, model, status, verification_tier,
                        comparable_to_upstream, trimmed, synthetic,
                        sandbox_kind, sandbox_isolated, forked_from_trial, forked_from_snapshot,
                        resume_from_session, last_completed_snapshot, session_count,
                        leak_clean, chain_verified,
                        agent_tokens, memory_tokens, grader_tokens, cached_tokens,
                        agent_diem, memory_diem, grader_diem, total_inference_diem,
                        max_memory_bytes, max_memory_files,
                        grade_status, grader_error, correct, output_valid, is_unknown,
                        memory_context_items, reader_model, judge_model, context_token_counter
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        tid,
                        tr["batch_id"],
                        tr["benchmark"],
                        tr["item_id"],
                        tr["variant"],
                        category,
                        tr["condition"],
                        tr["memsys_name"],
                        _resolve_memsys_family(tr["memsys_name"], mroot),
                        tr.get("memsys_tree_hash") or "",
                        tr["harness"],
                        tr.get("probe_harness") or tr["harness"],
                        tr["model"],
                        tr["status"],
                        _verification_tier(tr, all_chains_ok),
                        comparable,
                        trimmed,
                        synthetic,
                        tr.get("sandbox_kind") or "unknown",
                        1 if tr.get("sandbox_isolated") else 0,
                        tr.get("forked_from_trial"),
                        tr.get("forked_from_snapshot"),
                        tr.get("resume_from_session"),
                        tr.get("last_completed_snapshot"),
                        len(sessions),
                        1 if all_leaks_clean else 0,
                        1 if all_chains_ok else 0,
                        agent_tok,
                        mem_tok,
                        grd_tok,
                        cached_tok,
                        round(agent_diem, 8),
                        round(mem_diem, 8),
                        round(grd_diem, 8),
                        round(agent_diem + mem_diem, 8),
                        max_mem_bytes,
                        max_mem_files,
                        grade_status,
                        g.get("grader_error") if g else None,
                        g.get("correct") if g else None,
                        g.get("output_valid") if g else None,
                        1 if (g and (g.get("reader") or {}).get("is_unknown")) else 0,
                        int(g.get("memory_context_items") or 0) if g else 0,
                        (g.get("reader") or {}).get("model") if g else None,
                        (g.get("judge") or {}).get("model") if (g and g.get("judge")) else None,
                        g.get("context_token_counter") if g else None,
                    ),
                )
                indexed_trials += 1

    conn.commit()
    conn.close()
    tmp_db.replace(out_db)
    return {"db_path": str(out_db), "trials": indexed_trials, "sessions": indexed_sessions}
