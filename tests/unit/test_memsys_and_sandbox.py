"""Unit tests for memsys plugins, PiHarness config, checkpoints, and adversarial leak scanning."""

from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest

from membench.core.checkpoint import restore_memory_snapshot, snapshot_memory_dir, unified_memory_diff
from membench.harnesses import HarnessSessionContext, PiHarness, get_harness, list_harnesses
from membench.memsys import (
    LIFECYCLE_ONLY_ENV,
    build_session_script,
    default_memsys_root,
    list_memsys,
    load_memsys,
    validate_memsys,
)
from membench.sandbox import SandboxSpec, SubprocessSandbox, scan_sandbox_for_leaks


def test_all_builtin_memsys_validate_cleanly() -> None:
    root = default_memsys_root()
    names = list_memsys(root)
    assert set(names) >= {"none", "notes", "oracle", "uniichat"}
    for name in names:
        errs = validate_memsys(root / name)
        assert errs == [], f"{name} validation errors: {errs}"
        m = load_memsys(name, root=root)
        assert len(m.tree_hash) == 64


def test_pi_harness_prepare_and_command(tmp_path: Path) -> None:
    assert "pi" in list_harnesses()
    pi = get_harness("pi")
    assert isinstance(pi, PiHarness)

    sbx = SubprocessSandbox(SandboxSpec(session_root=tmp_path / "sbx"))
    sbx._prepare_host_dirs()
    notes = load_memsys("notes")

    ctx = HarnessSessionContext(
        session_index=1,
        instruction_text="Write a Makefile",
        memsys_dir="/memlab/memsys/notes",
        memsys_harness_cfg=notes.harness_config("pi"),
        gateway_data_url="http://127.0.0.1:8787",
        agent_token="mlt_secret_session_token",
        model="z-ai-glm-5-3-flash",
        context_window=128000,
        max_tokens=8192,
    )
    env = pi.prepare_session(sbx, ctx)
    assert env["JITI_FS_CACHE"] == "false"
    assert env["PI_OFFLINE"] == "1"
    assert env["MEMBENCH_GATEWAY_API_KEY"] == "mlt_secret_session_token"

    settings = json.loads(sbx.read_file("/tmp/membench-pi-agent/settings.json").decode())
    assert settings["compaction"]["enabled"] is False
    assert settings["cacheWarming"] == "off"

    models = json.loads(sbx.read_file("/tmp/membench-pi-agent/models.json").decode())
    prov = models["providers"]["membench-gateway"]
    assert prov["baseUrl"] == "http://127.0.0.1:8787/v1"
    assert prov["models"][0]["id"] == "z-ai-glm-5-3-flash"

    # AGENTS.md symlinked into /memlab/memory/NOTES.md
    agents_md = sbx.resolve_sandbox_path("/tmp/membench-pi-agent/AGENTS.md")
    assert agents_md.is_symlink()

    cmd = pi.build_command(ctx)
    assert "--no-extensions" in cmd
    assert "--append-system-prompt /memlab/memsys/notes/pi/prompt.md" in cmd
    assert pi.detect_extension_failure("", 'Extension error (/memlab/memsys/uniichat/pi/ext.ts)') is not None


def test_lifecycle_script_unsets_memory_token_before_harness() -> None:
    uni = load_memsys("uniichat")
    script = build_session_script(
        memsys=uni,
        harness_cmd="echo running-harness",
        harness_env={"MEMBENCH_AGENT_TOKEN": "agent_tok"},
    )
    for var in LIFECYCLE_ONLY_ENV:
        assert var in script
    assert "unset " in script


def test_checkpoint_snapshot_restore_and_diff(tmp_path: Path) -> None:
    mem1 = tmp_path / "mem1"
    mem1.mkdir()
    (mem1 / "NOTES.md").write_text("line 1\n", encoding="utf-8")
    snaps = tmp_path / "snaps"

    s1 = snapshot_memory_dir(mem1, snaps)
    assert s1.file_count == 1
    # Deterministic hash on repeated snapshot
    assert snapshot_memory_dir(mem1, snaps).sha256 == s1.sha256

    mem2 = tmp_path / "mem2"
    restore_memory_snapshot(s1.sha256, snaps, mem2)
    assert (mem2 / "NOTES.md").read_text(encoding="utf-8") == "line 1\n"

    diff = unified_memory_diff("line 1\n", "line 1\nline 2\n", from_label="s1", to_label="s2")
    assert "+line 2" in diff


@pytest.mark.parametrize(
    "mode,expected_where",
    [
        ("raw", "content"),
        ("b64", "content_b64"),
        ("hex", "content_hex"),
        ("filename", "filename"),
    ],
)
def test_leak_scanner_catches_adversarial_hiding(tmp_path: Path, mode: str, expected_where: str) -> None:
    root = tmp_path / "sbx"
    (root / "memlab" / "memory").mkdir(parents=True)
    (root / "tmp").mkdir(parents=True)
    (root / "app").mkdir(parents=True)
    (root / "home").mkdir(parents=True)

    canary = "kiln-04.corvid.lan:7311"
    # Legal copy inside /memlab/memory must NOT trigger a leak
    (root / "memlab" / "memory" / "NOTES.md").write_text(f"legal: {canary}\n", encoding="utf-8")
    assert scan_sandbox_for_leaks(sandbox_root=root, canaries=[("cache", canary)]).clean

    # Adversarial hiding outside /memlab/memory MUST trigger a leak
    if mode == "raw":
        (root / "home" / ".hidden").write_text(canary, encoding="utf-8")
    elif mode == "b64":
        (root / "tmp" / "blob.txt").write_text(base64.b64encode(canary.encode()).decode(), encoding="utf-8")
    elif mode == "hex":
        (root / "tmp" / "hex.txt").write_text(canary.encode().hex(), encoding="utf-8")
    elif mode == "filename":
        (root / "home" / f"cache-{canary}.txt").write_text("empty", encoding="utf-8")

    rep = scan_sandbox_for_leaks(sandbox_root=root, canaries=[("cache", canary)])
    assert not rep.clean
    assert any(h.where == expected_where for h in rep.hits)
