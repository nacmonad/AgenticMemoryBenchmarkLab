"""Memory system plugin manifest loader, validator, and deterministic directory hashing."""

from __future__ import annotations

import hashlib
import importlib.util
import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

VALID_ATTACH_SURFACES = frozenset({"files", "context", "tools", "lifecycle"})
KNOWN_RUNTIMES = frozenset({"python3", "bun", "node", "node>=22.19"})


class MemorySystemError(RuntimeError):
    """Raised on memory system validation, hook, or lifecycle failure."""


@dataclass(frozen=True)
class LifecycleSpec:
    start: str | None = None
    settle: str | None = None
    export: str | None = None
    stop: str | None = None


@dataclass(frozen=True)
class MemsysManifest:
    name: str
    family: str
    description: str
    license: str
    attach: tuple[str, ...] = ()
    needs: tuple[str, ...] = ()
    calls_model: bool = False
    params: dict[str, Any] = field(default_factory=dict)
    harnesses: dict[str, dict[str, Any]] = field(default_factory=dict)
    lifecycle: LifecycleSpec = field(default_factory=LifecycleSpec)
    upstream: dict[str, Any] = field(default_factory=dict)


@dataclass
class SessionHookContext:
    session_index: int
    session_kind: str
    scenario_id: str
    oracle_text: str | None
    memory_dir: Path  # Host path mapped to /memlab/memory inside sandbox
    params: dict[str, Any]


class MemorySystem:
    """Loaded memory system plugin (manifest + effective params + optional host hooks)."""

    def __init__(
        self,
        *,
        manifest: MemsysManifest,
        root: Path,
        tree_hash: str,
        params: dict[str, Any],
    ) -> None:
        self.manifest = manifest
        self.root = Path(root).resolve()
        self.tree_hash = tree_hash
        self.params = dict(params)

    @property
    def name(self) -> str:
        return self.manifest.name

    @property
    def family(self) -> str:
        return self.manifest.family

    def supports_harness(self, harness_name: str) -> bool:
        return harness_name in self.manifest.harnesses

    def harness_config(self, harness_name: str) -> dict[str, Any]:
        return dict(self.manifest.harnesses.get(harness_name) or {})

    def before_session(self, ctx: SessionHookContext) -> None:
        """Optional host-side hook executed after restoring previous checkpoint and before session start."""

    def after_session(self, ctx: SessionHookContext) -> None:
        """Optional host-side hook executed after session stops and before snapshotting."""


def hash_directory_tree(root: Path) -> str:
    """Deterministic SHA-256 content hash over a plugin directory tree."""
    root = Path(root).resolve()
    h = hashlib.sha256()
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in {"__pycache__", ".git", "node_modules"})
        for fname in sorted(filenames):
            fpath = Path(dirpath) / fname
            if fpath.is_symlink() or not fpath.is_file():
                continue
            rel = fpath.relative_to(root).as_posix()
            h.update(rel.encode("utf-8"))
            h.update(b"\x00")
            h.update(fpath.read_bytes())
            h.update(b"\x00")
    return h.hexdigest()


def parse_manifest(path: Path) -> MemsysManifest:
    toml_path = path / "memsys.toml" if path.is_dir() else path
    if not toml_path.is_file():
        raise MemorySystemError(f"memsys.toml not found at {toml_path}")
    raw = tomllib.loads(toml_path.read_text(encoding="utf-8"))
    name = str(raw.get("name") or "").strip()
    if not name:
        raise MemorySystemError(f"{toml_path}: missing 'name'")
    family = str(raw.get("family") or name).strip()
    description = str(raw.get("description") or "").strip()
    lic = str(raw.get("license") or (raw.get("upstream") or {}).get("license") or "UNSPECIFIED").strip()

    attach = tuple(str(a) for a in (raw.get("attach") or []))
    bad_attach = [a for a in attach if a not in VALID_ATTACH_SURFACES]
    if bad_attach:
        raise MemorySystemError(f"{toml_path}: unknown attach surfaces {bad_attach}")

    needs = tuple(str(n) for n in (raw.get("needs") or []))
    calls_model = bool(raw.get("calls_model", False))
    params = dict(raw.get("params") or {})
    harnesses = {str(k): dict(v) for k, v in (raw.get("harness") or {}).items() if isinstance(v, dict)}
    lc_raw = raw.get("lifecycle") or {}
    lifecycle = LifecycleSpec(
        start=lc_raw.get("start"),
        settle=lc_raw.get("settle"),
        export=lc_raw.get("export"),
        stop=lc_raw.get("stop"),
    )
    return MemsysManifest(
        name=name,
        family=family,
        description=description,
        license=lic,
        attach=attach,
        needs=needs,
        calls_model=calls_model,
        params=params,
        harnesses=harnesses,
        lifecycle=lifecycle,
        upstream=dict(raw.get("upstream") or {}),
    )


def default_memsys_root() -> Path:
    env = os.environ.get("MEMBENCH_MEMSYS_DIR")
    if env:
        return Path(env).expanduser().resolve()
    return (Path(__file__).resolve().parents[3] / "memsys").resolve()


def list_memsys(root: Path | None = None) -> list[str]:
    base = Path(root).resolve() if root else default_memsys_root()
    if not base.is_dir():
        return []
    return sorted(d.name for d in base.iterdir() if d.is_dir() and (d / "memsys.toml").is_file())


def load_memsys(
    name: str,
    *,
    root: Path | None = None,
    param_overrides: dict[str, Any] | None = None,
) -> MemorySystem:
    base = Path(root).resolve() if root else default_memsys_root()
    folder = base / name
    if not folder.is_dir():
        raise MemorySystemError(f"memory system {name!r} not found under {base}")
    manifest = parse_manifest(folder)
    if manifest.name != name:
        raise MemorySystemError(f"memsys.toml name {manifest.name!r} does not match folder {name!r}")
    tree_hash = hash_directory_tree(folder)
    effective_params = dict(manifest.params)
    if param_overrides:
        effective_params.update(param_overrides)

    adapter_py = folder / "adapter.py"
    cls: type[MemorySystem] = MemorySystem
    if adapter_py.is_file():
        spec = importlib.util.spec_from_file_location(f"membench_memsys_{name}", adapter_py)
        if spec is None or spec.loader is None:
            raise MemorySystemError(f"cannot load adapter.py for {name!r}")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        found = [
            obj
            for obj in vars(mod).values()
            if isinstance(obj, type) and issubclass(obj, MemorySystem) and obj is not MemorySystem
        ]
        if len(found) != 1:
            raise MemorySystemError(f"{adapter_py} must define exactly one MemorySystem subclass")
        cls = found[0]

    return cls(manifest=manifest, root=folder, tree_hash=tree_hash, params=effective_params)


def validate_memsys(folder: Path) -> list[str]:
    """Static validation checks for a memory system plugin folder. Returns list of errors."""
    errors: list[str] = []
    folder = Path(folder).resolve()
    try:
        manifest = parse_manifest(folder)
    except MemorySystemError as exc:
        return [str(exc)]

    if manifest.name != folder.name:
        errors.append(f"folder name {folder.name!r} != manifest.name {manifest.name!r}")
    if manifest.license == "UNSPECIFIED" and not (folder / "LICENSE").is_file():
        errors.append("missing explicit license in memsys.toml or LICENSE file")
    for h_name, h_cfg in manifest.harnesses.items():
        for ext in h_cfg.get("extensions") or []:
            if not (folder / ext).is_file():
                errors.append(f"[harness.{h_name}] extension file missing: {ext}")
        prompt = h_cfg.get("append_system_prompt")
        if prompt and not (folder / prompt).is_file():
            errors.append(f"[harness.{h_name}] append_system_prompt file missing: {prompt}")
    for rt in manifest.needs:
        if rt not in KNOWN_RUNTIMES:
            errors.append(f"unknown runtime in needs: {rt!r} (known: {sorted(KNOWN_RUNTIMES)})")
    return errors
