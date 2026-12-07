"""Hardened host-side grader for LongMemEval-V2 probes.

Key v2 hardening (fixing v1's silent 0/12 empty-reader bug):
- Never swallows HTTP 400/402/5xx or empty (0-token) reader/judge responses into `correct = 0`.
- Emits explicit `grade_status = "grader_error"` (with `correct = None` and full error detail)
  so failed grades are visibly separated from wrong answers and retryable without re-running trials.
- Routes reader and judge calls through Gateway v2 (`component="grader"`, `role="reader"|"judge"`).
- Records `memory_context_items`, `spans_valid`, `spans_invalid`, `context_token_counter`,
  and paper-faithfulness flags on every append-only line in `grades/lme2.jsonl`.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import importlib.util
import json
import math
import secrets
import sys
import tempfile
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from openai import AsyncOpenAI

from membench.gateway.client import GatewayControlClient, model_policy

from . import upstream

GRADER_VERSION = "2"
OUTPUT_FILE = "memory_module_output.json"


def _utc_now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


@dataclass(frozen=True)
class ReaderConfig:
    model: str
    upstream: str = "venice-main"
    temperature: float | None = 0.6
    top_p: float | None = 0.95
    top_k: int | None = 20
    max_completion_tokens: int = 20000
    memory_context_max_tokens: int = 200000
    reasoning_effort: str | None = None
    enable_thinking: bool = True
    timeout_seconds: float = 600.0


@dataclass(frozen=True)
class JudgeConfig:
    model: str
    upstream: str | None = None  # defaults to ReaderConfig.upstream
    reasoning_effort: str | None = "medium"
    max_completion_tokens: int = 4096
    timeout_seconds: float = 600.0


def verify_output_file(output_path: Path) -> dict[str, Any]:
    """Gold-free probe output schema check via upstream V2's `read_memory_output_status`."""
    codex_mod = upstream.codex()
    if not output_path.is_file():
        return {
            "output_valid": 0,
            "output_status": "missing_output_file",
            "output_status_detail": None,
        }
    st = codex_mod.read_memory_output_status(output_path, require_evidence_gate=False)
    return {
        "output_valid": 1 if st.is_finished else 0,
        "output_status": st.state,
        "output_status_detail": st.detail,
    }


class _HaystackContextBuilder:
    """Uses upstream V2's `CodexMemory` span expansion without invoking codex."""

    def __init__(
        self,
        workdir: Path,
        data_root: Path,
        trajectory_ids: list[str],
        trajectories: dict[str, dict[str, Any]],
        evidence_mode: str = "both",
    ) -> None:
        codex_mod = upstream.codex()
        self.memory = codex_mod.CodexMemory(
            {
                "evidence_mode": evidence_mode,
                "workspace_dir": str(workdir),
                "trajectories_root_dir": str(data_root),
                "codex_params": {"binary": sys.executable},
            }
        )
        for tid in trajectory_ids:
            self.memory.insert(trajectories[tid])

    def build_context(self, output_path: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        codex_mod = upstream.codex()
        status = codex_mod.read_memory_output_status(
            output_path, require_evidence_gate=self.memory.require_evidence_gate
        )
        info: dict[str, Any] = {
            "output_valid": 1 if status.is_finished else 0,
            "output_status": status.state,
            "output_status_detail": status.detail,
            "spans_valid": [],
            "spans_invalid": [],
        }
        if not status.is_finished:
            return [], info
        try:
            normalized = self.memory._normalize_output_for_query(output_path)
            items = self.memory._build_memory_context_from_output(normalized)
        except Exception as exc:  # noqa: BLE001 — upstream V2 catches postprocess failures into empty context
            return [], {
                "output_valid": 0,
                "output_status": "internal_postprocess_error",
                "output_status_detail": str(exc),
                "spans_valid": [],
                "spans_invalid": [],
            }
        info["spans_valid"] = normalized.get("trajectory_spans_valid") or []
        info["spans_invalid"] = normalized.get("trajectory_spans_invalid") or []
        return items, info


def _estimate_context_tokens(memory_context: list[dict[str, Any]], loaded_images: list[Any]) -> int:
    total = 0
    for item, image in zip(memory_context, loaded_images):
        if item["type"] == "text":
            total += math.ceil(len(item["value"]) / 4)
        else:
            w, h = image.size
            total += math.ceil((w * h) / (32 * 32))
    return total


@functools.cache
def context_token_counter_info() -> tuple[str, str | None]:
    if not importlib.util.find_spec("transformers"):
        return "estimate", "transformers is not installed"
    try:
        upstream.harness().get_memory_context_processor()
    except Exception as exc:  # noqa: BLE001
        return "estimate", f"Qwen3.5-9B processor unavailable: {type(exc).__name__}: {exc}"[:300]
    return "qwen3.5-9b", None


@contextlib.contextmanager
def _swapped(module: Any, name: str, replacement: Any):
    if replacement is None:
        yield
        return
    orig = getattr(module, name)
    setattr(module, name, replacement)
    try:
        yield
    finally:
        setattr(module, name, orig)


def _truncate_context(
    items: list[dict[str, Any]], max_tokens: int, question_id: str
) -> tuple[list[dict[str, Any]], int, int, str, str | None]:
    harn = upstream.harness()
    counter, note = context_token_counter_info()
    repl = None if counter != "estimate" else _estimate_context_tokens
    with _swapped(harn, "count_memory_context_tokens", repl):
        out_items, orig_tok, final_tok = harn.truncate_memory_context(
            items, max_tokens=max_tokens, question_id=question_id
        )
    return out_items, orig_tok, final_tok, counter, note


@contextlib.contextmanager
def _recording_judge():
    qa = upstream.qa_eval_metrics()
    calls: list[dict[str, Any]] = []
    orig_create = qa._create_openai_client

    def wrapped_factory(**kwargs: Any) -> Any:
        oai = orig_create(**kwargs)
        create = oai.chat.completions.create

        def wrapped_create(**request: Any) -> Any:
            resp = create(**request)
            usage = getattr(resp, "usage", None)
            content = resp.choices[0].message.content if resp.choices else ""
            calls.append(
                {
                    "raw": content,
                    "model": getattr(resp, "model", None),
                    "usage": {
                        k: getattr(usage, k, None)
                        for k in ("prompt_tokens", "completion_tokens", "total_tokens")
                    },
                }
            )
            return resp

        oai.chat.completions.create = wrapped_create
        return oai

    with _swapped(qa, "_create_openai_client", wrapped_factory):
        yield calls


async def grade_lme2_probe(
    *,
    data_root: Path,
    question_id: str,
    tier: str,
    variant: str,
    condition: str,
    batch_id: str,
    trial_id: str,
    probe_session_index: int,
    output_path: Path,
    reader: ReaderConfig,
    judge: JudgeConfig,
    gateway_data_url: str,
    control_client: GatewayControlClient,
    trimmed: bool = False,
    dropped_trajectories: int = 0,
    synthetic: bool = False,
    evidence_mode: str = "both",
    grader_max_tokens: int | None = None,
    grader_run_id: str | None = None,
) -> dict[str, Any]:
    """Grade one LongMemEval-V2 probe through Gateway v2 with explicit error classification."""
    root = Path(data_root).resolve()
    pub = upstream.public_data()
    harn = upstream.harness()
    qa = upstream.qa_eval_metrics()

    run_id = grader_run_id or f"{_utc_now()}-{secrets.token_hex(3)}"
    trajectories = pub.load_trajectories(root)
    haystacks = pub.load_haystack(root, tier)
    traj_ids = list(haystacks[question_id])

    with tempfile.TemporaryDirectory(prefix="membench-lme2-grade-") as tmp:
        work = Path(tmp)
        all_qs = {q["id"]: q for q in pub.load_questions(root)}
        q_raw = all_qs[question_id]
        question = pub.materialize_runtime_questions(
            data_root=root,
            domain=q_raw["domain"],
            question_ids=[question_id],
            limit=None,
            output_path=work / "questions.json",
        )[0]

        builder = _HaystackContextBuilder(work / "codex_ws", root, traj_ids, trajectories, evidence_mode)
        raw_items, out_info = builder.build_context(output_path)
        valid_items = harn.validate_memory_context_items(raw_items, question_id=question_id)
        items, orig_tokens, final_tokens, counter, counter_note = _truncate_context(
            valid_items, reader.memory_context_max_tokens, question_id
        )

        q_text, q_image = harn.get_question_components(question["question"])
        messages, _ = harn.build_messages(harn.get_system_prompt(question["domain"]), q_text, q_image, items)

        eval_spec = question["eval_function"]
        eval_fn_name = qa.eval_name(eval_spec)
        needs_judge = eval_fn_name in harn.LLM_EVAL_FUNCTIONS
        base_url = gateway_data_url.rstrip("/") + "/v1"
        budget_batch = f"{batch_id}/grader"

        base_labels = {
            "batch": batch_id,
            "trial": trial_id,
            "session": probe_session_index,
            "component": "grader",
            "scenario": f"lme2/{question_id}",
            "condition": condition,
            "variant": variant,
        }

        paper_reader = "qwen3.5-9b" in reader.model.lower()
        paper_judge = "gpt-5.2" in judge.model.lower() or "gpt-52" in judge.model.lower()
        comparable = (not trimmed) and (not synthetic) and paper_reader and paper_judge and (counter != "estimate")

        def _base_record(
            *,
            grade_status: str,
            correct: int | None,
            grader_error: str | None,
            response_raw: str,
            parsed_boxed: str,
            is_unknown: bool,
            reader_usage: dict[str, Any],
            judge_calls: list[dict[str, Any]] | None,
        ) -> dict[str, Any]:
            return {
                "grader_version": GRADER_VERSION,
                "grader_run": run_id,
                "graded_at": _utc_now(),
                "grade_status": grade_status,  # "graded" | "grader_error"
                "grader_error": grader_error,
                "batch": batch_id,
                "trial": trial_id,
                "condition": condition,
                "session": probe_session_index,
                "variant": variant,
                "question_id": question_id,
                "question_type": question["question_type"],
                "category": harn.category_from_question_type(question["question_type"]),
                "domain": question["domain"],
                "question_text": q_text,
                "question_image": q_image,
                "eval_function": eval_spec,
                "is_abstention": eval_fn_name == "llm_abstention_checker",
                "answer_gold": question["answer"],
                "trimmed": trimmed,
                "dropped_trajectories": dropped_trajectories,
                "synthetic": synthetic,
                "comparable_to_upstream": comparable,
                "paper_faithful_reader": paper_reader,
                "paper_faithful_judge": paper_judge,
                **out_info,
                "output_file": OUTPUT_FILE if output_path.is_file() else None,
                "memory_context_items": len(items),
                "memory_context_original_tokens": orig_tokens,
                "memory_context_tokens": final_tokens,
                "memory_context_truncated": orig_tokens > final_tokens,
                "context_token_counter": counter,
                "context_token_counter_note": counter_note,
                "reader": {
                    "model": reader.model,
                    "response_raw": response_raw,
                    "response_boxed": parsed_boxed,
                    "is_unknown": is_unknown,
                    "usage": reader_usage,
                    "settings": asdict(reader),
                },
                "judge": (
                    {"model": judge.model, "calls": judge_calls or [], "settings": asdict(judge)}
                    if needs_judge
                    else None
                ),
                "correct": correct,
            }

        # 1. Call Reader through Gateway v2 (NEVER swallow errors silently!)
        reader_pol = model_policy(
            upstream=reader.upstream,
            models=[reader.model],
            allowed_hosts=["gateway"],
            batch=budget_batch if grader_max_tokens else None,
            max_total_tokens=grader_max_tokens,
            max_output_tokens=reader.max_completion_tokens,
            linear_chain=False,
        )
        reader_reg = await control_client.register_session(
            labels={**base_labels, "role": "reader"}, policy=reader_pol
        )
        try:
            reader_args = SimpleNamespace(
                model=reader.model,
                base_url=base_url,
                timeout_seconds=reader.timeout_seconds,
                max_completion_tokens=reader.max_completion_tokens,
                reasoning_effort=reader.reasoning_effort,
                temperature=reader.temperature,
                top_p=reader.top_p,
                presence_penalty=None,
                top_k=reader.top_k,
                repetition_penalty=None,
                reader_enable_thinking=reader.enable_thinking,
            )
            async with AsyncOpenAI(base_url=base_url, api_key=reader_reg["token"], max_retries=2) as oai:
                response_raw, reader_usage = await harn.call_reader_model_async(oai, reader_args, messages)
        except Exception as exc:  # noqa: BLE001
            return _base_record(
                grade_status="grader_error",
                correct=None,
                grader_error=f"reader call failed: {type(exc).__name__}: {exc}",
                response_raw="",
                parsed_boxed="",
                is_unknown=False,
                reader_usage={"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
                judge_calls=[],
            )
        finally:
            await control_client.revoke_session(reader_reg["token"])

        total_tok = int((reader_usage or {}).get("total_tokens") or 0)
        if not (response_raw or "").strip() and total_tok == 0:
            return _base_record(
                grade_status="grader_error",
                correct=None,
                grader_error="reader returned empty response with 0 tokens",
                response_raw="",
                parsed_boxed="",
                is_unknown=False,
                reader_usage=reader_usage or {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
                judge_calls=[],
            )

        parsed_boxed = qa.extract_boxed_answer(response_raw)
        unknown = qa.is_unknown(parsed_boxed)
        row = {
            "eval_name": eval_fn_name,
            "eval_function": eval_spec,
            "question_item": question,
            "answer_gold": question["answer"],
            "response_raw": response_raw,
            "response_parsed_boxed": parsed_boxed,
            "is_unknown": unknown,
        }

        # 2. Score (rule-based or LLM judge through Gateway v2; run blocking OpenAI judge in worker thread)
        judge_calls: list[dict[str, Any]] = []
        if needs_judge:
            judge_up = judge.upstream or reader.upstream
            judge_pol = model_policy(
                upstream=judge_up,
                models=[judge.model],
                allowed_hosts=["gateway"],
                batch=budget_batch if grader_max_tokens else None,
                max_total_tokens=grader_max_tokens,
                max_output_tokens=judge.max_completion_tokens,
                linear_chain=False,
            )
            judge_reg = await control_client.register_session(
                labels={**base_labels, "role": "judge"}, policy=judge_pol
            )
            judge_kwargs = {
                "evaluator_model": judge.model,
                "evaluator_base_url": base_url,
                "evaluator_api_key": judge_reg["token"],
                "evaluator_reasoning_effort": judge.reasoning_effort,
                "evaluator_max_completion_tokens": judge.max_completion_tokens,
                "evaluator_timeout_seconds": judge.timeout_seconds,
            }

            def _run_judge_sync():
                with _recording_judge() as calls:
                    c_val, _, _ = harn.score_prediction(row, judge_kwargs)
                    return c_val, calls

            try:
                correct_val, judge_calls = await asyncio.to_thread(_run_judge_sync)
            except Exception as exc:  # noqa: BLE001
                return _base_record(
                    grade_status="grader_error",
                    correct=None,
                    grader_error=f"judge call failed: {type(exc).__name__}: {exc}",
                    response_raw=response_raw,
                    parsed_boxed=parsed_boxed,
                    is_unknown=unknown,
                    reader_usage=reader_usage,
                    judge_calls=judge_calls,
                )
            finally:
                await control_client.revoke_session(judge_reg["token"])
        else:
            correct_val, _, _ = await asyncio.to_thread(harn.score_prediction, row, {})

        return _base_record(
            grade_status="graded",
            correct=int(bool(correct_val)),
            grader_error=None,
            response_raw=response_raw,
            parsed_boxed=parsed_boxed,
            is_unknown=unknown,
            reader_usage=reader_usage,
            judge_calls=judge_calls if needs_judge else None,
        )


def append_grade_line(home: Path, batch_id: str, record: dict[str, Any]) -> Path:
    path = Path(home) / "record" / "batches" / batch_id / "grades" / "lme2.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, sort_keys=True, ensure_ascii=False) + "\n")
    return path


def load_latest_grades(home: Path, batch_id: str) -> dict[str, dict[str, Any]]:
    """Return latest grade record per trial_id (preserving append-only history)."""
    path = Path(home) / "record" / "batches" / batch_id / "grades" / "lme2.jsonl"
    latest: dict[str, dict[str, Any]] = {}
    if not path.is_file():
        return latest
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        obj = json.loads(line)
        if "trial" in obj:
            latest[obj["trial"]] = obj
    return latest
