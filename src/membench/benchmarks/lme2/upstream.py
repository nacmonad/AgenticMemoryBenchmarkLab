"""Clean loader for vendored unmodified upstream LongMemEval-V2 modules.

Stubs out three unused upstream backends (`agentrunbook_r`, `rag`, `agentrunbook_c_v2`)
before importing `memory_modules.memory` so heavy optional packages (`openai-agents`,
`numpy`, `transformers`) are not required just to run `codex`, `trajectory_store`,
`harness`, and `qa_eval_metrics`.
"""

from __future__ import annotations

import importlib
import sys
import types
from pathlib import Path
from types import ModuleType

_HEAVY_UNUSED_BACKENDS = {
    "memory_modules.agentrunbook_r": ("AgentRunbookR",),
    "memory_modules.rag": ("RagMemory",),
    "memory_modules.agentrunbook_c_v2": ("AgentRunbookCV2",),
}


def upstream_root() -> Path:
    root = Path(__file__).resolve().parents[4] / "benchmarks" / "longmemeval_v2" / "upstream"
    if not (root / "data" / "public_data.py").is_file():
        raise FileNotFoundError(f"vendored LongMemEval-V2 upstream not found at {root}")
    return root


def _stub_module(mod_name: str, class_names: tuple[str, ...]) -> ModuleType:
    mod = types.ModuleType(mod_name, f"membench stub for unused heavy backend {mod_name}")
    for cls_name in class_names:

        def _refuse(*_args, _name=cls_name, **_kwargs):
            raise RuntimeError(f"{_name} is stubbed out by membench; not used for Pi/membench runs")

        mod.__dict__[cls_name] = type(cls_name, (), {"__init__": _refuse})
    return mod


def _prepare() -> None:
    root = upstream_root()
    s = str(root)
    if s not in sys.path:
        sys.path.insert(0, s)
    for mod_name, classes in _HEAVY_UNUSED_BACKENDS.items():
        sys.modules.setdefault(mod_name, _stub_module(mod_name, classes))


def _load(mod_name: str) -> ModuleType:
    _prepare()
    if mod_name.startswith("memory_modules."):
        importlib.import_module("memory_modules.memory")
    return importlib.import_module(mod_name)


def public_data() -> ModuleType:
    return _load("data.public_data")


def codex() -> ModuleType:
    return _load("memory_modules.codex")


def trajectory_store() -> ModuleType:
    return _load("memory_modules.trajectory_store")


def harness() -> ModuleType:
    return _load("evaluation.harness")


def qa_eval_metrics() -> ModuleType:
    return _load("evaluation.qa_eval_metrics")
