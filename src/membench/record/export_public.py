"""Privacy-scrubbed public JSON snapshot exporter powering the Next.js leaderboard & forensic UI."""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from membench.memsys import default_memsys_root, list_memsys, load_memsys

from .indexer import _load_batch_grades

_HOST_PATH_RE = re.compile(r"(/home/[^/\s\"']+|/Users/[^/\s\"']+|/tmp/pytest-[^\s\"']+)")


def _scrub(text: str | None) -> str | None:
    if text is None:
        return None
    return _HOST_PATH_RE.sub("<redacted-path>", text)


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")


def export_public_snapshot(
    home: Path,
    out_dir: Path,
    *,
    db_path: Path | None = None,
    memsys_root: Path | None = None,
    daily_pool_diem: float = 10.0,
) -> dict[str, Any]:
    """Export read-only, privacy-scrubbed JSON bundles for `web/`."""
    home = Path(home).resolve()
    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    db = Path(db_path).resolve() if db_path else (home / "results.sqlite")
    if not db.is_file():
        raise FileNotFoundError(f"results.sqlite not found at {db}; run `membench index --rebuild` first")

    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row

    # 1. Leaderboard rows from v_leaderboard
    lb_rows = [dict(r) for r in conn.execute("SELECT * FROM v_leaderboard ORDER BY accuracy DESC, mean_diem ASC").fetchall()]
    cat_rows = [dict(r) for r in conn.execute("SELECT * FROM v_category_breakdown").fetchall()]
    all_trials = [dict(r) for r in conn.execute("SELECT * FROM trials ORDER BY batch_id DESC, trial_id ASC").fetchall()]
    wallet_rows = [dict(r) for r in conn.execute("SELECT * FROM wallet_epochs ORDER BY epoch_id DESC, wallet_id ASC").fetchall()]

    # Load raw grades per batch for forensic trial cards (scrubbing host paths)
    grades_cache: dict[str, dict[str, dict[str, Any]]] = {}
    for t in all_trials:
        bid = t["batch_id"]
        if bid not in grades_cache:
            grades_cache[bid] = _load_batch_grades(home / "record" / "batches" / bid)

    # 2. Export per-trial forensic cards (`trials/<trial_id>.json`)
    trials_index: list[dict[str, Any]] = []
    for t in all_trials:
        tid = t["trial_id"]
        bid = t["batch_id"]
        sess_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM sessions WHERE trial_id = ? ORDER BY session_index ASC", (tid,)
            ).fetchall()
        ]
        trial_dir = home / "record" / "batches" / bid / "trials" / tid
        enriched_sessions = []
        for s in sess_rows:
            sdir = trial_dir / f"session-{s['session_index']:02d}-{s['kind']}"
            export_txt = None
            diff_txt = None
            if (sdir / "memory-export.txt").is_file():
                export_txt = _scrub((sdir / "memory-export.txt").read_text(encoding="utf-8", errors="replace")[:16000])
            if (sdir / "memory-diff.patch").is_file():
                diff_txt = _scrub((sdir / "memory-diff.patch").read_text(encoding="utf-8", errors="replace")[:16000])
            enriched_sessions.append(
                {
                    **s,
                    "error_detail": _scrub(s.get("error_detail")),
                    "memory_export_preview": export_txt,
                    "memory_diff": diff_txt,
                }
            )

        g = grades_cache.get(bid, {}).get(tid)
        scrubbed_grade = None
        if g is not None:
            scrubbed_grade = {
                "grade_status": g.get("grade_status"),
                "grader_error": _scrub(g.get("grader_error")),
                "correct": g.get("correct"),
                "category": g.get("category"),
                "domain": g.get("domain"),
                "question_id": g.get("question_id"),
                "question_type": g.get("question_type"),
                "question_text": _scrub(g.get("question_text")),
                "eval_function": g.get("eval_function"),
                "output_valid": g.get("output_valid"),
                "output_status": g.get("output_status"),
                "memory_context_items": g.get("memory_context_items"),
                "memory_context_tokens": g.get("memory_context_tokens"),
                "context_token_counter": g.get("context_token_counter"),
                "context_token_counter_note": g.get("context_token_counter_note"),
                "spans_valid": g.get("spans_valid") or [],
                "spans_invalid": g.get("spans_invalid") or [],
                "trimmed": g.get("trimmed"),
                "comparable_to_upstream": g.get("comparable_to_upstream"),
                "reader": {
                    "model": (g.get("reader") or {}).get("model"),
                    "response_boxed": (g.get("reader") or {}).get("response_boxed"),
                    "is_unknown": (g.get("reader") or {}).get("is_unknown"),
                    "usage": (g.get("reader") or {}).get("usage"),
                },
                "judge": (
                    {
                        "model": (g.get("judge") or {}).get("model"),
                        "calls": (g.get("judge") or {}).get("calls") or [],
                    }
                    if g.get("judge")
                    else None
                ),
            }

        trial_doc = {
            **t,
            "grader_error": _scrub(t.get("grader_error")),
            "sessions": enriched_sessions,
            "grade": scrubbed_grade,
        }
        _write_json(out / "trials" / f"{tid}.json", trial_doc)
        trials_index.append(
            {
                "trial_id": tid,
                "batch_id": bid,
                "benchmark": t["benchmark"],
                "item_id": t["item_id"],
                "variant": t["variant"],
                "category": t["category"],
                "condition": t["condition"],
                "memsys_family": t["memsys_family"],
                "harness": t["harness"],
                "probe_harness": t["probe_harness"],
                "model": t["model"],
                "status": t["status"],
                "grade_status": t["grade_status"],
                "correct": t["correct"],
                "total_inference_diem": t["total_inference_diem"],
                "verification_tier": t["verification_tier"],
                "leak_clean": bool(t["leak_clean"]),
                "chain_verified": bool(t["chain_verified"]),
                "forked_from_trial": t["forked_from_trial"],
            }
        )

    # 3. Export memory system profiles (`systems/<name>.json`)
    mroot = memsys_root or default_memsys_root()
    systems_summary: list[dict[str, Any]] = []
    for name in list_memsys(mroot):
        m = load_memsys(name, root=mroot)
        sys_rows = [r for r in lb_rows if r["memsys_name"] == name]
        prof = {
            "name": m.name,
            "family": m.family,
            "description": m.manifest.description,
            "license": m.manifest.license,
            "attach": list(m.manifest.attach),
            "needs": list(m.manifest.needs),
            "calls_model": m.manifest.calls_model,
            "harnesses": sorted(m.manifest.harnesses.keys()),
            "tree_hash": m.tree_hash,
            "upstream": m.manifest.upstream,
            "leaderboard_rows": sys_rows,
        }
        _write_json(out / "systems" / f"{name}.json", prof)
        systems_summary.append(
            {
                "name": m.name,
                "family": m.family,
                "description": m.manifest.description,
                "calls_model": m.manifest.calls_model,
                "attach": list(m.manifest.attach),
                "harnesses": sorted(m.manifest.harnesses.keys()),
            }
        )

    # 4. Export per-benchmark breakdowns (`benchmarks/<benchmark>.json`)
    benchmarks_seen = sorted({r["benchmark"] for r in lb_rows} | {"lme2"})
    for bname in benchmarks_seen:
        b_cats = [r for r in cat_rows if r["benchmark"] == bname]
        b_lb = [r for r in lb_rows if r["benchmark"] == bname]
        _write_json(
            out / "benchmarks" / f"{bname}.json",
            {
                "benchmark": bname,
                "leaderboard": b_lb,
                "category_breakdown": b_cats,
            },
        )

    # 5. Export treasury & compute pool snapshot (`treasury.json`)
    total_spent_diem = round(sum(float(w["spent_diem"]) for w in wallet_rows), 6)
    total_reqs = sum(int(w["request_count"]) for w in wallet_rows)
    treasury = {
        "generated_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "network": "Base",
        "contracts": {
            "diem_token": "0xF4d97F2da56e8c3098f3a8D538DB630A2606a024",
            "vvv_token": "0xacfE6019Ed1A7Dc6f7B508C02d1b04ec88cC21bf",
            "venice_staking": "0x321b7ff75154472B18EDb199033fF4D116F340Ff",
            "vault_status": "Stage 1 Active (Zero-Custody Delegated Keys) / Stage 2 Base ERC-4626 Vault Planned",
        },
        "daily_pool_capacity_diem": daily_pool_diem,
        "total_observed_diem_spent": total_spent_diem,
        "total_observed_requests": total_reqs,
        "allocation_buckets": [
            {"name": "Standard Official Queue", "share_pct": 70, "purpose": "Equal-allocation ranked evaluations across approved memory systems"},
            {"name": "Validation & Drift Guards", "share_pct": 15, "purpose": "Random validator re-runs + daily reference drift cells"},
            {"name": "Contributor & Researcher Quota", "share_pct": 15, "purpose": "Proportional DIEM-day compute for custom ablations & new benchmarks"},
        ],
        "wallet_epochs": wallet_rows,
    }
    _write_json(out / "treasury.json", treasury)

    # 6. Master summary (`summary.json`)
    pareto_points = [
        {
            "label": f"{r['condition']} ({r['variant']})",
            "condition": r["condition"],
            "memsys_family": r["memsys_family"],
            "benchmark": r["benchmark"],
            "variant": r["variant"],
            "harness": r["harness"],
            "model": r["model"],
            "accuracy_pct": round(float(r["accuracy"] or 0.0) * 100.0, 2),
            "mean_diem": round(float(r["mean_diem"] or 0.0), 6),
            "graded_trials": int(r["graded_trials"] or 0),
            "verification_tier": r["verification_tier"],
        }
        for r in lb_rows
        if (r["graded_trials"] or 0) > 0
    ]

    summary = {
        "generated_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "stats": {
            "total_trials": len(all_trials),
            "graded_trials": sum(1 for t in all_trials if t["grade_status"] == "graded"),
            "memory_systems": len(systems_summary),
            "benchmarks": benchmarks_seen,
            "total_diem_spent": total_spent_diem,
            "daily_pool_diem": daily_pool_diem,
        },
        "leaderboard": lb_rows,
        "pareto": pareto_points,
        "category_breakdown": cat_rows,
        "systems": systems_summary,
        "trials": trials_index,
    }
    _write_json(out / "summary.json", summary)
    conn.close()
    return {"out_dir": str(out), "trials_exported": len(trials_index), "leaderboard_rows": len(lb_rows)}
