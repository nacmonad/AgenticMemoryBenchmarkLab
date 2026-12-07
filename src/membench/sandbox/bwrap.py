"""BubblewrapSandbox: Docker-free Linux namespace isolation with Unix-socket gateway tunnel.

Fixes from v1 laptop runs baked in by default:
- Sandbox roots always live under MEMBENCH_HOME/sandboxes/ (never /tmp).
- Merged-/usr symlink handling (/bin, /lib, /lib64, /sbin checked for symlinks vs dirs).
- Private net/pid/ipc/uts namespaces; gateway reachable ONLY through Unix-socket bridge.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import time
from pathlib import Path

from .base import ExecResult, SandboxBackend, SandboxError, SandboxSpec
from .forwarder import SANDBOX_BRIDGE_SCRIPT, HostUnixForwarder


def is_bwrap_available() -> bool:
    """Check whether bwrap binary exists and can create an isolated network namespace."""
    if not shutil.which("bwrap"):
        return False
    try:
        res = subprocess.run(
            ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--unshare-net", "--", "true"],
            capture_output=True,
            timeout=5,
            check=False,
        )
        return res.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


class BubblewrapSandbox(SandboxBackend):
    name = "bwrap"
    isolated = True

    def __init__(self, spec: SandboxSpec) -> None:
        super().__init__(spec)
        self._forwarder: HostUnixForwarder | None = None
        self._sock_path = self.sock_dir / "gateway.sock"

    async def start(self) -> None:
        if not shutil.which("bwrap"):
            raise SandboxError("bwrap binary not found on PATH")
        self._prepare_host_dirs()
        (self.sock_dir / "bridge.py").write_text(SANDBOX_BRIDGE_SCRIPT, encoding="utf-8")
        self._forwarder = HostUnixForwarder(
            self._sock_path, self.spec.gateway_tcp_host, self.spec.gateway_tcp_port
        )
        await self._forwarder.start()

    def _base_bwrap_args(self) -> list[str]:
        args = [
            "bwrap",
            "--die-with-parent",
            "--unshare-pid",
            "--unshare-ipc",
            "--unshare-uts",
            "--hostname",
            "membench-sandbox",
            "--dev",
            "/dev",
            "--proc",
            "/proc",
        ]
        if not self.spec.allow_network:
            args.append("--unshare-net")

        # Bind system /usr read-only and handle merged-/usr symlinks vs real directories cleanly
        if Path("/usr").exists():
            args.extend(["--ro-bind", "/usr", "/usr"])
        for entry in ("/bin", "/lib", "/lib64", "/sbin"):
            p = Path(entry)
            if p.is_symlink():
                args.extend(["--symlink", os.readlink(p), entry])
            elif p.is_dir():
                args.extend(["--ro-bind", entry, entry])
        for etc_item in ("/etc/resolv.conf", "/etc/hosts", "/etc/ssl", "/etc/ca-certificates", "/etc/passwd", "/etc/group"):
            if Path(etc_item).exists():
                args.extend(["--ro-bind", etc_item, etc_item])

        # Writable session mounts (never host /tmp)
        args.extend(
            [
                "--bind",
                str(self.app_dir),
                "/app",
                "--bind",
                str(self.memlab_dir),
                "/memlab",
                "--bind",
                str(self.tmp_dir),
                "/tmp",
                "--bind",
                str(self.tmp_dir),
                "/var/tmp",
                "--bind",
                str(self.home_dir),
                "/root",
                "--bind",
                str(self.sock_dir),
                "/run/membench",
                "--ro-bind",
                str(self.root / ".memlab-sandbox"),
                "/.memlab-sandbox",
            ]
        )

        # Read-only benchmark mounts (e.g. /app/trajectories during study sessions)
        for container_path, host_path in sorted(self.spec.ro_mounts.items()):
            args.extend(["--ro-bind", str(Path(host_path).resolve()), container_path])

        return args

    async def exec(
        self,
        command: str,
        *,
        env: dict[str, str] | None = None,
        cwd: str | None = None,
        timeout_sec: float = 600.0,
    ) -> ExecResult:
        t0 = time.monotonic()
        workdir = cwd or self.spec.workdir
        # Start the in-namespace TCP->Unix bridge, wait for readiness, run command, clean up bridge
        wrapped = (
            f"python3 /run/membench/bridge.py /run/membench/gateway.sock "
            f"{self.spec.sandbox_gateway_port} /tmp/.gw-ready &\n"
            "GW_PID=$!\n"
            "for _ in $(seq 1 50); do [ -f /tmp/.gw-ready ] && break; sleep 0.05; done\n"
            "trap 'kill $GW_PID 2>/dev/null || true' EXIT\n"
            f"cd {workdir}\n"
            f"{command}\n"
        )
        cmd = [*self._base_bwrap_args(), "--chdir", workdir, "--", "bash", "-c", wrapped]
        proc_env = {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "HOME": "/root",
            "TMPDIR": "/tmp",
            "LANG": "C.UTF-8",
        }
        proc_env.update(self.spec.extra_env)
        if env:
            proc_env.update(env)

        proc = await asyncio.create_subprocess_exec(
            *cmd,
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
        if self._forwarder is not None:
            await self._forwarder.stop()
            self._forwarder = None
