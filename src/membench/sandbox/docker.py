"""DockerSandbox: container-isolated session runner with --network=none + Unix-socket gateway tunnel."""

from __future__ import annotations

import asyncio
import shutil
import subprocess
import time
import uuid
from pathlib import Path

from .base import ExecResult, SandboxBackend, SandboxError, SandboxSpec
from .forwarder import SANDBOX_BRIDGE_SCRIPT, HostUnixForwarder


def is_docker_available() -> bool:
    if not shutil.which("docker"):
        return False
    try:
        res = subprocess.run(["docker", "info"], capture_output=True, timeout=5, check=False)
        return res.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def build_sandbox_image(
    *,
    tag: str = "membench-pi:1.5.2",
    network_mode: str = "default",
    dockerfile_dir: Path | None = None,
) -> None:
    """Build the pinned sandbox image (configurable network mode for corporate/VPN/laptop setups)."""
    ctx_dir = dockerfile_dir or (Path(__file__).parent / "docker")
    cmd = ["docker", "build", "-t", tag]
    if network_mode and network_mode != "default":
        cmd.extend(["--network", network_mode])
    cmd.append(str(ctx_dir))
    subprocess.run(cmd, check=True)


class DockerSandbox(SandboxBackend):
    name = "docker"
    isolated = True

    def __init__(self, spec: SandboxSpec) -> None:
        super().__init__(spec)
        self._forwarder: HostUnixForwarder | None = None
        self._sock_path = self.sock_dir / "gateway.sock"
        self._container_name = f"membench-{uuid.uuid4().hex[:12]}"
        self._started = False

    async def start(self) -> None:
        if not shutil.which("docker"):
            raise SandboxError("docker binary not found on PATH")
        self._prepare_host_dirs()
        (self.sock_dir / "bridge.py").write_text(SANDBOX_BRIDGE_SCRIPT, encoding="utf-8")
        self._forwarder = HostUnixForwarder(
            self._sock_path, self.spec.gateway_tcp_host, self.spec.gateway_tcp_port
        )
        await self._forwarder.start()

        cmd = [
            "docker",
            "run",
            "-d",
            "--rm",
            "--name",
            self._container_name,
            "--hostname",
            "membench-sandbox",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--network",
            "bridge" if self.spec.allow_network else "none",
            "-v",
            f"{self.app_dir}:/app:rw",
            "-v",
            f"{self.memlab_dir}:/memlab:rw",
            "-v",
            f"{self.tmp_dir}:/tmp:rw",
            "-v",
            f"{self.sock_dir}:/run/membench:rw",
            "-v",
            f"{self.root / '.memlab-sandbox'}:/.memlab-sandbox:ro",
        ]
        for container_path, host_path in sorted(self.spec.ro_mounts.items()):
            cmd.extend(["-v", f"{Path(host_path).resolve()}:{container_path}:ro"])

        # Container runs the local TCP->Unix gateway bridge as PID 1 until stopped
        cmd.extend(
            [
                self.spec.docker_image,
                "python3",
                "/run/membench/bridge.py",
                "/run/membench/gateway.sock",
                str(self.spec.sandbox_gateway_port),
                "/tmp/.gw-ready",
            ]
        )

        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
        _, err_b = await proc.communicate()
        if proc.returncode != 0:
            await self._forwarder.stop()
            raise SandboxError(f"docker run failed: {err_b.decode('utf-8', errors='replace')}")
        self._started = True

        # Wait briefly for the gateway bridge inside the container to come up
        ready = self.tmp_dir / ".gw-ready"
        for _ in range(100):
            if ready.exists():
                break
            await asyncio.sleep(0.05)

    async def exec(
        self,
        command: str,
        *,
        env: dict[str, str] | None = None,
        cwd: str | None = None,
        timeout_sec: float = 600.0,
    ) -> ExecResult:
        if not self._started:
            raise SandboxError("DockerSandbox not started")
        t0 = time.monotonic()
        workdir = cwd or self.spec.workdir
        cmd = ["docker", "exec", "-w", workdir]
        merged_env = dict(self.spec.extra_env)
        if env:
            merged_env.update(env)
        for k, v in sorted(merged_env.items()):
            cmd.extend(["-e", f"{k}={v}"])
        cmd.extend([self._container_name, "bash", "-c", command])

        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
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
        if self._started:
            proc = await asyncio.create_subprocess_exec(
                "docker", "rm", "-f", self._container_name, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL
            )
            await proc.communicate()
            self._started = False
        if self._forwarder is not None:
            await self._forwarder.stop()
            self._forwarder = None
