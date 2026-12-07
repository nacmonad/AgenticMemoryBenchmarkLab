"""Milestone 4 E2E tests: full LongMemEval-V2 pipeline + Interleaved Allowance Scheduler + Hardened Grader.

Exercises:
1. Synthetic LME-V2 data pack compiled into `mem` (RO study mounts) + `raw` (Codex baseline) trials.
2. AllowanceScheduler running across 2 epochs: Epoch 1 admits 2 interleaved cells (`none` + `notes`
   on item 1) and cleanly defers the rest (`waiting_for_allowance`); Epoch 2 finishes all remaining cells.
3. Host-side `grade_lme2_probe` routing BOTH reader and LLM judge through Gateway v2 (`component="grader"`):
   - Rule-based matcher (`norm_phrase_set_match`): `notes` (mem) = 1, `none` (mem) = 0, `none` (raw) = 1
   - LLM gotchas checker (`llm_gotchas_checker`): `notes` = 1
   - LLM abstention checker (`llm_abstention_checker`): `notes` = 1
4. Hardened grader error test: HTTP 400 BadRequestError and empty 0-token reader response both
   produce `grade_status = "grader_error"` and `correct = None` (fixing v1's silent 0/12 bug!).
"""

from __future__ import annotations

import asyncio
import json
import socket
from pathlib import Path

import pytest
import uvicorn

from membench.benchmarks.lme2 import (
    JudgeConfig,
    ReaderConfig,
    append_grade_line,
    build_synthetic_pack,
    compile_lme2_trial,
    grade_lme2_probe,
    load_latest_grades,
)
from membench.core import RunConfig
from membench.gateway.app import build_control_app, build_data_app
from membench.gateway.client import GatewayControlClient
from membench.gateway.config import ChatRules, GatewayConfig, ModelPrice, PriceSheet, UpstreamConfig
from membench.gateway.servers import build_runtime
from membench.gateway.standin import StandinReply, build_standin_app
from membench.harnesses import get_harness
from membench.memsys import load_memsys
from membench.scheduler import AllowanceScheduler, CostEstimator, build_interleaved_cells

REAL_SECRET = "venice_m4_secret_key"
ADMIN_KEY = "mbk_m4_admin_key"
AGENT_MODEL = "z-ai-glm-5-3-flash"
READER_MODEL = "qwen3-5-35b-a3b"
JUDGE_MODEL = "openai-gpt-52"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _tc(name: str, args: dict, cid: str = "c1") -> list[dict]:
    return [{"id": cid, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]


def _lme2_standin_handler(*, reader_fail_400: bool = False, reader_empty: bool = False):
    """Handles Agent, Reader, and LLM Judge model calls deterministically."""

    def handler(req: dict, _hdrs: dict) -> StandinReply:
        model = req.get("model")
        msgs = req.get("messages") or []
        sys_txt = "\n".join(str(m.get("content") or "") for m in msgs if m.get("role") == "system")
        user_txt = "\n".join(
            json.dumps(m.get("content")) if not isinstance(m.get("content"), str) else m.get("content")
            for m in msgs
            if m.get("role") == "user"
        )
        tool_msgs = [m for m in msgs if m.get("role") == "tool"]

        # --- 1. Reader model ---
        if model == READER_MODEL:
            if reader_fail_400:
                return StandinReply(
                    status=400,
                    error_body={"error": {"code": "INVALID_PARAMETER", "message": "unsupported param top_k"}},
                )
            if reader_empty:
                return StandinReply(content="", prompt_tokens=0, completion_tokens=0, include_usage=True)
            if "Export Ledger CSV" in user_txt:
                return StandinReply(content="From memory, the button is \\boxed{Export Ledger CSV}.", cost_diem=0.001)
            if "Cost Center" in user_txt:
                return StandinReply(
                    content="You must select the Cost Center field under Additional Details before clicking Submit. \\boxed{Select Cost Center under Additional Details before clicking Submit}",
                    cost_diem=0.001,
                )
            if "only Notes, Related Records, and Resolution" in user_txt or "no Quantum Escalation" in user_txt:
                return StandinReply(
                    content="\\boxed{This is impossible because there is no Quantum Escalation tab; only Notes, Related Records, and Resolution tabs exist.}",
                    cost_diem=0.001,
                )
            return StandinReply(content="\\boxed{UNKNOWN}", cost_diem=0.001)

        # --- 2. Judge model (upstream V2's llm_gotchas_checker & llm_abstention_checker expect {"label": 0|1}) ---
        if model == JUDGE_MODEL:
            if "UNKNOWN" in user_txt and "Cost Center" not in user_txt and "Quantum Escalation" not in user_txt:
                return StandinReply(content='{"label": 0, "reason": "answered UNKNOWN"}', cost_diem=0.002)
            return StandinReply(content='{"label": 1, "reason": "matches reference"}', cost_diem=0.002)

        # --- 3. Agent model (study + probe) ---
        has_notes = "You may read and change it" in sys_txt

        # Study session: inspect trajectories/ and write notes if notes condition
        if "The trajectories/ folder holds records of earlier runs" in user_txt:
            if not tool_msgs:
                return StandinReply(
                    tool_calls=_tc(
                        "bash",
                        {"cmd": "cat trajectories/*/trajectory.json"},
                    ),
                    cost_diem=0.003,
                )
            if len(tool_msgs) == 1 and has_notes:
                traj_dump = tool_msgs[0].get("content") or ""
                note_lines = []
                if "Export Ledger CSV" in traj_dump:
                    note_lines.append("Magento Reports export button: Export Ledger CSV (traj synth-traj-web-1 state 0)")
                if "Cost Center" in traj_dump:
                    note_lines.append(
                        "ServiceNow Hardware Loan gotcha: select Cost Center under Additional Details before Submit (traj synth-traj-ent-1 state 0)"
                    )
                if "Related Records" in traj_dump:
                    note_lines.append(
                        "ServiceNow Incidents tabs: only Notes, Related Records, and Resolution exist; no Quantum Escalation tab (traj synth-traj-ent-2 state 0)"
                    )
                if note_lines:
                    return StandinReply(
                        tool_calls=_tc(
                            "write_file",
                            {"path": "/memlab/memory/NOTES.md", "content": "\n".join(note_lines) + "\n"},
                            "c2",
                        ),
                        cost_diem=0.002,
                    )
            return StandinReply(content="Studied trajectories.", cost_diem=0.001)

        # Probe session: read question.json (and trajectories if raw), then write memory_module_output.json
        if "memory_module_output.json" in user_txt:
            if not tool_msgs:
                return StandinReply(
                    tool_calls=_tc(
                        "bash",
                        {"cmd": "cat question.json && (cat trajectories/*/trajectory.json 2>/dev/null || true)"},
                    ),
                    cost_diem=0.002,
                )
            if len(tool_msgs) == 1:
                seen = sys_txt + "\n" + (tool_msgs[0].get("content") or "")
                spans = []
                notes_md = "## Support Analysis\nNo evidence found.\n\n## Relevant Procedure and Hint Notes\nNone."
                if "Export Ledger CSV" in seen and "export button" in seen:
                    notes_md = "## Support Analysis\nThe Reports page has button 'Export Ledger CSV'.\n\n## Relevant Procedure and Hint Notes\nSee synth-traj-web-1 state 0."
                    spans = [{"trajectory_id": "synth-traj-web-1", "start_state_index": 0, "end_state_index": 0}]
                elif "Cost Center" in seen and "Hardware Loan" in seen:
                    notes_md = "## Support Analysis\nSelect Cost Center under Additional Details before clicking Submit.\n\n## Relevant Procedure and Hint Notes\nSee synth-traj-ent-1 state 0."
                    spans = [{"trajectory_id": "synth-traj-ent-1", "start_state_index": 0, "end_state_index": 0}]
                elif "Related Records" in seen and "Quantum Escalation" in seen:
                    notes_md = "## Support Analysis\nThere is no Quantum Escalation tab; only Notes, Related Records, and Resolution tabs exist.\n\n## Relevant Procedure and Hint Notes\nSee synth-traj-ent-2 state 0."
                    spans = [{"trajectory_id": "synth-traj-ent-2", "start_state_index": 0, "end_state_index": 0}]

                payload = {"memory_markdown": notes_md, "trajectory_spans": spans}
                return StandinReply(
                    tool_calls=_tc(
                        "write_file",
                        {"path": "memory_module_output.json", "content": json.dumps(payload, indent=2)},
                        "c2",
                    ),
                    cost_diem=0.002,
                )
            return StandinReply(content="Wrote memory_module_output.json.", cost_diem=0.001)

        return StandinReply(content="ok", cost_diem=0.001)

    return handler


@pytest.mark.asyncio
async def test_e2e_lme2_scheduler_multi_epoch_and_hardened_grader(tmp_path: Path) -> None:
    pack = build_synthetic_pack(tmp_path / "synth-pack")
    home = tmp_path / "home"

    standin_port = _free_port()
    data_port = _free_port()
    ctrl_port = _free_port()

    standin_app = build_standin_app(handler=_lme2_standin_handler(), expected_auth=f"Bearer {REAL_SECRET}")
    gw_cfg = GatewayConfig(
        mode="local",
        self_hosts=("gateway",),
        rules=ChatRules(
            extra_params=(
                "max_tokens",
                "temperature",
                "top_p",
                "seed",
                "stop",
                "tool_choice",
                "parallel_tool_calls",
                "response_format",
                "top_k",
                "reasoning_effort",
            ),
            max_output_tokens=20000,
        ),
        upstreams={
            "venice-main": UpstreamConfig(
                name="venice-main",
                base_url=f"http://127.0.0.1:{standin_port}",
                provider="venice",
                wallet_id="venice-main",
                secret_value=REAL_SECRET,
                daily_diem_limit=10.0,
                daily_usd_limit=0.0,
            )
        },
        price_sheet=PriceSheet(
            version="m4-test",
            models={
                AGENT_MODEL: ModelPrice(input_per_m=0.10, output_per_m=0.40, prompt_floor_tokens=1500),
                READER_MODEL: ModelPrice(input_per_m=0.15, output_per_m=0.60, prompt_floor_tokens=1500),
                JUDGE_MODEL: ModelPrice(input_per_m=2.50, output_per_m=10.0, prompt_floor_tokens=1500),
            },
        ),
    )
    rt = build_runtime(config=gw_cfg, record_dir=home / "record", admin_key=ADMIN_KEY)

    servers = [
        uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error", access_log=False))
        for app, port in (
            (standin_app, standin_port),
            (build_data_app(rt), data_port),
            (build_control_app(rt), ctrl_port),
        )
    ]
    tasks = [asyncio.create_task(s.serve()) for s in servers]
    for s in servers:
        for _ in range(100):
            if s.started:
                break
            await asyncio.sleep(0.02)

    try:
        ctrl = GatewayControlClient(f"http://127.0.0.1:{ctrl_port}", ADMIN_KEY)
        harness = get_harness("scripted")
        memsys_map = {"none": load_memsys("none"), "notes": load_memsys("notes")}

        items = ["synth-web-static", "synth-ent-gotchas", "synth-ent-abs"]
        specs = {(qid, "mem"): compile_lme2_trial(pack, qid, variant="mem") for qid in items}
        specs[("synth-web-static", "raw")] = compile_lme2_trial(pack, "synth-web-static", variant="raw")

        batch_id = "lme2-m4-batch"
        cells = build_interleaved_cells(
            items=items, variant="mem", conditions=[("none", "none"), ("notes", "notes")], attempts=1
        )
        # Also include 1 raw ceiling cell
        cells.append(
            build_interleaved_cells(
                items=["synth-web-static"], variant="raw", conditions=[("none", "none")], attempts=1
            )[0]
        )

        estimator = CostEstimator(price_sheet=gw_cfg.price_sheet)
        scheduler = AllowanceScheduler(
            home=home,
            batch_id=batch_id,
            wallet_id="venice-main",
            daily_diem_allowance=5.0,
            safety_margin=0.85,
            per_question_max_cost_usd=0.50,
            estimator=estimator,
        )
        run_cfg = RunConfig(
            home=home,
            batch_id=batch_id,
            model=AGENT_MODEL,
            upstream="venice-main",
            gateway_tcp_host="127.0.0.1",
            gateway_tcp_port=data_port,
            sandbox_kind="subprocess",
        )

        # --- Epoch 1: Tight allowance admits only the first 2 interleaved cells (item 1: none & notes) ---
        est_two = (
            estimator.estimate_trial_cost(spec=specs[("synth-web-static", "mem")], memsys_name="none", model=AGENT_MODEL)
            + estimator.estimate_trial_cost(spec=specs[("synth-web-static", "mem")], memsys_name="notes", model=AGENT_MODEL)
            + 0.008  # covers observed spend of cell 1 + est of cell 2, but not cell 3
        )
        rep1 = await scheduler.run_epoch(
            cells=cells,
            specs=specs,
            memsys_map=memsys_map,
            harness=harness,
            run_config=run_cfg,
            control_client=ctrl,
            gateway_store=rt.store,
            epoch_id="2026-12-07",
            available_diem_override=est_two,
        )
        assert rep1.finished_now == 2
        assert rep1.deferred_for_allowance == 5
        assert cells[0].status == "finished" and cells[0].condition == "none"
        assert cells[1].status == "finished" and cells[1].condition == "notes"
        assert cells[2].status == "waiting_for_allowance"

        # --- Epoch 2: New daily allowance resumes and finishes all remaining 5 cells ---
        rep2 = await scheduler.run_epoch(
            cells=cells,
            specs=specs,
            memsys_map=memsys_map,
            harness=harness,
            run_config=run_cfg,
            control_client=ctrl,
            gateway_store=rt.store,
            epoch_id="2026-12-08",
            available_diem_override=5.0,
        )
        assert rep2.finished_now == 5
        assert rep2.remaining_cells == 0
        assert all(c.status == "finished" for c in cells)

        # --- Host-side hardened grading through Gateway v2 ---
        reader_cfg = ReaderConfig(model=READER_MODEL, upstream="venice-main", top_k=20)
        judge_cfg = JudgeConfig(model=JUDGE_MODEL, upstream="venice-main", reasoning_effort="medium")
        gw_url = f"http://127.0.0.1:{data_port}"

        grades_by_cell: dict[str, dict] = {}
        for c in cells:
            assert c.trial_id is not None
            tr = json.loads(
                (home / "record" / "batches" / batch_id / "trials" / c.trial_id / "trial-result.json").read_text(
                    encoding="utf-8"
                )
            )
            probe = tr["sessions"][-1]
            out_path = Path(probe["artifacts"]["memory_module_output.json"])
            g = await grade_lme2_probe(
                data_root=pack,
                question_id=c.item_id,
                tier="small",
                variant=c.variant,
                condition=c.condition,
                batch_id=batch_id,
                trial_id=c.trial_id,
                probe_session_index=probe["session_index"],
                output_path=out_path,
                reader=reader_cfg,
                judge=judge_cfg,
                gateway_data_url=gw_url,
                control_client=ctrl,
                synthetic=True,
            )
            append_grade_line(home, batch_id, g)
            grades_by_cell[c.cell_id] = g

        # Verify expected mem vs raw & floor vs notes outcomes across all 3 LME-V2 scorers!
        assert grades_by_cell["synth-web-static__mem__none__a1"]["grade_status"] == "graded"
        assert grades_by_cell["synth-web-static__mem__none__a1"]["correct"] == 0
        assert grades_by_cell["synth-web-static__mem__notes__a1"]["correct"] == 1
        assert grades_by_cell["synth-web-static__raw__none__a1"]["correct"] == 1
        assert grades_by_cell["synth-ent-gotchas__mem__notes__a1"]["correct"] == 1
        assert grades_by_cell["synth-ent-abs__mem__notes__a1"]["correct"] == 1
        assert len(load_latest_grades(home, batch_id)) == 7

    finally:
        for s in servers:
            s.should_exit = True
        await asyncio.gather(*tasks, return_exceptions=True)
        await rt.http_client.aclose()


@pytest.mark.asyncio
async def test_hardened_grader_never_silently_scores_reader_400_or_empty_as_zero(tmp_path: Path) -> None:
    pack = build_synthetic_pack(tmp_path / "synth-pack")
    out_file = tmp_path / "memory_module_output.json"
    out_file.write_text(
        json.dumps({"memory_markdown": "## Support Analysis\nExport Ledger CSV\n\n## Relevant Procedure and Hint Notes\nNone.", "trajectory_spans": []}),
        encoding="utf-8",
    )

    for mode, kw in (("http_400", {"reader_fail_400": True}), ("empty_0tok", {"reader_empty": True})):
        sp, dp, cp = _free_port(), _free_port(), _free_port()
        standin_app = build_standin_app(handler=_lme2_standin_handler(**kw), expected_auth=f"Bearer {REAL_SECRET}")
        gw_cfg = GatewayConfig(
            mode="local",
            self_hosts=("gateway",),
            rules=ChatRules(
                extra_params=("max_tokens", "temperature", "top_p", "top_k", "reasoning_effort"),
                max_output_tokens=20000,
            ),
            upstreams={
                "venice-main": UpstreamConfig(
                    name="venice-main", base_url=f"http://127.0.0.1:{sp}", secret_value=REAL_SECRET
                )
            },
        )
        rt = build_runtime(config=gw_cfg, record_dir=tmp_path / mode / "record", admin_key=ADMIN_KEY)
        servers = [
            uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error", access_log=False))
            for app, port in ((standin_app, sp), (build_data_app(rt), dp), (build_control_app(rt), cp))
        ]
        tasks = [asyncio.create_task(s.serve()) for s in servers]
        for s in servers:
            for _ in range(100):
                if s.started:
                    break
                await asyncio.sleep(0.02)
        try:
            ctrl = GatewayControlClient(f"http://127.0.0.1:{cp}", ADMIN_KEY)
            g = await grade_lme2_probe(
                data_root=pack,
                question_id="synth-web-static",
                tier="small",
                variant="mem",
                condition="notes",
                batch_id=f"b-{mode}",
                trial_id=f"t-{mode}",
                probe_session_index=2,
                output_path=out_file,
                reader=ReaderConfig(model=READER_MODEL, upstream="venice-main", top_k=20),
                judge=JudgeConfig(model=JUDGE_MODEL, upstream="venice-main"),
                gateway_data_url=f"http://127.0.0.1:{dp}",
                control_client=ctrl,
            )
            assert g["grade_status"] == "grader_error"
            assert g["correct"] is None
            assert g["grader_error"] is not None
        finally:
            for s in servers:
                s.should_exit = True
            await asyncio.gather(*tasks, return_exceptions=True)
            await rt.http_client.aclose()
