"""Run a real offline LME-V2 synthetic batch through Gateway v2 and export `web/public/data/`."""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests" / "e2e"))

from test_milestone4_lme2_e2e import (  # noqa: E402
    ADMIN_KEY,
    AGENT_MODEL,
    JUDGE_MODEL,
    READER_MODEL,
    REAL_SECRET,
    _free_port,
    _lme2_standin_handler,
)
import uvicorn  # noqa: E402

from membench.benchmarks.lme2 import (  # noqa: E402
    JudgeConfig,
    ReaderConfig,
    append_grade_line,
    build_synthetic_pack,
    compile_lme2_trial,
    grade_lme2_probe,
)
from membench.core import RunConfig  # noqa: E402
from membench.gateway.app import build_control_app, build_data_app  # noqa: E402
from membench.gateway.client import GatewayControlClient  # noqa: E402
from membench.gateway.config import ChatRules, GatewayConfig, ModelPrice, PriceSheet, UpstreamConfig  # noqa: E402
from membench.gateway.servers import build_runtime  # noqa: E402
from membench.gateway.standin import build_standin_app  # noqa: E402
from membench.harnesses import get_harness  # noqa: E402
from membench.memsys import load_memsys  # noqa: E402
from membench.record import export_public_snapshot, rebuild_index  # noqa: E402
from membench.scheduler import AllowanceScheduler, CostEstimator, build_interleaved_cells  # noqa: E402


async def main() -> None:
    out_dir = ROOT / "web" / "public" / "data"
    with tempfile.TemporaryDirectory(prefix="membench-demo-snap-") as tmp:
        tmp_path = Path(tmp)
        pack = build_synthetic_pack(tmp_path / "synth-pack")
        home = tmp_path / "home"
        sp, dp, cp = _free_port(), _free_port(), _free_port()

        standin_app = build_standin_app(handler=_lme2_standin_handler(), expected_auth=f"Bearer {REAL_SECRET}")
        gw_cfg = GatewayConfig(
            mode="notary",
            self_hosts=("gateway",),
            rules=ChatRules(
                extra_params=(
                    "max_tokens", "temperature", "top_p", "seed", "stop",
                    "tool_choice", "parallel_tool_calls", "response_format", "top_k", "reasoning_effort",
                ),
                max_output_tokens=20000,
            ),
            upstreams={
                "venice-main": UpstreamConfig(
                    name="venice-main",
                    base_url=f"http://127.0.0.1:{sp}",
                    provider="venice",
                    wallet_id="venice-main",
                    secret_value=REAL_SECRET,
                    daily_diem_limit=10.0,
                    daily_usd_limit=0.0,
                )
            },
            price_sheet=PriceSheet(
                version="demo-2026-12-07",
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
            harness = get_harness("scripted")
            memsys_map = {"none": load_memsys("none"), "notes": load_memsys("notes")}
            items = ["synth-web-static", "synth-ent-gotchas", "synth-ent-abs"]
            specs = {(qid, "mem"): compile_lme2_trial(pack, qid, variant="mem") for qid in items}
            specs[("synth-web-static", "raw")] = compile_lme2_trial(pack, "synth-web-static", variant="raw")

            batch_id = "lme2-synth-demo"
            cells = build_interleaved_cells(
                items=items, variant="mem", conditions=[("none", "none"), ("notes", "notes")], attempts=1
            ) + build_interleaved_cells(
                items=["synth-web-static"], variant="raw", conditions=[("none", "none")], attempts=1
            )
            scheduler = AllowanceScheduler(
                home=home,
                batch_id=batch_id,
                wallet_id="venice-main",
                daily_diem_allowance=10.0,
                estimator=CostEstimator(price_sheet=gw_cfg.price_sheet),
            )
            await scheduler.run_epoch(
                cells=cells,
                specs=specs,
                memsys_map=memsys_map,
                harness=harness,
                run_config=RunConfig(
                    home=home,
                    batch_id=batch_id,
                    model=AGENT_MODEL,
                    upstream="venice-main",
                    gateway_tcp_host="127.0.0.1",
                    gateway_tcp_port=dp,
                    sandbox_kind="subprocess",
                ),
                control_client=ctrl,
                gateway_store=rt.store,
            )

            reader_cfg = ReaderConfig(model=READER_MODEL, upstream="venice-main", top_k=20)
            judge_cfg = JudgeConfig(model=JUDGE_MODEL, upstream="venice-main", reasoning_effort="medium")
            for c in cells:
                assert c.trial_id
                tr = json.loads(
                    (home / "record" / "batches" / batch_id / "trials" / c.trial_id / "trial-result.json").read_text(
                        encoding="utf-8"
                    )
                )
                probe = tr["sessions"][-1]
                g = await grade_lme2_probe(
                    data_root=pack,
                    question_id=c.item_id,
                    tier="small",
                    variant=c.variant,
                    condition=c.condition,
                    batch_id=batch_id,
                    trial_id=c.trial_id,
                    probe_session_index=probe["session_index"],
                    output_path=Path(probe["artifacts"]["memory_module_output.json"]),
                    reader=reader_cfg,
                    judge=judge_cfg,
                    gateway_data_url=f"http://127.0.0.1:{dp}",
                    control_client=ctrl,
                    synthetic=True,
                )
                append_grade_line(home, batch_id, g)

            idx = rebuild_index(home)
            exp = export_public_snapshot(home, out_dir, daily_pool_diem=25.0)
            print(json.dumps({"index": idx, "export": exp}, indent=2))
        finally:
            for s in servers:
                s.should_exit = True
            await asyncio.gather(*tasks, return_exceptions=True)
            await rt.http_client.aclose()


if __name__ == "__main__":
    asyncio.run(main())
