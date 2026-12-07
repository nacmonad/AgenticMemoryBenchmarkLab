"""Content-addressed /memlab/memory checkpointing, restoration, and diffing."""

from __future__ import annotations

import difflib
import hashlib
import io
import os
import shutil
import tarfile
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class SnapshotInfo:
    sha256: str
    archive_path: Path
    file_count: int
    total_bytes: int


def snapshot_memory_dir(memory_dir: Path, snapshots_root: Path) -> SnapshotInfo:
    """Create a deterministic, content-addressed tar snapshot of `/memlab/memory`."""
    memory_dir = Path(memory_dir).resolve()
    snapshots_root = Path(snapshots_root).resolve()
    snapshots_root.mkdir(parents=True, exist_ok=True)

    buf = io.BytesIO()
    file_count = 0
    total_bytes = 0
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.USTAR_FORMAT) as tf:
        if memory_dir.is_dir():
            rel_files: list[Path] = []
            for dp, dns, fns in os.walk(memory_dir):
                dns.sort()
                for fn in sorted(fns):
                    p = Path(dp) / fn
                    if p.is_file() and not p.is_symlink():
                        rel_files.append(p)
            for p in rel_files:
                data = p.read_bytes()
                rel = p.relative_to(memory_dir).as_posix()
                info = tarfile.TarInfo(name=rel)
                info.size = len(data)
                info.mtime = 0
                info.uid = 0
                info.gid = 0
                info.uname = ""
                info.gname = ""
                info.mode = 0o644
                tf.addfile(info, io.BytesIO(data))
                file_count += 1
                total_bytes += len(data)

    raw = buf.getvalue()
    digest = hashlib.sha256(raw).hexdigest()
    target = snapshots_root / f"{digest}.tar"
    if not target.exists():
        tmp = snapshots_root / f".{digest}.tar.tmp"
        tmp.write_bytes(raw)
        os.replace(tmp, target)
    return SnapshotInfo(sha256=digest, archive_path=target, file_count=file_count, total_bytes=total_bytes)


def restore_memory_snapshot(snapshot_hash: str, snapshots_root: Path, dest_memory_dir: Path) -> None:
    """Restore a content-addressed memory snapshot cleanly into `dest_memory_dir`."""
    archive = Path(snapshots_root).resolve() / f"{snapshot_hash}.tar"
    if not archive.is_file():
        raise FileNotFoundError(f"memory snapshot {snapshot_hash} not found at {archive}")

    dest = Path(dest_memory_dir).resolve()
    if dest.exists():
        # Ensure read-only files (e.g. oracle) can be cleared before restoring
        for dp, _dns, fns in os.walk(dest):
            for fn in fns:
                p = Path(dp) / fn
                try:
                    os.chmod(p, 0o644)
                except OSError:
                    pass
        shutil.rmtree(dest)
    dest.mkdir(parents=True, exist_ok=True)

    with tarfile.open(archive, mode="r") as tf:
        for member in tf.getmembers():
            if not member.isfile():
                continue
            target = (dest / member.name).resolve()
            if dest not in target.parents and target != dest:
                raise ValueError(f"snapshot member escapes memory_dir: {member.name!r}")
            target.parent.mkdir(parents=True, exist_ok=True)
            fobj = tf.extractfile(member)
            if fobj is not None:
                target.write_bytes(fobj.read())


def unified_memory_diff(before_text: str, after_text: str, *, from_label: str, to_label: str) -> str:
    """Produce a human-readable unified diff between two session memory exports."""
    lines = difflib.unified_diff(
        before_text.splitlines(keepends=True),
        after_text.splitlines(keepends=True),
        fromfile=from_label,
        tofile=to_label,
    )
    return "".join(lines)
