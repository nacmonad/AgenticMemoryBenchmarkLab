"""Resumable, stall-detecting, SHA-256 verified LongMemEval-V2 data pack builder.

Fixes v1's flaky-download hang by downloading multi-GB HF files with HTTP Range resume,
stall detection, and retries, and caching content-addressed packs outside trial runs.
"""

from __future__ import annotations

import hashlib
import json
import random
import shutil
import tarfile
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

import httpx

from . import upstream

HF_REPO_ID = "xiaowu0162/longmemeval-v2"


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def resumable_download(
    url: str,
    dest: Path,
    *,
    headers: dict[str, str] | None = None,
    stall_timeout_sec: float = 30.0,
    max_retries: int = 8,
) -> Path:
    """Download a large file with HTTP Range resume and stall-abort recovery."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")

    for attempt in range(1, max_retries + 1):
        existing = part.stat().st_size if part.exists() else 0
        req_headers = dict(headers or {})
        if existing > 0:
            req_headers["Range"] = f"bytes={existing}-"

        timeout = httpx.Timeout(connect=20.0, read=stall_timeout_sec, write=30.0, pool=20.0)
        try:
            with (
                httpx.Client(timeout=timeout, follow_redirects=True) as client,
                client.stream("GET", url, headers=req_headers) as resp,
            ):
                    if resp.status_code == 416:
                        # Already complete
                        part.replace(dest)
                        return dest
                    resp.raise_for_status()
                    mode = "ab" if (existing > 0 and resp.status_code == 206) else "wb"
                    with open(part, mode) as out:
                        for chunk in resp.iter_bytes(chunk_size=1024 * 1024):
                            if chunk:
                                out.write(chunk)
            part.replace(dest)
            return dest
        except (httpx.HTTPError, OSError) as exc:
            if attempt >= max_retries:
                raise RuntimeError(f"download failed after {max_retries} attempts for {url}: {exc}") from exc
            time.sleep(min(2.0 * attempt, 15.0))
    return dest


def extract_needed_screenshots(tar_gz_path: Path, needed_traj_ids: set[str], out_root: Path) -> int:
    """Extract only screenshots belonging to `needed_traj_ids` from a multi-GB .tar.gz bundle."""
    extracted = 0
    with tarfile.open(tar_gz_path, mode="r:gz") as tf:
        for member in tf:
            if not member.isfile():
                continue
            parts = Path(member.name).parts
            # Match `<traj_id>/<step>.png` or `screenshots/<traj_id>/<step>.png`
            traj_id = None
            rel_tail: Path | None = None
            for i, part in enumerate(parts):
                if part in needed_traj_ids and i + 1 < len(parts):
                    traj_id = part
                    rel_tail = Path(*parts[i + 1 :])
                    break
            if traj_id is None or rel_tail is None:
                continue
            target = (out_root / "screenshots" / traj_id / rel_tail).resolve()
            if (out_root / "screenshots").resolve() not in target.parents:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            fobj = tf.extractfile(member)
            if fobj is not None:
                target.write_bytes(fobj.read())
                extracted += 1
    return extracted


def build_subset_pack(
    *,
    data_root: Path,
    out_dir: Path,
    tier: str = "small",
    questions_count: int = 3,
    domain: str = "both",  # "web" | "enterprise" | "both"
    max_trajectories: int | None = None,
    seed: int = 0,
    check_screenshots: bool = True,
) -> Path:
    """Extract a validated, SHA-256 content-addressed subset pack from a local LME-V2 data root."""
    src = Path(data_root).resolve()
    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)

    pub = upstream.public_data()
    all_questions = pub.load_questions(src)
    all_haystacks = pub.load_haystack(src, tier)
    all_trajs = pub.load_trajectories(src)

    # Filter by domain
    allowed_domains = {"web", "enterprise"} if domain == "both" else {domain}
    candidates = [q for q in all_questions if q.get("domain") in allowed_domains and q["id"] in all_haystacks]

    # Measure haystack byte size per question so we prefer smallest haystacks within each type
    traj_sizes = {tid: len(json.dumps(t).encode("utf-8")) for tid, t in all_trajs.items()}

    def _hs_bytes(qid: str) -> int:
        return sum(traj_sizes.get(tid, 0) for tid in all_haystacks[qid])

    by_type: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for q in candidates:
        by_type[q["question_type"]].append(q)
    for qlist in by_type.values():
        qlist.sort(key=lambda q: (_hs_bytes(q["id"]), q["id"]))

    rng = random.Random(seed)
    type_order = sorted(by_type.keys())
    rng.shuffle(type_order)

    selected: list[dict[str, Any]] = []
    used_ids: set[str] = set()
    want_domain_idx = 0
    dom_cycle = ["web", "enterprise"] if domain == "both" else [domain]

    while len(selected) < questions_count:
        progressed = False
        for qtype in type_order:
            if len(selected) >= questions_count:
                break
            preferred_dom = dom_cycle[want_domain_idx % len(dom_cycle)]
            pool = [q for q in by_type[qtype] if q["id"] not in used_ids]
            if not pool:
                continue
            pick = next((q for q in pool if q["domain"] == preferred_dom), pool[0])
            selected.append(pick)
            used_ids.add(pick["id"])
            want_domain_idx += 1
            progressed = True
        if not progressed:
            break

    # Build subset haystacks (recording trimming honestly)
    sub_haystacks: dict[str, list[str]] = {}
    q_meta: list[dict[str, Any]] = []
    needed_trajs: set[str] = set()
    any_trimmed = False

    for q in selected:
        qid = q["id"]
        full_hs = list(all_haystacks[qid])
        if max_trajectories is not None and len(full_hs) > max_trajectories:
            kept = full_hs[:max_trajectories]
            dropped = full_hs[max_trajectories:]
            trimmed = True
            any_trimmed = True
        else:
            kept = full_hs
            dropped = []
            trimmed = False
        sub_haystacks[qid] = kept
        needed_trajs.update(kept)
        q_meta.append(
            {
                "id": qid,
                "domain": q["domain"],
                "question_type": q["question_type"],
                "full_haystack_size": len(full_hs),
                "kept": kept,
                "dropped": dropped,
                "trimmed": trimmed,
            }
        )

    # Write questions.jsonl, trajectories.jsonl, haystack file, and copy needed images/screenshots
    (out / "questions.jsonl").write_text(
        "\n".join(json.dumps(q, ensure_ascii=True) for q in selected) + "\n", encoding="utf-8"
    )
    kept_trajs = [all_trajs[tid] for tid in sorted(needed_trajs) if tid in all_trajs]
    (out / "trajectories.jsonl").write_text(
        "\n".join(json.dumps(t, ensure_ascii=True) for t in kept_trajs) + "\n", encoding="utf-8"
    )
    hs_dir = out / "haystacks"
    hs_dir.mkdir(exist_ok=True)
    (hs_dir / f"lme_v2_{tier}.json").write_text(json.dumps(sub_haystacks, indent=2) + "\n", encoding="utf-8")

    for q in selected:
        img = q.get("image")
        if img and (src / img).is_file():
            dst = out / img
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src / img, dst)

    if check_screenshots:
        for tr in kept_trajs:
            for st in tr.get("states") or []:
                sc = st.get("screenshot")
                if sc and (src / sc).is_file():
                    dst = out / sc
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src / sc, dst)

    val_summary = pub.validate_public_data(out, tier=tier, check_screenshots=check_screenshots)

    files_map: dict[str, str] = {}
    for p in sorted(out.rglob("*")):
        if p.is_file() and p.name != "membench-pack.json":
            files_map[p.relative_to(out).as_posix()] = _file_sha256(p)
    pack_hash = hashlib.sha256(json.dumps(files_map, sort_keys=True).encode("utf-8")).hexdigest()

    manifest = {
        "kind": "membench-lme2-datapack",
        "synthetic": False,
        "source_data_root": str(src),
        "tier": tier,
        "any_trimmed": any_trimmed,
        "pack_hash": pack_hash,
        "selection": {
            "questions": questions_count,
            "domain": domain,
            "tier": tier,
            "max_trajectories": max_trajectories,
            "seed": seed,
            "check_screenshots": check_screenshots,
        },
        "questions": q_meta,
        "validate_public_data": val_summary,
        "files": files_map,
    }
    (out / "membench-pack.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return out


def validate_pack(pack_dir: Path, *, tier: str = "small", check_screenshots: bool = True) -> dict[str, Any]:
    """Verify SHA-256 hashes in membench-pack.json (if present) and run upstream V2's validator."""
    root = Path(pack_dir).resolve()
    manifest_path = root / "membench-pack.json"
    if manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        for rel, expected_sha in (manifest.get("files") or {}).items():
            target = root / rel
            if not target.is_file():
                raise ValueError(f"data pack missing file listed in manifest: {rel}")
            actual = _file_sha256(target)
            if actual != expected_sha:
                raise ValueError(f"SHA-256 mismatch for {rel}: expected {expected_sha}, got {actual}")
    pub = upstream.public_data()
    return pub.validate_public_data(root, tier=tier, check_screenshots=check_screenshots)
