"""SubprocessSandbox: non-isolated local backend for nested-container / unprivileged CI tests.

Explicitly sets `isolated = False` so it can NEVER be used for Official or Notarized runs,
while exercising the exact same directory layout, Unix-socket gateway forwarder, read-only
mounts, lifecycle scripts, checkpoints, and leak scans when nested namespaces are unavailable.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import socket
import sys
import time
from pathlib import Path

from .base import ExecResult, SandboxBackend, SandboxSpec
from .forwarder import SANDBOX_BRIDGE_SCRIPT, HostUnixForwarder


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class SubprocessSandbox(SandboxBackend):
    name = "subprocess"
    isolated = False

    def __init__(self, spec: SandboxSpec) -> None:
        super().__init__(spec)
        self._forwarder: HostUnixForwarder | None = None
        self._bridge_proc: asyncio.subprocess.Process | None = None
        self._sock_path = self.sock_dir / "gateway.sock"
        self._listen_port = _pick_free_port()

    @property
    def gateway_url_in_sandbox(self) -> str:
        return f"http://127.0.0.1:{self._listen_port}"

    async def start(self) -> None:
        self._prepare_host_dirs()
        # Materialize read-only mounts as symlinks under app_dir / root
        for container_path, host_path in sorted(self.spec.ro_mounts.items()):
            target = self.resolve_sandbox_path(container_path)
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.is_symlink() or target.is_file():
                target.unlink()
            target.symlink_to(Path(host_path).resolve())

        bridge_py = self.sock_dir / "bridge.py"
        bridge_py.write_text(SANDBOX_BRIDGE_SCRIPT, encoding="utf-8")
        self._forwarder = HostUnixForwarder(
            self._sock_path, self.spec.gateway_tcp_host, self.spec.gateway_tcp_port
        )
        await self._forwarder.start()

        ready_file = self.tmp_dir / ".gw-ready"
        self._bridge_proc = await asyncio.create_subprocess_exec(
            sys.executable,
            str(bridge_py),
            str(self._sock_path),
            str(self._listen_port),
            str(ready_file),
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        for _ in range(100):
            if ready_file.exists():
                break
            await asyncio.sleep(0.02)

    async def exec(
        self,
        command: str,
        *,
        env: dict[str, str] | None = None,
        cwd: str | None = None,
        timeout_sec: float = 600.0,
    ) -> ExecResult:
        t0 = time.monotonic()
        host_cwd = self.resolve_sandbox_path(cwd or self.spec.workdir)
        host_cwd.mkdir(parents=True, exist_ok=True)

        proc_env = {
            "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
            "HOME": str(self.home_dir),
            "TMPDIR": str(self.tmp_dir),
            "LANG": "C.UTF-8",
            "MEMBENCH_SANDBOX_ROOT": str(self.root),
            "MEMBENCH_APP_DIR": str(self.app_dir),
            "MEMBENCH_MEMLAB_DIR": str(self.memlab_dir),
        }
        proc_env.update(self.spec.extra_env)
        if env:
            proc_env.update(env)

        proc = await asyncio.create_subprocess_exec(
            "bash",
            "-c",
            command,
            cwd=str(host_cwd),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=proc_env,
        )
        timed_out = False
        try:
            out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=timeout_sec)
            rc = proc.returncode if proc.returncode is not None else -1
        except TimeoutError:
            timed_out = True
            proc.kill()
            out_b, err_b = await proc.communicate()
            rc = 124

        return ExecResult(
            exit_code=rc,
            stdout=out_b.decode("utf-8", errors="replace"),
            stderr=err_b.decode("utf-8", errors="replace"),
            timed_out=timed_out,
            duration_ms=int((time.monotonic() - t0) * 1000),
        )

    async def stop(self) -> None:
        if self._bridge_proc is not None:
            with contextlib.suppress(ProcessLookupError):
                self._bridge_proc.terminate()
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self._bridge_proc.wait(), timeout=3.0)
            self._bridge_proc = None
        if self._forwarder is not None:
            await self._forwarder.stop()
            self._forwarder = None
