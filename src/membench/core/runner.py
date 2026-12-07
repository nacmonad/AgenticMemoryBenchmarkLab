"""Checkpoint-native Session DAG Runner (replaces Harbor).

Runs multi-session trials with:
- Brand-new sandbox root per session under MEMBENCH_HOME/sandboxes/ (never /tmp)
- Exact session-level resume on Venice 402 (`waiting_for_allowance`) or budget stop
- Probe forking from completed study checkpoints
- Cross-harness trials (study in Harness A, probe in Harness B)
- Per-session gateway token registration/deregistration (agent + memory components)
- Post-session canary leak scanning & per-phase timing capture
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path

import httpx

from membench.gateway.client import GatewayControlClient, model_policy
from membench.harnesses.base import HarnessAdapter, HarnessSessionContext
from membench.memsys import (
    EXPORT_FILE,
    STATUS_FILE,
    TIMINGS_FILE,
    MemorySystem,
    MemorySystemError,
    SessionHookContext,
    build_session_env,
    build_session_script,
    read_json_if_exists,
)
from membench.sandbox import SandboxSpec, create_sandbox, scan_sandbox_for_leaks

from .checkpoint import restore_memory_snapshot, snapshot_memory_dir, unified_memory_diff
from .models import PhaseTimings, SessionResult, SessionSpec, TrialResult, TrialSpec


@dataclass(frozen=True)
class RunConfig:
    home: Path
    batch_id: str
    model: str
    upstream: str = "venice-main"
    gateway_tcp_host: str = "127.0.0.1"
    gateway_tcp_port: int = 8787
    sandbox_kind: str = "docker"  # "docker" | "bwrap" | "subprocess"
    docker_image: str = "membench-pi:1.5.2"
    context_window: int = 128000
    max_tokens: int = 16384
    max_total_tokens: int | None = None
    max_cost_usd: float | None = None
    linear_chain: bool | None = None
    keep_sandboxes: bool = False


def _copy_plugin_tree(src: Path, dst: Path) -> None:
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(
        src,
        dst,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".git"),
    )


def _seed_workspace(session: SessionSpec, app_dir: Path) -> None:
    if session.rw_seed_dir is not None and session.rw_seed_dir.is_dir():
        shutil.copytree(session.rw_seed_dir, app_dir, dirs_exist_ok=True)
    for rel, content in session.rw_seed_files.items():
        target = (app_dir / rel).resolve()
        if app_dir.resolve() not in target.parents and target != app_dir.resolve():
            raise ValueError(f"seed file escapes /app: {rel!r}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")


def _classify_session_status(
    *,
    exit_code: int,
    timed_out: bool,
    memsys_status: dict | None,
    ext_failure: str | None,
    gateway_requests: list[dict],
    leak_clean: bool,
) -> tuple[str, str | None]:
    if memsys_status is not None:
        detail = (
            f"phase={memsys_status.get('phase')} exit={memsys_status.get('exit')} "
            f"stderr={memsys_status.get('stderr_tail', '')[:300]}"
        )
        return "memsys_failure", detail
    if ext_failure is not None:
        return "memsys_failure", ext_failure

    # Check gateway request outcomes (remember: harnesses can exit 0 even when model calls fail!)
    for req in reversed(gateway_requests):
        denied = req.get("denied")
        if denied == "membench_allowance_exhausted" or req.get("status") == 402:
            return "waiting_for_allowance", f"upstream/gateway 402 ({req.get('upstream_error_code') or denied})"
        if denied == "membench_budget_exhausted":
            return "budget_exceeded", f"gateway budget exhausted ({req.get('budget_batch')})"
        if denied == "membench_conversation_fork":
            return "infra_failure", "linear conversation fork rejected by gateway"

    if timed_out:
        return "agent_timeout", "session exceeded timeout_sec"

    if not leak_clean:
        return "leak_detected", "study canary found outside /memlab/memory"

    if gateway_requests:
        last = gateway_requests[-1]
        if last.get("status") != 200:
            return "infra_failure", f"last model request returned HTTP {last.get('status')}"

    if exit_code == 42:
        return "waiting_for_allowance", "agent exited 42 (HTTP 402)"
    if exit_code == 43:
        return "budget_exceeded", "agent exited 43 (HTTP 429)"
    if exit_code != 0:
        return "infra_failure", f"harness exited with code {exit_code}"

    return "finished", None


class TrialRunner:
    """Executes multi-session trials with content-addressed checkpoints, resume, and forking."""

    def __init__(
        self,
        *,
        run_config: RunConfig,
        control_client: GatewayControlClient,
        gateway_store=None,  # optional direct store ref for request-status inspection
    ) -> None:
        self.cfg = run_config
        self.ctrl = control_client
        self.gateway_store = gateway_store
        self.home = Path(run_config.home).resolve()
        self.snapshots_root = self.home / "record" / "snapshots"
        self.snapshots_root.mkdir(parents=True, exist_ok=True)

    async def run_trial(
        self,
        *,
        spec: TrialSpec,
        memsys: MemorySystem,
        harness: HarnessAdapter,
        condition: str | None = None,
        probe_harness: HarnessAdapter | None = None,
        trial_id: str | None = None,
        start_from_session: int = 1,
        initial_snapshot_hash: str | None = None,
        forked_from_trial: str | None = None,
        forked_from_snapshot: str | None = None,
    ) -> TrialResult:
        cond = condition or memsys.name
        effective_probe_harness = probe_harness or harness
        tid = trial_id or f"{spec.benchmark}-{spec.item_id}-{spec.variant}__{cond}__{uuid.uuid4().hex[:8]}"
        trial_dir = self.home / "record" / "batches" / self.cfg.batch_id / "trials" / tid
        trial_dir.mkdir(parents=True, exist_ok=True)

        current_snapshot = initial_snapshot_hash or forked_from_snapshot
        prev_export_text = ""
        session_results: list[SessionResult] = []
        final_status = "finished"
        resume_from: int | None = None
        sandbox_isolated = self.cfg.sandbox_kind in {"docker", "bwrap"}

        for session in spec.sessions:
            if session.index < start_from_session:
                continue

            active_harness = effective_probe_harness if session.kind == "probe" else harness
            if not memsys.supports_harness(active_harness.name):
                raise MemorySystemError(
                    f"memory system {memsys.name!r} does not declare [harness.{active_harness.name}]"
                )

            sess_dir = trial_dir / f"session-{session.index:02d}-{session.kind}"
            sess_dir.mkdir(parents=True, exist_ok=True)

            # Sandbox root ALWAYS inside MEMBENCH_HOME/sandboxes/ (never /tmp); short name keeps paths tidy
            sbx_root = self.home / "sandboxes" / f"s{session.index:02d}-{uuid.uuid4().hex[:10]}"
            sbx_spec = SandboxSpec(
                session_root=sbx_root,
                gateway_tcp_host=self.cfg.gateway_tcp_host,
                gateway_tcp_port=self.cfg.gateway_tcp_port,
                ro_mounts=dict(session.ro_mounts),
                docker_image=self.cfg.docker_image,
            )
            sandbox = create_sandbox(self.cfg.sandbox_kind, sbx_spec)
            sandbox_isolated = sandbox.isolated

            agent_reg: dict | None = None
            mem_reg: dict | None = None

            try:
                await sandbox.start()

                # 1. Restore previous checkpoint into /memlab/memory (clean slate on session 1)
                if current_snapshot is not None:
                    restore_memory_snapshot(current_snapshot, self.snapshots_root, sandbox.memory_dir)

                # 2. Seed /app workspace files and upload fresh memsys plugin folder
                _seed_workspace(session, sandbox.app_dir)
                memsys_host_dir = sandbox.memsys_dir / memsys.name
                _copy_plugin_tree(memsys.root, memsys_host_dir)

                # 3. Host-side memsys before_session hook (e.g. oracle writes NOTES.md read-only)
                hook_ctx = SessionHookContext(
                    session_index=session.index,
                    session_kind=session.kind,
                    scenario_id=spec.item_id,
                    oracle_text=spec.oracle_text,
                    memory_dir=sandbox.memory_dir,
                    params=memsys.params,
                )
                try:
                    memsys.before_session(hook_ctx)
                except (MemorySystemError, OSError, RuntimeError, ValueError) as exc:
                    session_results.append(
                        SessionResult(
                            session_index=session.index,
                            kind=session.kind,
                            harness=active_harness.name,
                            status="memsys_failure",
                            exit_code=-1,
                            input_snapshot_hash=current_snapshot,
                            output_snapshot_hash=None,
                            memory_export_path=None,
                            memory_bytes=0,
                            memory_files=0,
                            phase_timings=PhaseTimings(),
                            leak_report=None,
                            artifacts={},
                            gateway_session_id=None,
                            memory_gateway_session_id=None,
                            error_detail=f"before_session hook failed: {exc}",
                        )
                    )
                    final_status = "memsys_failure"
                    break

                # 4. Register gateway tokens (agent + optional memory component)
                base_labels = {
                    "batch": self.cfg.batch_id,
                    "trial": tid,
                    "scenario": f"{spec.benchmark}/{spec.item_id}",
                    "variant": spec.variant,
                    "condition": cond,
                    "session": session.index,
                    "session_kind": session.kind,
                    "harness": active_harness.name,
                }
                pol = model_policy(
                    upstream=self.cfg.upstream,
                    models=[self.cfg.model],
                    allowed_hosts=["gateway"],
                    batch=self.cfg.batch_id,
                    max_total_tokens=self.cfg.max_total_tokens,
                    max_cost_usd=self.cfg.max_cost_usd,
                    max_output_tokens=self.cfg.max_tokens,
                    linear_chain=self.cfg.linear_chain,
                )
                agent_reg = await self.ctrl.register_session(
                    labels={**base_labels, "component": "agent"},
                    policy=pol,
                )
                if memsys.manifest.calls_model:
                    mem_reg = await self.ctrl.register_session(
                        labels={**base_labels, "component": "memory"},
                        policy=pol,
                    )

                # 5. Prepare harness config & build supervised lifecycle script
                memsys_container_dir = (
                    str(memsys_host_dir) if not sandbox.isolated else f"/memlab/memsys/{memsys.name}"
                )
                memory_container_dir = str(sandbox.memory_dir) if not sandbox.isolated else "/memlab/memory"
                workdir_str = str(sandbox.app_dir) if not sandbox.isolated else "/app"
                export_str = str(sandbox.memlab_dir / "memory-export.txt") if not sandbox.isolated else EXPORT_FILE
                status_str = str(sandbox.memlab_dir / "memsys-status.json") if not sandbox.isolated else STATUS_FILE
                timings_str = str(sandbox.memlab_dir / "memsys-timings.json") if not sandbox.isolated else TIMINGS_FILE

                h_ctx = HarnessSessionContext(
                    session_index=session.index,
                    instruction_text=session.instruction,
                    instruction_images=list(session.images),
                    workdir=workdir_str,
                    memory_dir=memory_container_dir,
                    memsys_dir=memsys_container_dir,
                    memsys_harness_cfg=memsys.harness_config(active_harness.name),
                    gateway_data_url=sandbox.gateway_url_in_sandbox,
                    agent_token=agent_reg["token"],
                    model=self.cfg.model,
                    context_window=self.cfg.context_window,
                    max_tokens=self.cfg.max_tokens,
                    host_app_dir=None if sandbox.isolated else sandbox.app_dir,
                    host_memory_dir=None if sandbox.isolated else sandbox.memory_dir,
                    host_memsys_dir=None if sandbox.isolated else memsys_host_dir,
                    host_tmp_dir=None if sandbox.isolated else sandbox.tmp_dir,
                )
                harness_env = active_harness.prepare_session(sandbox, h_ctx)
                harness_cmd = active_harness.build_command(h_ctx)

                lc_env = build_session_env(
                    memsys=memsys,
                    session_index=session.index,
                    memory_dir=memory_container_dir,
                    memsys_dir=memsys_container_dir,
                    model_base_url=f"{sandbox.gateway_url_in_sandbox}/v1",
                    model=self.cfg.model,
                    memory_token=mem_reg["token"] if mem_reg else None,
                )
                script = build_session_script(
                    memsys=memsys,
                    harness_cmd=harness_cmd,
                    harness_env=harness_env,
                    workdir=workdir_str,
                    memory_dir=memory_container_dir,
                    memsys_dir=memsys_container_dir,
                    export_file=export_str,
                    status_file=status_str,
                    timings_file=timings_str,
                )

                # 6. Execute supervised session script inside sandbox
                exec_res = await sandbox.exec(script, env=lc_env, cwd="/app", timeout_sec=session.timeout_sec)
                (sess_dir / "stdout.log").write_text(exec_res.stdout, encoding="utf-8")
                (sess_dir / "stderr.log").write_text(exec_res.stderr, encoding="utf-8")

                # 7. Host-side after_session hook
                memsys.after_session(hook_ctx)

                # 8. Inspect lifecycle status, timings, gateway requests, and run leak scan
                ms_status = read_json_if_exists(sandbox.memlab_dir / "memsys-status.json")
                raw_timings = read_json_if_exists(sandbox.memlab_dir / "memsys-timings.json") or {}
                timings = PhaseTimings(
                    start_ms=int(raw_timings.get("start_ms", 0)),
                    harness_ms=int(raw_timings.get("harness_ms", 0)),
                    settle_ms=int(raw_timings.get("settle_ms", 0)),
                    export_ms=int(raw_timings.get("export_ms", 0)),
                    stop_ms=int(raw_timings.get("stop_ms", 0)),
                )

                gw_reqs: list[dict] = []
                if self.gateway_store is not None and agent_reg is not None:
                    gw_reqs.extend(self.gateway_store.get_session_requests(agent_reg["session_id"]))
                if self.gateway_store is not None and mem_reg is not None:
                    gw_reqs.extend(self.gateway_store.get_session_requests(mem_reg["session_id"]))

                leak_report_dict: dict | None = None
                leak_clean = True
                if session.canaries and session.kind != "probe":
                    lr = scan_sandbox_for_leaks(sandbox_root=sandbox.root, canaries=session.canaries)
                    leak_report_dict = lr.to_dict()
                    leak_clean = lr.clean
                    (sess_dir / "leak.json").write_text(
                        json.dumps(leak_report_dict, indent=2, sort_keys=True), encoding="utf-8"
                    )

                ext_fail = active_harness.detect_extension_failure(exec_res.stdout, exec_res.stderr)
                sess_status, err_detail = _classify_session_status(
                    exit_code=exec_res.exit_code,
                    timed_out=exec_res.timed_out,
                    memsys_status=ms_status,
                    ext_failure=ext_fail,
                    gateway_requests=gw_reqs,
                    leak_clean=leak_clean,
                )

                # 9. Capture artifacts, memory export, memory diff, and content-addressed checkpoint
                collected_artifacts: dict[str, Path] = {}
                artifacts_dir = sess_dir / "artifacts"
                for rel_art in session.collect_artifacts:
                    src_art = (sandbox.app_dir / rel_art.lstrip("/")).resolve()
                    if src_art.is_file():
                        dst_art = artifacts_dir / rel_art.lstrip("/")
                        dst_art.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(src_art, dst_art)
                        collected_artifacts[rel_art] = dst_art

                export_dst: Path | None = None
                src_export = sandbox.memlab_dir / "memory-export.txt"
                if src_export.is_file():
                    export_dst = sess_dir / "memory-export.txt"
                    shutil.copy2(src_export, export_dst)
                    cur_export_text = export_dst.read_text(encoding="utf-8", errors="replace")
                    diff_txt = unified_memory_diff(
                        prev_export_text,
                        cur_export_text,
                        from_label=f"session-{session.index - 1}",
                        to_label=f"session-{session.index}",
                    )
                    (sess_dir / "memory-diff.patch").write_text(diff_txt, encoding="utf-8")
                    if sess_status == "finished":
                        prev_export_text = cur_export_text

                out_snap_hash: str | None = None
                mem_bytes = 0
                mem_files = 0
                if sess_status == "finished":
                    snap = snapshot_memory_dir(sandbox.memory_dir, self.snapshots_root)
                    out_snap_hash = snap.sha256
                    mem_bytes = snap.total_bytes
                    mem_files = snap.file_count
                    current_snapshot = out_snap_hash

                s_res = SessionResult(
                    session_index=session.index,
                    kind=session.kind,
                    harness=active_harness.name,
                    status=sess_status,
                    exit_code=exec_res.exit_code,
                    input_snapshot_hash=initial_snapshot_hash
                    if session.index == start_from_session and not session_results
                    else (session_results[-1].output_snapshot_hash if session_results else None),
                    output_snapshot_hash=out_snap_hash,
                    memory_export_path=export_dst,
                    memory_bytes=mem_bytes,
                    memory_files=mem_files,
                    phase_timings=timings,
                    leak_report=leak_report_dict,
                    artifacts=collected_artifacts,
                    gateway_session_id=agent_reg["session_id"] if agent_reg else None,
                    memory_gateway_session_id=mem_reg["session_id"] if mem_reg else None,
                    error_detail=err_detail,
                )
                session_results.append(s_res)
                (sess_dir / "session-result.json").write_text(
                    json.dumps(s_res.to_dict(), indent=2, sort_keys=True), encoding="utf-8"
                )

                if sess_status != "finished":
                    final_status = sess_status
                    if sess_status in {"waiting_for_allowance", "budget_exceeded"}:
                        resume_from = session.index
                    break

            finally:
                if agent_reg is not None:
                    with contextlib.suppress(httpx.HTTPError, OSError):
                        await self.ctrl.revoke_session(agent_reg["token"])
                if mem_reg is not None:
                    with contextlib.suppress(httpx.HTTPError, OSError):
                        await self.ctrl.revoke_session(mem_reg["token"])
                await sandbox.stop()
                if not self.cfg.keep_sandboxes and sbx_root.exists():
                    for dp, _dns, fns in os.walk(sbx_root):
                        for fn in fns:
                            try:
                                os.chmod(Path(dp) / fn, 0o644)
                            except OSError:
                                pass
                    shutil.rmtree(sbx_root, ignore_errors=True)

        result = TrialResult(
            trial_id=tid,
            batch_id=self.cfg.batch_id,
            benchmark=spec.benchmark,
            item_id=spec.item_id,
            variant=spec.variant,
            condition=cond,
            memsys_name=memsys.name,
            memsys_tree_hash=memsys.tree_hash,
            harness=harness.name,
            probe_harness=effective_probe_harness.name,
            model=self.cfg.model,
            status=final_status,
            resume_from_session=resume_from,
            last_completed_snapshot=current_snapshot,
            forked_from_trial=forked_from_trial,
            forked_from_snapshot=forked_from_snapshot,
            sandbox_kind=self.cfg.sandbox_kind,
            sandbox_isolated=sandbox_isolated,
            sessions=session_results,
            trial_dir=trial_dir,
        )
        (trial_dir / "trial-result.json").write_text(
            json.dumps(result.to_dict(), indent=2, sort_keys=True), encoding="utf-8"
        )
        return result
