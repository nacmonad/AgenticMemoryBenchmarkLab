"""Offline synthetic LongMemEval-V2 micro data pack generator for CI and smoke tests.

Produces 3 synthetic questions covering all major scoring paths:
- `synth-web-static`: web domain, `static-environment`, with question PNG image, `norm_phrase_set_match`
- `synth-ent-gotchas`: enterprise domain, `errors-gotchas`, `llm_gotchas_checker`
- `synth-ent-abs`: enterprise domain, `dynamic-environment-abs`, `llm_abstention_checker`

Passes upstream LongMemEval-V2's `validate_public_data` without modification.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from PIL import Image

from . import upstream


def _write_png(path: Path, color: tuple[int, int, int]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", (64, 64), color=color)
    img.save(path, format="PNG")


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build_synthetic_pack(out_dir: Path) -> Path:
    """Write a complete, validated synthetic LME-V2 data pack to `out_dir`."""
    root = Path(out_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)

    # Question screenshot for synth-web-static
    q_img_rel = "question_screenshots/synth-web-static.png"
    _write_png(root / q_img_rel, (40, 110, 180))

    questions: list[dict[str, Any]] = [
        {
            "id": "synth-web-static",
            "domain": "web",
            "question_type": "static-environment",
            "question": (
                "SYNTHETIC: On the custom Magento admin dashboard shown in the screenshot, "
                "what is the exact label of the export button under Reports? Wrap in \\boxed{}."
            ),
            "image": q_img_rel,
            "answer": "Export Ledger CSV",
            "eval_function": "norm_phrase_set_match",
        },
        {
            "id": "synth-ent-gotchas",
            "domain": "enterprise",
            "question_type": "errors-gotchas",
            "question": (
                "SYNTHETIC: In ServiceNow when submitting a Hardware Loan request, clicking "
                "Submit returns a silent validation failure. What single local gotcha causes this?"
            ),
            "image": None,
            "answer": "You must select the Cost Center field under Additional Details before clicking Submit.",
            "eval_function": "llm_gotchas_checker|require_non_empty=true",
        },
        {
            "id": "synth-ent-abs",
            "domain": "enterprise",
            "question_type": "dynamic-environment-abs",
            "question": (
                "SYNTHETIC: In ServiceNow Incidents, what is the default SLA timer shown "
                "inside the 'Quantum Escalation' tab?"
            ),
            "image": None,
            "answer": "This is impossible because there is no Quantum Escalation tab in ServiceNow Incidents.",
            "eval_function": "llm_abstention_checker|require_non_empty=true",
        },
    ]

    trajectories: list[dict[str, Any]] = [
        {
            "id": "synth-traj-web-1",
            "domain": "web",
            "environment": "shopping_admin",
            "goal": "SYNTHETIC: Inspect the Magento Reports page layout",
            "start_url": "http://shop.local/admin/reports",
            "outcome": "success",
            "states": [
                {
                    "step": 0,
                    "url": "http://shop.local/admin/reports",
                    "thought": "SYNTHETIC: Opening Reports menu to check available export controls.",
                    "action": "click('nav_reports')",
                    "accessibility_tree": (
                        "RootWebArea 'Magento Admin Reports'\n"
                        "  button 'Export Ledger CSV' [bid=42]\n"
                        "  button 'Refresh Metrics' [bid=43]\n"
                    ),
                    "screenshot": "screenshots/synth-traj-web-1/0.png",
                },
                {
                    "step": 1,
                    "url": "http://shop.local/admin/reports/sales",
                    "thought": "SYNTHETIC: Confirmed Export Ledger CSV button is visible on Reports.",
                    "action": "noop()",
                    "accessibility_tree": "RootWebArea 'Sales'\n  heading 'Monthly Totals'\n",
                    "screenshot": "screenshots/synth-traj-web-1/1.png",
                },
            ],
        },
        {
            "id": "synth-traj-web-2",
            "domain": "web",
            "environment": "forum",
            "goal": "SYNTHETIC: Browse forum sidebar",
            "start_url": "http://forum.local/",
            "outcome": "success",
            "states": [
                {
                    "step": 0,
                    "url": "http://forum.local/",
                    "thought": "SYNTHETIC: Checking forum categories.",
                    "action": "scroll(0, 200)",
                    "accessibility_tree": "RootWebArea 'Forum'\n  link 'Announcements'\n",
                    "screenshot": "screenshots/synth-traj-web-2/0.png",
                }
            ],
        },
        {
            "id": "synth-traj-ent-1",
            "domain": "enterprise",
            "environment": "servicenow",
            "goal": "SYNTHETIC: Submit a Hardware Loan request in ServiceNow",
            "start_url": "http://snow.local/catalog/loan",
            "outcome": "success",
            "states": [
                {
                    "step": 0,
                    "url": "http://snow.local/catalog/loan",
                    "thought": (
                        "SYNTHETIC: Clicking Submit failed silently until I opened Additional Details "
                        "and selected the Cost Center field."
                    ),
                    "action": "select_option('cost_center', 'ENG-100')",
                    "accessibility_tree": (
                        "RootWebArea 'Hardware Loan'\n"
                        "  section 'Additional Details'\n"
                        "    combobox 'Cost Center' value='ENG-100'\n"
                        "  button 'Submit'\n"
                    ),
                    "screenshot": "screenshots/synth-traj-ent-1/0.png",
                }
            ],
        },
        {
            "id": "synth-traj-ent-2",
            "domain": "enterprise",
            "environment": "servicenow",
            "goal": "SYNTHETIC: Inspect ServiceNow Incidents tabs",
            "start_url": "http://snow.local/incidents",
            "outcome": "success",
            "states": [
                {
                    "step": 0,
                    "url": "http://snow.local/incidents",
                    "thought": "SYNTHETIC: Checking tabs on Incidents: only Notes, Related Records, and Resolution exist.",
                    "action": "click('tab_notes')",
                    "accessibility_tree": (
                        "RootWebArea 'Incidents'\n"
                        "  tablist\n"
                        "    tab 'Notes'\n"
                        "    tab 'Related Records'\n"
                        "    tab 'Resolution'\n"
                    ),
                    "screenshot": "screenshots/synth-traj-ent-2/0.png",
                }
            ],
        },
    ]

    # Materialize tiny PNG screenshots referenced by each state
    palette = [(180, 60, 60), (60, 160, 80), (160, 130, 50), (120, 70, 170)]
    for idx, tr in enumerate(trajectories):
        col = palette[idx % len(palette)]
        for st in tr["states"]:
            _write_png(root / st["screenshot"], col)

    (root / "questions.jsonl").write_text(
        "\n".join(json.dumps(q, ensure_ascii=True) for q in questions) + "\n", encoding="utf-8"
    )
    (root / "trajectories.jsonl").write_text(
        "\n".join(json.dumps(t, ensure_ascii=True) for t in trajectories) + "\n", encoding="utf-8"
    )

    haystacks = {
        "synth-web-static": ["synth-traj-web-1", "synth-traj-web-2"],
        "synth-ent-gotchas": ["synth-traj-ent-1", "synth-traj-ent-2"],
        "synth-ent-abs": ["synth-traj-ent-2", "synth-traj-ent-1"],
    }
    hs_dir = root / "haystacks"
    hs_dir.mkdir(exist_ok=True)
    (hs_dir / "lme_v2_small.json").write_text(json.dumps(haystacks, indent=2) + "\n", encoding="utf-8")

    # Validate using upstream LongMemEval-V2's own validator!
    pub = upstream.public_data()
    val_summary = pub.validate_public_data(root, tier="small", check_screenshots=True)

    # Write content-addressed pack manifest
    files_map: dict[str, str] = {}
    for p in sorted(root.rglob("*")):
        if p.is_file() and p.name != "membench-pack.json":
            files_map[p.relative_to(root).as_posix()] = _file_sha256(p)
    pack_hash = hashlib.sha256(json.dumps(files_map, sort_keys=True).encode("utf-8")).hexdigest()
    manifest = {
        "kind": "membench-lme2-datapack",
        "synthetic": True,
        "tier": "small",
        "any_trimmed": False,
        "pack_hash": pack_hash,
        "questions": [
            {
                "id": q["id"],
                "domain": q["domain"],
                "question_type": q["question_type"],
                "full_haystack_size": len(haystacks[q["id"]]),
                "kept": haystacks[q["id"]],
                "dropped": [],
                "trimmed": False,
            }
            for q in questions
        ],
        "validate_public_data": val_summary,
        "files": files_map,
    }
    (root / "membench-pack.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return root
