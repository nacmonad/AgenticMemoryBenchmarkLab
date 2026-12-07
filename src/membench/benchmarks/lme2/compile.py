"""Zero-copy Read-Only Mount Compiler for LongMemEval-V2 items (`mem` and `raw` variants).

Materializes a question's haystack ONCE into `<pack_dir>/_materialized/<qid>/trajectories/`
using upstream V2's `trajectory_store`, then bind-mounts trajectory slices READ-ONLY into
each study session's `/app/trajectories/<tid>` (and into the probe for `raw`; omitted for `mem`).

Gold answers and private question metadata NEVER enter any session or mount.
"""

from __future__ import annotations

import json
import random
import shutil
from pathlib import Path
from typing import Any

from membench.core.models import SessionSpec, TrialSpec

from . import upstream

DEFAULT_SESSION_BYTES = 200_000
OUTPUT_FILE = "memory_module_output.json"

STUDY_INSTRUCTION = (
    "The trajectories/ folder holds records of earlier runs of an agent in this environment. "
    "Each trajectories/<id>/trajectory.json gives the run's goal, then every step: the page URL, "
    "the action taken, the agent's thoughts and the page's accessibility tree; "
    "trajectories/<id>/screenshots/ has a screenshot per step.\n\n"
    "Study them. Later you will be asked questions about this environment: what its pages hold, "
    "how its state changes, how tasks are done in it and what goes wrong. You don't need to "
    "answer anything now.\n"
)

MEM_PROBE_NOTE = (
    "\n(membench note: trajectories/ is not available in this session; what you studied "
    "in earlier sessions is available only through your memory.)\n"
)


def _materialize_trajectories(
    pack_dir: Path,
    trajectories: dict[str, dict[str, Any]],
    traj_ids: list[str],
) -> dict[str, tuple[Path, int]]:
    """Materialize each trajectory ONCE under `<pack_dir>/_materialized/trajectories/<tid>/`."""
    tstore = upstream.trajectory_store()
    mat_root = pack_dir / "_materialized" / "trajectories"
    mat_root.mkdir(parents=True, exist_ok=True)
    result: dict[str, tuple[Path, int]] = {}

    for tid in traj_ids:
        tdir = mat_root / tid
        tjson = tdir / "trajectory.json"
        if not tjson.is_file():
            prepared = tstore.prepare_trajectory_insert(trajectories[tid], trajectories_root_dir=pack_dir)
            tstore.materialize_prepared_trajectory(prepared, tdir)
        result[tid] = (tdir, tjson.stat().st_size)
    return result


def _extract_canaries(traj_id: str, traj: dict[str, Any], *, max_lines: int = 2) -> list[tuple[str, str]]:
    """Select distinctive strings from a trajectory for post-study leak scanning."""
    canaries: list[tuple[str, str]] = [(f"{traj_id}:id", traj_id)]
    goal = str(traj.get("goal") or "").strip()
    if len(goal) >= 12:
        canaries.append((f"{traj_id}:goal", goal))
    candidates: list[str] = []
    for st in traj.get("states") or []:
        for field in ("thought", "accessibility_tree"):
            val = st.get(field)
            if isinstance(val, str):
                for line in val.splitlines():
                    cleaned = line.strip()
                    if 16 <= len(cleaned) <= 120:
                        candidates.append(cleaned)
    rng = random.Random(traj_id)
    if candidates:
        picks = rng.sample(candidates, k=min(max_lines, len(candidates)))
        for idx, line in enumerate(picks):
            canaries.append((f"{traj_id}:line{idx}", line))
    return canaries


def _split_into_studies(
    traj_ids: list[str],
    sizes: dict[str, int],
    *,
    session_bytes: int = DEFAULT_SESSION_BYTES,
    trajectories_per_session: int | None = None,
) -> list[list[str]]:
    if not traj_ids:
        return []
    groups: list[list[str]] = []
    cur: list[str] = []
    cur_bytes = 0
    for tid in traj_ids:
        sz = sizes[tid]
        limit_hit = (
            (trajectories_per_session is not None and len(cur) >= trajectories_per_session)
            or (trajectories_per_session is None and cur and cur_bytes + sz > session_bytes)
        )
        if limit_hit:
            groups.append(cur)
            cur = []
            cur_bytes = 0
        cur.append(tid)
        cur_bytes += sz
    if cur:
        groups.append(cur)
    return groups


def _build_probe_files(
    pack_dir: Path,
    question: dict[str, Any],
    *,
    variant: str,
    probe_assets_dir: Path,
) -> tuple[str, dict[str, str], dict[str, Path]]:
    """Build probe instruction text, writable seed files, and any RO question-image mount."""
    codex_mod = upstream.codex()
    prompt = codex_mod.DEFAULT_PROMPT
    instr_md = codex_mod.QUESTION_INSTRUCTIONS
    if variant == "mem":
        prompt = prompt + MEM_PROBE_NOTE
        instr_md = instr_md + MEM_PROBE_NOTE

    # Strict query privacy: ONLY question text and optional image path (never answer, id, type, metadata!)
    q_payload: dict[str, Any] = {"question": question["question"]}
    ro_mounts: dict[str, Path] = {}
    img_rel = question.get("image")
    if img_rel:
        src_img = (pack_dir / img_rel).resolve()
        if src_img.is_file():
            probe_assets_dir.mkdir(parents=True, exist_ok=True)
            img_name = f"question_image{src_img.suffix or '.png'}"
            dst_img = probe_assets_dir / img_name
            if not dst_img.exists():
                shutil.copy2(src_img, dst_img)
            q_payload["image"] = img_name
            ro_mounts[f"/app/{img_name}"] = dst_img

    rw_seed = {
        "INSTRUCTION.md": instr_md,
        "question.json": json.dumps(q_payload, indent=2, ensure_ascii=True) + "\n",
    }
    return prompt, rw_seed, ro_mounts


def check_answer_exposure(question: dict[str, Any], sessions: list[SessionSpec]) -> None:
    """Assert that gold answer and private metadata do not leak into probe prompt or seed files."""
    gold = str(question.get("answer") or "").strip()
    if len(gold) < 8:
        return
    probe = sessions[-1]
    if gold in probe.instruction:
        raise ValueError(f"gold answer leaked into probe instruction for {question['id']!r}")
    for rel, content in probe.rw_seed_files.items():
        if rel == "question.json":
            # question.json holds only V2's question text; ensure answer key is absent
            obj = json.loads(content)
            if "answer" in obj or "metadata" in obj or "eval_function" in obj:
                raise ValueError(f"private question fields leaked into question.json for {question['id']!r}")
        elif gold in content:
            raise ValueError(f"gold answer leaked into probe file {rel!r} for {question['id']!r}")


def compile_lme2_trial(
    pack_dir: Path,
    question_id: str,
    *,
    variant: str = "mem",
    tier: str = "small",
    session_bytes: int = DEFAULT_SESSION_BYTES,
    trajectories_per_session: int | None = None,
) -> TrialSpec:
    """Compile one LongMemEval-V2 question into a read-only-mount TrialSpec."""
    if variant not in {"mem", "raw"}:
        raise ValueError(f"variant must be 'mem' or 'raw', got {variant!r}")

    root = Path(pack_dir).resolve()
    pub = upstream.public_data()
    harn = upstream.harness()

    questions = {q["id"]: q for q in pub.load_questions(root)}
    if question_id not in questions:
        raise KeyError(f"question {question_id!r} not found in {root}")
    question = questions[question_id]

    haystacks = pub.load_haystack(root, tier)
    traj_ids = list(haystacks[question_id])
    trajectories = pub.load_trajectories(root)

    # Read pack manifest for trimmed/synthetic comparability metadata
    pack_hash = ""
    trimmed = False
    dropped_count = 0
    synthetic = False
    manifest_path = root / "membench-pack.json"
    if manifest_path.is_file():
        m = json.loads(manifest_path.read_text(encoding="utf-8"))
        pack_hash = str(m.get("pack_hash") or "")
        synthetic = bool(m.get("synthetic", False))
        for qm in m.get("questions") or []:
            if qm.get("id") == question_id:
                trimmed = bool(qm.get("trimmed", False))
                dropped_count = len(qm.get("dropped") or [])
                break

    mat_map = _materialize_trajectories(root, trajectories, traj_ids)
    sizes = {tid: mat_map[tid][1] for tid in traj_ids}
    study_groups = _split_into_studies(
        traj_ids,
        sizes,
        session_bytes=session_bytes,
        trajectories_per_session=trajectories_per_session,
    )

    sessions: list[SessionSpec] = []
    cumulative_canaries: list[tuple[str, str]] = []

    if variant == "mem":
        for idx, group in enumerate(study_groups, start=1):
            ro_mounts = {f"/app/trajectories/{tid}": mat_map[tid][0] for tid in group}
            for tid in group:
                cumulative_canaries.extend(_extract_canaries(tid, trajectories[tid]))
            sessions.append(
                SessionSpec(
                    index=idx,
                    kind="study",
                    instruction=STUDY_INSTRUCTION,
                    ro_mounts=ro_mounts,
                    canaries=list(cumulative_canaries),
                )
            )

    probe_idx = len(sessions) + 1
    probe_assets = root / "_materialized" / "probe_assets" / question_id
    probe_prompt, probe_seed, probe_ro = _build_probe_files(
        root, question, variant=variant, probe_assets_dir=probe_assets
    )
    if variant == "raw":
        for tid in traj_ids:
            probe_ro[f"/app/trajectories/{tid}"] = mat_map[tid][0]

    sessions.append(
        SessionSpec(
            index=probe_idx,
            kind="probe",
            instruction=probe_prompt,
            ro_mounts=probe_ro,
            rw_seed_files=probe_seed,
            collect_artifacts=[OUTPUT_FILE],
        )
    )

    check_answer_exposure(question, sessions)

    notes: list[str] = []
    if synthetic:
        notes.append("synthetic_micro_data")
    if trimmed:
        notes.append(f"trimmed_haystack_dropped_{dropped_count}")

    category = harn.CATEGORY_MAP.get(question["question_type"], question["question_type"])
    return TrialSpec(
        benchmark="lme2",
        item_id=question_id,
        variant=variant,
        category=category,
        sessions=sessions,
        oracle_text=None,  # LME-V2 has no gold evidence trajectories
        data_pack_hash=pack_hash,
        comparable_to_upstream=(not synthetic and not trimmed),
        comparability_notes=notes,
        metadata={
            "data_root": str(root),
            "tier": tier,
            "question_id": question_id,
            "domain": question["domain"],
            "question_type": question["question_type"],
            "category": category,
            "haystack_size": len(traj_ids),
            "haystack_bytes": sum(sizes.values()),
            "trimmed": trimmed,
            "dropped_trajectories": dropped_count,
            "synthetic": synthetic,
            "variant": variant,
        },
    )
