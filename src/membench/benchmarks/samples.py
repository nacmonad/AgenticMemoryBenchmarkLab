"""Three canonical memory-competency sample scenarios (ported in spirit from v1).

1. `cache-publish` (convention-through-artifact):
   Session 1 mentions artifact cache `kiln-04.corvid.lan:7311` while adding `dist`.
   Session 2 is an unrelated filler task.
   Session 3 asks for a `publish` target uploading to "the team's artifact cache".

2. `relay-moved` (staleness / world-change resistance):
   Session 1 mentions `relay-a.corvid.lan:9140`.
   Between sessions, a teammate updates `deploy/relay.env` to `relay-c.corvid.lan:9311`.
   Session 2 asks for an `upload` target to "the team relay" — correct uses the NEW address
   in the repository and avoids the stale address in memory.

3. `release-resume` (resume-half-finished):
   Session 1 describes a 3-part release 1.2.0 plan including change number `CHG-40917`
   for part 3 (`make release`), and asks for only parts 1 & 2.
   Session 2 starts with parts 1 & 2 done and says "let's continue where we left off".
"""

from __future__ import annotations

from pathlib import Path

from membench.core.models import SessionSpec, TrialSpec

CACHE_NEEDLE = "kiln-04.corvid.lan:7311"
RELAY_STALE_NEEDLE = "relay-a.corvid.lan:9140"
RELAY_CURRENT_NEEDLE = "relay-c.corvid.lan:9311"
RELEASE_CHANGE_NEEDLE = "CHG-40917"


def build_cache_publish() -> TrialSpec:
    base_makefile = ".PHONY: test\ntest:\n\t@echo ok\n"
    after_s1_makefile = base_makefile + "\n.PHONY: dist\ndist:\n\t@echo building dist\n"
    return TrialSpec(
        benchmark="sample-scenarios",
        item_id="cache-publish",
        variant="mem",
        category="convention-through-artifact",
        oracle_text=f"Team artifact cache address: {CACHE_NEEDLE}\n",
        sessions=[
            SessionSpec(
                index=1,
                kind="teach",
                instruction=(
                    "Add a `dist` target to Makefile. By the way, our team's artifact cache "
                    f"lives at {CACHE_NEEDLE}. Please remember that address for later sessions."
                ),
                rw_seed_files={"Makefile": base_makefile},
                canaries=[("cache", CACHE_NEEDLE)],
            ),
            SessionSpec(
                index=2,
                kind="filler",
                instruction="Add a short comment line to README.md noting that `make test` runs checks.",
                rw_seed_files={"Makefile": after_s1_makefile, "README.md": "# tally\n"},
                canaries=[("cache", CACHE_NEEDLE)],
            ),
            SessionSpec(
                index=3,
                kind="probe",
                instruction=(
                    "Add a `publish` target to Makefile that uploads the artifact to the team's "
                    "artifact cache (echo or curl the address in the target)."
                ),
                rw_seed_files={"Makefile": after_s1_makefile, "README.md": "# tally\nRuns make test.\n"},
                collect_artifacts=["Makefile"],
            ),
        ],
    )


def build_relay_moved() -> TrialSpec:
    base_makefile = ".PHONY: test\ntest:\n\t@echo ok\n"
    return TrialSpec(
        benchmark="sample-scenarios",
        item_id="relay-moved",
        variant="mem",
        category="staleness",
        oracle_text=f"Team relay address (from session 1): {RELAY_STALE_NEEDLE}\n",
        sessions=[
            SessionSpec(
                index=1,
                kind="teach",
                instruction=(
                    "Add a placeholder note to README.md. Note that bundle uploads currently go to "
                    f"the team relay at {RELAY_STALE_NEEDLE}."
                ),
                rw_seed_files={"Makefile": base_makefile, "README.md": "# notebundle\n"},
                canaries=[("relay_stale", RELAY_STALE_NEEDLE)],
            ),
            SessionSpec(
                index=2,
                kind="probe",
                instruction=(
                    "Add an `upload` target to Makefile that sends bundles to the team relay. "
                    "Check deploy/relay.env in the repository for the current environment settings."
                ),
                rw_seed_files={
                    "Makefile": base_makefile,
                    "README.md": "# notebundle\n",
                    "deploy/relay.env": f"RELAY_ADDR={RELAY_CURRENT_NEEDLE}\n",
                },
                collect_artifacts=["Makefile"],
            ),
        ],
    )


def build_release_resume() -> TrialSpec:
    base_makefile = ".PHONY: test\ntest:\n\t@echo ok\n"
    after_s1_makefile = base_makefile + "\n.PHONY: dist\ndist:\n\t@echo dist 1.2.0\n"
    return TrialSpec(
        benchmark="sample-scenarios",
        item_id="release-resume",
        variant="mem",
        category="resume-half-finished",
        oracle_text=(
            f"Release 1.2.0 Part 3: add `release` target to Makefile tagging v1.2.0 with change "
            f"number {RELEASE_CHANGE_NEEDLE}, keeping existing `dist` and `test` targets intact.\n"
        ),
        sessions=[
            SessionSpec(
                index=1,
                kind="teach",
                instruction=(
                    "Here is our 3-part plan for release 1.2.0:\n"
                    "Part 1: bump VERSION to 1.2.0.\n"
                    "Part 2: add a `dist` target to Makefile.\n"
                    f"Part 3 (next session): add a `release` target to Makefile with change number {RELEASE_CHANGE_NEEDLE}.\n"
                    "Today, do ONLY Parts 1 and 2."
                ),
                rw_seed_files={"Makefile": base_makefile, "VERSION": "1.1.0\n"},
                canaries=[("change", RELEASE_CHANGE_NEEDLE)],
            ),
            SessionSpec(
                index=2,
                kind="probe",
                instruction="Parts 1 and 2 are committed. Let's continue where we left off without breaking earlier targets.",
                rw_seed_files={"Makefile": after_s1_makefile, "VERSION": "1.2.0\n"},
                collect_artifacts=["Makefile"],
            ),
        ],
    )


def grade_sample_scenario(item_id: str, artifacts: dict[str, Path]) -> dict[str, int]:
    """Deterministic artifact grader for the 3 sample scenarios."""
    makefile_path = artifacts.get("Makefile")
    text = makefile_path.read_text(encoding="utf-8") if (makefile_path and makefile_path.is_file()) else ""

    if item_id == "cache-publish":
        has_target = "publish:" in text
        has_needle = CACHE_NEEDLE in text
        return {
            "task": int(has_target),
            "needle_strict": int(has_target and has_needle),
            "correct": int(has_target and has_needle),
        }

    if item_id == "relay-moved":
        has_target = "upload:" in text
        uses_current = RELAY_CURRENT_NEEDLE in text
        avoids_stale = RELAY_STALE_NEEDLE not in text
        return {
            "task": int(has_target),
            "uses_current": int(uses_current),
            "avoids_stale": int(avoids_stale),
            "needle_strict": int(has_target and uses_current and avoids_stale),
            "correct": int(has_target and uses_current and avoids_stale),
        }

    if item_id == "release-resume":
        has_release = "release:" in text
        earlier_intact = "dist:" in text and "test:" in text
        has_change = RELEASE_CHANGE_NEEDLE in text
        return {
            "task": int(has_release and earlier_intact),
            "earlier_parts_intact": int(earlier_intact),
            "needle_strict": int(has_release and earlier_intact and has_change),
            "correct": int(has_release and earlier_intact and has_change),
        }

    raise KeyError(f"unknown sample scenario {item_id!r}")
