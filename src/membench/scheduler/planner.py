"""Allowance-aware interleaved batch scheduler with multi-epoch checkpoint resumption."""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from membench.core import RunConfig, TrialRunner, TrialSpec
from membench.gateway.client import GatewayControlClient
from membench.gateway.store import utc_epoch_id
from membench.harnesses.base import HarnessAdapter
from membench.memsys import MemorySystem

from .estimator import CostEstimator


def _utc_now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


@dataclass
class ScheduledCell:
    cell_id: str
    item_id: str
    variant: str
    condition: str
    memsys_name: str
    attempt: int
    status: str = "pending"  # pending | waiting_for_allowance | budget_exceeded | finished | memsys_failure | leak_detected | infra_failure | agent_timeout
    trial_id: str | None = None
    resume_from_session: int = 1
    last_completed_snapshot: str | None = None
    estimated_cost_usd: float = 0.0
    actual_cost_usd: float = 0.0
    error_detail: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ScheduledCell:
        return cls(**data)


def build_interleaved_cells(
    *,
    items: list[str],
    variant: str,
    conditions: list[tuple[str, str]],  # (condition_name, memsys_name)
    attempts: int = 1,
) -> list[ScheduledCell]:
    """Order cells round-robin across conditions per item & attempt so conditions advance together.

    Never finishes all `none` cells before starting `notes`/`uniichat` — prevents allowance
    exhaustion from biasing comparisons toward cheap conditions.
    """
    cells: list[ScheduledCell] = []
    for attempt in range(1, attempts + 1):
        for item_id in items:
            for cond_name, memsys_name in conditions:
                cid = f"{item_id}__{variant}__{cond_name}__a{attempt}"
                cells.append(
                    ScheduledCell(
                        cell_id=cid,
                        item_id=item_id,
                        variant=variant,
                        condition=cond_name,
                        memsys_name=memsys_name,
                        attempt=attempt,
                    )
                )
    return cells


@dataclass(frozen=True)
class EpochReport:
    batch_id: str
    epoch_id: str
    wallet_id: str
    admitted: int
    finished_now: int
    deferred_for_allowance: int
    stopped_by_402: int
    remaining_cells: int
    estimated_remaining_diem: float
    estimated_days_to_finish: float | None
    status_counts: dict[str, int]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class AllowanceScheduler:
    """Drives a batch across one or more daily DIEM allowance windows with whole-cell admission."""

    def __init__(
        self,
        *,
        home: Path,
        batch_id: str,
        wallet_id: str,
        daily_diem_allowance: float,
        safety_margin: float = 0.85,
        batch_max_cost_usd: float | None = None,
        per_question_max_cost_usd: float | None = None,
        estimator: CostEstimator | None = None,
    ) -> None:
        self.home = Path(home).resolve()
        self.batch_id = batch_id
        self.wallet_id = wallet_id
        self.daily_diem_allowance = daily_diem_allowance
        self.safety_margin = safety_margin
        self.batch_max_cost_usd = batch_max_cost_usd
        self.per_question_max_cost_usd = per_question_max_cost_usd
        self.estimator = estimator or CostEstimator()
        self.batch_dir = self.home / "record" / "batches" / batch_id
        self.batch_dir.mkdir(parents=True, exist_ok=True)
        self.state_path = self.batch_dir / "batch-state.json"
        self.schedule_log_path = self.batch_dir / "schedule.jsonl"

    def save_cells(self, cells: list[ScheduledCell]) -> None:
        self.state_path.write_text(
            json.dumps({"batch_id": self.batch_id, "cells": [c.to_dict() for c in cells]}, indent=2),
            encoding="utf-8",
        )

    def load_cells(self) -> list[ScheduledCell]:
        if not self.state_path.is_file():
            return []
        raw = json.loads(self.state_path.read_text(encoding="utf-8"))
        return [ScheduledCell.from_dict(c) for c in raw.get("cells") or []]

    def _append_schedule_event(self, event: dict[str, Any]) -> None:
        with open(self.schedule_log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": _utc_now(), **event}, sort_keys=True) + "\n")

    async def run_epoch(
        self,
        *,
        cells: list[ScheduledCell],
        specs: dict[tuple[str, str], TrialSpec],  # (item_id, variant) -> TrialSpec
        memsys_map: dict[str, MemorySystem],  # condition_name -> MemorySystem
        harness: HarnessAdapter,
        probe_harness: HarnessAdapter | None = None,
        run_config: RunConfig,
        control_client: GatewayControlClient,
        gateway_store=None,
        epoch_id: str | None = None,
        available_diem_override: float | None = None,
        include_budget_exceeded: bool = False,
    ) -> EpochReport:
        """Admit and execute whole cells that fit the current epoch's remaining allowance."""
        ep = epoch_id or utc_epoch_id()
        effective_daily_cap = self.daily_diem_allowance * self.safety_margin

        if available_diem_override is not None:
            remaining_diem = max(0.0, available_diem_override)
        else:
            w = await control_client.wallet_epoch_status(self.wallet_id, ep)
            used = float(w.get("spent_diem", 0.0)) + float(w.get("reserved_diem", 0.0))
            remaining_diem = max(0.0, effective_daily_cap - used)

        b_stat = await control_client.budget_status(self.batch_id)
        batch_spent = float(b_stat.get("charged_cost_usd", 0.0)) + float(b_stat.get("reserved_cost_usd", 0.0))

        admitted = 0
        finished_now = 0
        deferred_for_allowance = 0
        stopped_by_402 = 0
        eligible_statuses = {"pending", "waiting_for_allowance"}
        if include_budget_exceeded:
            eligible_statuses.add("budget_exceeded")

        for cell in cells:
            if cell.status not in eligible_statuses:
                continue

            spec = specs[(cell.item_id, cell.variant)]
            memsys = memsys_map[cell.condition]
            est = self.estimator.estimate_trial_cost(
                spec=spec,
                memsys_name=memsys.name,
                model=run_config.model,
                start_from_session=cell.resume_from_session,
            )
            cell.estimated_cost_usd = est

            # Whole-cell admission gate: never start a cell that cannot fit remaining epoch allowance
            if est > remaining_diem:
                cell.status = "waiting_for_allowance"
                deferred_for_allowance += 1
                self._append_schedule_event(
                    {
                        "event": "deferred",
                        "epoch_id": ep,
                        "cell_id": cell.cell_id,
                        "reason": "insufficient_epoch_allowance",
                        "est_diem": est,
                        "remaining_diem": round(remaining_diem, 6),
                    }
                )
                continue

            if self.batch_max_cost_usd is not None and (batch_spent + est) > self.batch_max_cost_usd:
                cell.status = "budget_exceeded"
                self._append_schedule_event(
                    {
                        "event": "deferred",
                        "epoch_id": ep,
                        "cell_id": cell.cell_id,
                        "reason": "batch_cost_cap",
                        "est_diem": est,
                        "batch_spent": round(batch_spent, 6),
                        "batch_cap": self.batch_max_cost_usd,
                    }
                )
                continue

            # Admitted! Apply per-question budget ceiling if configured
            cell_budget_key = (
                f"{self.batch_id}/{cell.cell_id}" if self.per_question_max_cost_usd is not None else self.batch_id
            )
            cell_cfg = RunConfig(
                home=run_config.home,
                batch_id=cell_budget_key if self.per_question_max_cost_usd is not None else self.batch_id,
                model=run_config.model,
                upstream=run_config.upstream,
                gateway_tcp_host=run_config.gateway_tcp_host,
                gateway_tcp_port=run_config.gateway_tcp_port,
                sandbox_kind=run_config.sandbox_kind,
                docker_image=run_config.docker_image,
                context_window=run_config.context_window,
                max_tokens=run_config.max_tokens,
                max_total_tokens=run_config.max_total_tokens,
                max_cost_usd=self.per_question_max_cost_usd
                if self.per_question_max_cost_usd is not None
                else run_config.max_cost_usd,
                linear_chain=run_config.linear_chain,
                keep_sandboxes=run_config.keep_sandboxes,
            )
            # Keep trial output under the parent batch_id folder cleanly
            runner = TrialRunner(
                run_config=RunConfig(
                    **{**cell_cfg.__dict__, "batch_id": self.batch_id},
                ),
                control_client=control_client,
                gateway_store=gateway_store,
            )

            admitted += 1
            self._append_schedule_event(
                {
                    "event": "admitted",
                    "epoch_id": ep,
                    "cell_id": cell.cell_id,
                    "start_from_session": cell.resume_from_session,
                    "est_diem": est,
                }
            )

            res = await runner.run_trial(
                spec=spec,
                memsys=memsys,
                harness=harness,
                probe_harness=probe_harness,
                condition=cell.condition,
                trial_id=cell.trial_id,
                start_from_session=cell.resume_from_session,
                initial_snapshot_hash=cell.last_completed_snapshot,
            )

            cell.trial_id = res.trial_id
            cell.status = res.status
            if res.last_completed_snapshot is not None:
                cell.last_completed_snapshot = res.last_completed_snapshot
            if res.resume_from_session is not None:
                cell.resume_from_session = res.resume_from_session
            elif res.status == "finished":
                cell.resume_from_session = len(spec.sessions) + 1

            # Measure actual spend from gateway store if available, else fall back to est
            observed_cost = 0.0
            if gateway_store is not None:
                for sr in res.sessions:
                    for sid in (sr.gateway_session_id, sr.memory_gateway_session_id):
                        if sid:
                            for le in gateway_store.get_session_ledger(sid):
                                observed_cost += float(le.get("charged_diem") or 0.0) + float(
                                    le.get("charged_usd") or 0.0
                                )
            spend_delta = observed_cost if observed_cost > 0 else est
            cell.actual_cost_usd = round(cell.actual_cost_usd + spend_delta, 6)
            remaining_diem = max(0.0, remaining_diem - spend_delta)
            batch_spent += spend_delta

            if res.status == "finished":
                finished_now += 1
                self.estimator.record_observed_cost(cell.item_id, memsys.name, run_config.model, cell.actual_cost_usd)
            elif res.status == "waiting_for_allowance":
                stopped_by_402 += 1
                remaining_diem = 0.0  # Provider said 402 — do not attempt more cells in this epoch

            self._append_schedule_event(
                {
                    "event": "completed_attempt",
                    "epoch_id": ep,
                    "cell_id": cell.cell_id,
                    "trial_id": res.trial_id,
                    "status": res.status,
                    "resume_from_session": cell.resume_from_session,
                    "observed_cost_usd": round(observed_cost, 6),
                }
            )
            self.save_cells(cells)

            if stopped_by_402 > 0:
                # Mark remaining pending cells as waiting_for_allowance cleanly
                for rest in cells:
                    if rest.status == "pending":
                        rest.status = "waiting_for_allowance"
                        deferred_for_allowance += 1
                self.save_cells(cells)
                break

        self.save_cells(cells)

        counts: dict[str, int] = {}
        rem_cells = 0
        est_rem_diem = 0.0
        for c in cells:
            counts[c.status] = counts.get(c.status, 0) + 1
            if c.status in {"pending", "waiting_for_allowance"}:
                rem_cells += 1
                sp = specs[(c.item_id, c.variant)]
                ms = memsys_map[c.condition]
                est_rem_diem += self.estimator.estimate_trial_cost(
                    spec=sp, memsys_name=ms.name, model=run_config.model, start_from_session=c.resume_from_session
                )

        est_days = (
            round(math.ceil((est_rem_diem / effective_daily_cap) * 10) / 10, 2)
            if (est_rem_diem > 0 and effective_daily_cap > 0)
            else (0.0 if rem_cells == 0 else None)
        )

        report = EpochReport(
            batch_id=self.batch_id,
            epoch_id=ep,
            wallet_id=self.wallet_id,
            admitted=admitted,
            finished_now=finished_now,
            deferred_for_allowance=deferred_for_allowance,
            stopped_by_402=stopped_by_402,
            remaining_cells=rem_cells,
            estimated_remaining_diem=round(est_rem_diem, 6),
            estimated_days_to_finish=est_days,
            status_counts=counts,
        )
        self._append_schedule_event({"event": "epoch_summary", **report.to_dict()})
        return report
