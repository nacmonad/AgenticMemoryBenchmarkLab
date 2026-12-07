"""Unix-domain-socket <-> TCP gateway forwarder for --network=none sandboxes.

Inside an isolated network namespace (`docker --network=none` or `bwrap --unshare-net`),
there is no route to the internet or host loopback. The host binds a Unix socket into the
sandbox (`HostUnixForwarder`), and a tiny stdlib Python bridge inside the sandbox listens
on `127.0.0.1:<port>` and tunnels exclusively to that Unix socket — reaching ONLY the
gateway's data port.

Uses `/proc/self/fd/<dir_fd>/<name>` when a socket path exceeds Linux's 104-byte AF_UNIX
limit so arbitrarily deep `MEMBENCH_HOME` paths never hit `AF_UNIX path too long`.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import socket
from pathlib import Path


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while True:
            data = await reader.read(65536)
            if not data:
                break
            writer.write(data)
            await writer.drain()
    except (ConnectionError, OSError):
        pass
    finally:
        with contextlib.suppress(OSError):
            writer.close()


def _bind_unix_socket(socket_path: Path) -> socket.socket:
    """Bind an AF_UNIX listening socket, safely handling paths > 100 bytes on Linux."""
    socket_path.parent.mkdir(parents=True, exist_ok=True)
    if socket_path.exists():
        socket_path.unlink()

    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    raw = str(socket_path)
    if len(raw.encode("utf-8")) <= 100:
        sock.bind(raw)
    else:
        dir_fd = os.open(socket_path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            sock.bind(f"/proc/self/fd/{dir_fd}/{socket_path.name}")
        finally:
            os.close(dir_fd)
    sock.listen(128)
    sock.setblocking(False)
    os.chmod(socket_path, 0o666)
    return sock


class HostUnixForwarder:
    """Listens on a host Unix socket and forwards every connection to the gateway's TCP data port."""

    def __init__(self, socket_path: Path, target_host: str, target_port: int) -> None:
        self.socket_path = Path(socket_path)
        self.target_host = target_host
        self.target_port = target_port
        self._server: asyncio.AbstractServer | None = None

    async def start(self) -> None:
        bound_sock = _bind_unix_socket(self.socket_path)

        async def _handle(client_r: asyncio.StreamReader, client_w: asyncio.StreamWriter) -> None:
            try:
                up_r, up_w = await asyncio.open_connection(self.target_host, self.target_port)
            except OSError:
                with contextlib.suppress(OSError):
                    client_w.close()
                return
            await asyncio.gather(_pipe(client_r, up_w), _pipe(up_r, client_w), return_exceptions=True)

        self._server = await asyncio.start_unix_server(_handle, sock=bound_sock)

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            with contextlib.suppress(Exception):
                await self._server.wait_closed()
            self._server = None
        with contextlib.suppress(OSError):
            if self.socket_path.exists():
                self.socket_path.unlink()


# Stdlib-only Python TCP -> Unix socket bridge executed inside the sandbox namespace.
SANDBOX_BRIDGE_SCRIPT = r"""
import asyncio, os, signal, sys

sock_path = sys.argv[1]
listen_port = int(sys.argv[2])
ready_file = sys.argv[3]

def open_unix_target(path):
    if len(path.encode("utf-8")) <= 100:
        return path, None
    fd = os.open(os.path.dirname(path), os.O_RDONLY | os.O_DIRECTORY)
    return f"/proc/self/fd/{fd}/{os.path.basename(path)}", fd

async def pipe(r, w):
    try:
        while True:
            chunk = await r.read(65536)
            if not chunk:
                break
            w.write(chunk)
            await w.drain()
    except OSError:
        pass
    finally:
        try:
            w.close()
        except OSError:
            pass

async def handle(cr, cw):
    target, fd = open_unix_target(sock_path)
    try:
        ur, uw = await asyncio.open_unix_connection(target)
    except OSError:
        try:
            cw.close()
        except OSError:
            pass
        return
    finally:
        if fd is not None:
            os.close(fd)
    await asyncio.gather(pipe(cr, uw), pipe(ur, cw), return_exceptions=True)

async def main():
    srv = await asyncio.start_server(handle, "127.0.0.1", listen_port)
    with open(ready_file, "w") as f:
        f.write("ready\n")
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:
            pass
    await stop.wait()
    srv.close()
    await srv.wait_closed()

asyncio.run(main())
""".strip()
