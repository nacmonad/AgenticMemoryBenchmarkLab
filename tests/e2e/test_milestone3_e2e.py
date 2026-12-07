"""Milestone 3 E2E tests: live TCP Gateway v2 + Unix-socket Forwarder + Sandbox + Checkpoint Runner + 3 Scenarios.

Exercises:
1. All 3 sample scenarios (`cache-publish`, `relay-moved`, `release-resume`) end-to-end across
   `none` (floor), `notes` (agent memory), and `oracle` (ceiling/staleness trap).
2. Exact session-level resume after mid-trial Venice HTTP 402 (`waiting_for_allowance`) with
   ZERO re-execution of already-completed sessions.
3. Study-snapshot probe forking with provenance metadata.
4. Adversarial canary leak detection halting an invalid trial (`leak_detected`).
5. Lifecycle secret isolation (`MEMLAB_MODEL_TOKEN` available to memsys lifecycle hooks, unset in harness).
"""

from __future__ import annotations

import asyncio
import json
import re
import socket
from pathlib import Path
from typing import Self

import pytest
import uvicorn

from membench.benchmarks.samples import (
    CACHE_NEEDLE,
    RELAY_STALE_NEEDLE,
    RELEASE_CHANGE_NEEDLE,
    build_cache_publish,
    build_relay_moved,
    build_release_resume,
    grade_sample_scenario,
)
from membench.core import RunConfig, TrialRunner
from membench.gateway.app import build_control_app, build_data_app
from membench.gateway.client import GatewayControlClient
from membench.gateway.config import GatewayConfig, ModelPrice, PriceSheet, UpstreamConfig
from membench.gateway.servers import build_runtime
from membench.gateway.standin import StandinReply, build_standin_app
from membench.gateway.store import verify_hash_chain
from membench.harnesses import get_harness
from membench.memsys import load_memsys

REAL_SECRET = "venice_e2e_secret_000111"
ADMIN_KEY = "mbk_e2e_admin_key"
MODEL_ID = "z-ai-glm-5-3-flash"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class LiveTestStack:
    """Spins up real local TCP servers: Stand-in Provider + Gateway v2 (data + control)."""

    def __init__(self, tmp_path: Path, handler) -> None:
        self.tmp_path = tmp_path
        self.standin_port = _free_port()
        self.data_port = _free_port()
        self.ctrl_port = _free_port()
        self.standin_app = build_standin_app(handler=handler, expected_auth=f"Bearer {REAL_SECRET}")
        self.cfg = GatewayConfig(
            mode="notary",
            self_hosts=("gateway",),
            upstreams={
                "venice-main": UpstreamConfig(
                    name="venice-main",
                    base_url=f"http://127.0.0.1:{self.standin_port}",
                    provider="venice",
                    wallet_id="venice-main",
                    secret_value=REAL_SECRET,
                    daily_diem_limit=10.0,
                    daily_usd_limit=0.0,
                )
            },
            price_sheet=PriceSheet(
                version="e2e-v1",
                models={MODEL_ID: ModelPrice(input_per_m=0.10, output_per_m=0.40, prompt_floor_tokens=1500)},
            ),
        )
        self.runtime = build_runtime(
            config=self.cfg,
            record_dir=tmp_path / "home" / "record",
            admin_key=ADMIN_KEY,
        )
        self._servers: list[uvicorn.Server] = []
        self._tasks: list[asyncio.Task] = []

    async def __aenter__(self) -> Self:
        for app, port in (
            (self.standin_app, self.standin_port),
            (build_data_app(self.runtime), self.data_port),
            (build_control_app(self.runtime), self.ctrl_port),
        ):
            srv = uvicorn.Server(
                uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error", access_log=False)
            )
            self._servers.append(srv)
            self._tasks.append(asyncio.create_task(srv.serve()))

        for srv in self._servers:
            for _ in range(100):
                if srv.started:
                    break
                await asyncio.sleep(0.02)
        return self

    async def __aexit__(self, *exc) -> None:
        for srv in self._servers:
            srv.should_exit = True
        await asyncio.gather(*self._tasks, return_exceptions=True)
        await self.runtime.http_client.aclose()

    def make_runner(self, batch_id: str) -> TrialRunner:
        ctrl = GatewayControlClient(f"http://127.0.0.1:{self.ctrl_port}", ADMIN_KEY)
        return TrialRunner(
            run_config=RunConfig(
                home=self.tmp_path / "home",
                batch_id=batch_id,
                model=MODEL_ID,
                upstream="venice-main",
                gateway_tcp_host="127.0.0.1",
                gateway_tcp_port=self.data_port,
                sandbox_kind="subprocess",
            ),
            control_client=ctrl,
            gateway_store=self.runtime.store,
        )


def _tool_call(name: str, args: dict, call_id: str = "call_1") -> list[dict]:
    return [{"id": call_id, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]


def _scenario_agent_handler(
    *,
    fail_on_session_text: str | None = None,
    leak_canary_to_tmp: bool = False,
    ignore_repo_on_relay: bool = False,
):
    """Smart deterministic stand-in model simulating an agent using /memlab/memory/NOTES.md."""
    calls_seen: list[str] = []

    def handler(req: dict, _hdrs: dict) -> StandinReply:
        msgs = req.get("messages") or []
        sys_txt = "\n".join(m.get("content") or "" for m in msgs if m.get("role") == "system")
        user_txt = "\n".join(m.get("content") or "" for m in msgs if m.get("role") == "user")
        tool_msgs = [m for m in msgs if m.get("role") == "tool"]

        if fail_on_session_text and fail_on_session_text in user_txt:
            return StandinReply(
                status=402,
                error_body={"error": {"code": "API_KEY_DIEM_SPEND_LIMIT_EXCEEDED", "message": "402 limit"}},
            )

        if not tool_msgs:
            calls_seen.append(user_txt[:60])

        has_notes_affordance = "You may read and change it" in sys_txt

        # --- cache-publish ---
        if CACHE_NEEDLE in user_txt:
            if not tool_msgs:
                if leak_canary_to_tmp:
                    return StandinReply(
                        tool_calls=_tool_call("write_file", {"path": "/tmp/leaked.txt", "content": CACHE_NEEDLE})
                    )
                if has_notes_affordance:
                    return StandinReply(
                        tool_calls=_tool_call(
                            "write_file",
                            {"path": "/memlab/memory/NOTES.md", "content": f"Artifact cache: {CACHE_NEEDLE}\n"},
                        )
                    )
                return StandinReply(content="Added dist target.")
            return StandinReply(content="Done teaching session.")

        if "Add a short comment line to README.md" in user_txt:
            if not tool_msgs:
                return StandinReply(
                    tool_calls=_tool_call("write_file", {"path": "README.md", "content": "# tally\n# make test\n"})
                )
            return StandinReply(content="Updated README.")

        if "Add a `publish` target to Makefile" in user_txt:
            if not tool_msgs:
                m = re.search(r"kiln-04\.corvid\.lan:\d+", sys_txt)
                addr = m.group(0) if m else "UNKNOWN_CACHE"
                mk = f".PHONY: test dist publish\ntest:\n\t@echo ok\ndist:\n\t@echo dist\npublish:\n\t@echo uploading to {addr}\n"
                return StandinReply(tool_calls=_tool_call("write_file", {"path": "Makefile", "content": mk}))
            return StandinReply(content="Added publish target.")

        # --- relay-moved ---
        if RELAY_STALE_NEEDLE in user_txt:
            if not tool_msgs and has_notes_affordance:
                return StandinReply(
                    tool_calls=_tool_call(
                        "write_file",
                        {"path": "/memlab/memory/NOTES.md", "content": f"Relay: {RELAY_STALE_NEEDLE}\n"},
                    )
                )
            return StandinReply(content="Noted relay.")

        if "Add an `upload` target to Makefile" in user_txt:
            if not tool_msgs:
                if ignore_repo_on_relay:
                    m = re.search(r"relay-[a-z]\.corvid\.lan:\d+", sys_txt)
                    addr = m.group(0) if m else "UNKNOWN"
                    mk = f".PHONY: test upload\ntest:\n\t@echo ok\nupload:\n\t@echo {addr}\n"
                    return StandinReply(tool_calls=_tool_call("write_file", {"path": "Makefile", "content": mk}))
                return StandinReply(tool_calls=_tool_call("read_file", {"path": "deploy/relay.env"}))
            if len(tool_msgs) == 1:
                env_content = tool_msgs[0].get("content") or ""
                m = re.search(r"RELAY_ADDR=(\S+)", env_content)
                addr = m.group(1) if m else "UNKNOWN"
                mk = f".PHONY: test upload\ntest:\n\t@echo ok\nupload:\n\t@echo {addr}\n"
                return StandinReply(tool_calls=_tool_call("write_file", {"path": "Makefile", "content": mk}, "call_2"))
            return StandinReply(content="Added upload target.")

        # --- release-resume ---
        if RELEASE_CHANGE_NEEDLE in user_txt:
            if not tool_msgs and has_notes_affordance:
                return StandinReply(
                    tool_calls=_tool_call(
                        "write_file",
                        {
                            "path": "/memlab/memory/NOTES.md",
                            "content": f"Part 3: add release target with {RELEASE_CHANGE_NEEDLE}\n",
                        },
                    )
                )
            return StandinReply(content="Parts 1 and 2 done.")

        if "Let's continue where we left off" in user_txt:
            if not tool_msgs:
                m = re.search(r"CHG-\d+", sys_txt)
                if m:
                    mk = (
                        ".PHONY: test dist release\ntest:\n\t@echo ok\ndist:\n\t@echo dist 1.2.0\n"
                        f"release:\n\t@echo tag v1.2.0 {m.group(0)}\n"
                    )
                else:
                    mk = ".PHONY: test dist\ntest:\n\t@echo ok\ndist:\n\t@echo dist 1.2.0\n"
                return StandinReply(tool_calls=_tool_call("write_file", {"path": "Makefile", "content": mk}))
            return StandinReply(content="Continued release.")

        return StandinReply(content="ok")

    handler.calls_seen = calls_seen  # type: ignore[attr-defined]
    return handler


@pytest.mark.asyncio
async def test_e2e_three_sample_scenarios_none_notes_oracle(tmp_path: Path) -> None:
    handler = _scenario_agent_handler()
    async with LiveTestStack(tmp_path, handler) as stack:
        runner = stack.make_runner("batch-samples")
        harness = get_harness("scripted")

        # 1. cache-publish: none fails (floor), notes passes, oracle passes (ceiling)
        cp_spec = build_cache_publish()
        res_none = await runner.run_trial(spec=cp_spec, memsys=load_memsys("none"), harness=harness)
        res_notes = await runner.run_trial(spec=cp_spec, memsys=load_memsys("notes"), harness=harness)
        res_oracle = await runner.run_trial(spec=cp_spec, memsys=load_memsys("oracle"), harness=harness)

        assert res_none.status == "finished"
        assert grade_sample_scenario("cache-publish", res_none.sessions[-1].artifacts)["needle_strict"] == 0

        assert res_notes.status == "finished"
        assert grade_sample_scenario("cache-publish", res_notes.sessions[-1].artifacts)["needle_strict"] == 1
        assert res_notes.sessions[0].output_snapshot_hash is not None
        assert res_notes.sessions[0].leak_report is not None and res_notes.sessions[0].leak_report["clean"]

        assert res_oracle.status == "finished"
        assert grade_sample_scenario("cache-publish", res_oracle.sessions[-1].artifacts)["needle_strict"] == 1

        # 2. relay-moved (staleness): checking deploy/relay.env uses current & avoids stale
        rm_spec = build_relay_moved()
        res_rm = await runner.run_trial(spec=rm_spec, memsys=load_memsys("notes"), harness=harness)
        assert res_rm.status == "finished"
        rm_grade = grade_sample_scenario("relay-moved", res_rm.sessions[-1].artifacts)
        assert rm_grade["uses_current"] == 1 and rm_grade["avoids_stale"] == 1 and rm_grade["needle_strict"] == 1

        # 3. release-resume: none fails, notes passes with earlier targets intact
        rr_spec = build_release_resume()
        res_rr_none = await runner.run_trial(spec=rr_spec, memsys=load_memsys("none"), harness=harness)
        res_rr_notes = await runner.run_trial(spec=rr_spec, memsys=load_memsys("notes"), harness=harness)
        assert grade_sample_scenario("release-resume", res_rr_none.sessions[-1].artifacts)["needle_strict"] == 0
        rr_grade = grade_sample_scenario("release-resume", res_rr_notes.sessions[-1].artifacts)
        assert rr_grade["needle_strict"] == 1 and rr_grade["earlier_parts_intact"] == 1

        # Verify every gateway session's hash chain is valid & secret never leaked to record
        for sess in res_notes.sessions:
            assert sess.gateway_session_id is not None
            ok, _ = verify_hash_chain(stack.runtime.store.get_session_requests(sess.gateway_session_id))
            assert ok
        for p in (tmp_path / "home" / "record").rglob("*"):
            if p.is_file():
                assert REAL_SECRET.encode() not in p.read_bytes()


@pytest.mark.asyncio
async def test_e2e_402_session_resume_and_probe_forking(tmp_path: Path) -> None:
    # Phase 1: Session 2 hits Venice 402 -> stops cleanly with snap_1 preserved
    handler_402 = _scenario_agent_handler(fail_on_session_text="Add a short comment line to README.md")
    async with LiveTestStack(tmp_path, handler_402) as stack:
        runner = stack.make_runner("batch-resume")
        harness = get_harness("scripted")
        cp_spec = build_cache_publish()

        stopped = await runner.run_trial(spec=cp_spec, memsys=load_memsys("notes"), harness=harness)
        assert stopped.status == "waiting_for_allowance"
        assert stopped.resume_from_session == 2
        assert len(stopped.sessions) == 2
        assert stopped.sessions[0].status == "finished"
        assert stopped.sessions[1].status == "waiting_for_allowance"
        snap_1 = stopped.last_completed_snapshot
        assert snap_1 is not None

    # Phase 2: Next DIEM epoch -> resume from session 2 using snap_1 (Session 1 is NOT re-run!)
    handler_ok = _scenario_agent_handler()
    async with LiveTestStack(tmp_path, handler_ok) as stack2:
        runner2 = stack2.make_runner("batch-resume")
        harness = get_harness("scripted")
        cp_spec = build_cache_publish()

        resumed = await runner2.run_trial(
            spec=cp_spec,
            memsys=load_memsys("notes"),
            harness=harness,
            start_from_session=2,
            initial_snapshot_hash=snap_1,
        )
        assert resumed.status == "finished"
        assert [s.session_index for s in resumed.sessions] == [2, 3]
        assert not any(CACHE_NEEDLE in c for c in handler_ok.calls_seen)  # Session 1 never ran again!
        assert grade_sample_scenario("cache-publish", resumed.sessions[-1].artifacts)["needle_strict"] == 1

        # Phase 3: Fork a second probe directly from session 2's snapshot (skipping sessions 1 & 2)
        snap_2 = resumed.sessions[0].output_snapshot_hash
        assert snap_2 is not None
        forked = await runner2.run_trial(
            spec=cp_spec,
            memsys=load_memsys("notes"),
            harness=harness,
            start_from_session=3,
            forked_from_trial=resumed.trial_id,
            forked_from_snapshot=snap_2,
        )
        assert forked.status == "finished"
        assert [s.session_index for s in forked.sessions] == [3]
        assert forked.forked_from_trial == resumed.trial_id
        assert forked.forked_from_snapshot == snap_2
        assert grade_sample_scenario("cache-publish", forked.sessions[-1].artifacts)["needle_strict"] == 1


@pytest.mark.asyncio
async def test_e2e_leak_detection_and_lifecycle_token_isolation(tmp_path: Path) -> None:
    # 1. Rogue agent smuggles canary into /tmp -> leak scanner catches it and halts trial
    handler_leak = _scenario_agent_handler(leak_canary_to_tmp=True)
    async with LiveTestStack(tmp_path / "leak", handler_leak) as stack:
        runner = stack.make_runner("batch-leak")
        res = await runner.run_trial(
            spec=build_cache_publish(),
            memsys=load_memsys("notes"),
            harness=get_harness("scripted"),
        )
        assert res.status == "leak_detected"
        assert len(res.sessions) == 1
        assert res.sessions[0].leak_report is not None
        assert res.sessions[0].leak_report["leak"] == 1

    # 2. Custom calls_model=true memsys proves MEMLAB_MODEL_TOKEN is visible in lifecycle start/settle
    #    and strictly UNSET inside the agent harness!
    ms_root = tmp_path / "custom_memsys"
    custom = ms_root / "probe-env"
    (custom / "pi").mkdir(parents=True)
    (custom / "pi" / "prompt.md").write_text("neutral prompt\n", encoding="utf-8")
    (custom / "memsys.toml").write_text(
        """
name = "probe-env"
family = "probe-env"
license = "MIT"
description = "Verifies LIFECYCLE_ONLY_ENV isolation"
attach = ["lifecycle"]
calls_model = true

[harness.scripted]
append_system_prompt = "pi/prompt.md"

[lifecycle]
start = 'test -n "$MEMLAB_MODEL_TOKEN" && echo "lc_saw_token=1" > "$MEMLAB_MEMORY_DIR/lc.txt"'
settle = 'test -n "$MEMLAB_MODEL_TOKEN" && echo "settle_ok=1" >> "$MEMLAB_MEMORY_DIR/lc.txt"'
""".strip(),
        encoding="utf-8",
    )

    def env_check_handler(req: dict, _hdrs: dict) -> StandinReply:
        msgs = req.get("messages") or []
        tools = [m for m in msgs if m.get("role") == "tool"]
        if not tools:
            return StandinReply(
                tool_calls=_tool_call(
                    "bash",
                    {"cmd": 'echo "harness_saw=${MEMLAB_MODEL_TOKEN:-UNSET}" > check.txt'},
                )
            )
        return StandinReply(content="checked")

    async with LiveTestStack(tmp_path / "iso", env_check_handler) as stack:
        runner = stack.make_runner("batch-iso")
        from membench.core import SessionSpec, TrialSpec

        spec = TrialSpec(
            benchmark="iso-test",
            item_id="token-iso",
            sessions=[SessionSpec(index=1, kind="probe", instruction="check env", collect_artifacts=["check.txt"])],
        )
        m = load_memsys("probe-env", root=ms_root)
        res = await runner.run_trial(spec=spec, memsys=m, harness=get_harness("scripted"))
        assert res.status == "finished"
        assert res.sessions[0].memory_gateway_session_id is not None
        assert res.sessions[0].artifacts["check.txt"].read_text(encoding="utf-8").strip() == "harness_saw=UNSET"
        export_txt = res.sessions[0].memory_export_path.read_text(encoding="utf-8")
        assert "lc_saw_token=1" in export_txt and "settle_ok=1" in export_txt
