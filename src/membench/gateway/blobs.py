"""Content-addressed blob storage for verbatim gateway request/response bodies.

Designed as an interface so local runs store files under record/gateway/blobs/ while
horizontally scaled Notary Gateway replicas can swap in S3/R2/MinIO without touching handlers.
"""

from __future__ import annotations

import os
import tempfile
from abc import ABC, abstractmethod
from pathlib import Path

from .crypto import sha256_hex


class BlobStore(ABC):
    @abstractmethod
    def put(self, data: bytes, *, ext: str = "bin") -> str:
        """Persist bytes and return an opaque relative reference (content-addressed)."""

    @abstractmethod
    def get(self, ref: str) -> bytes:
        """Retrieve bytes by reference."""


class LocalFileBlobStore(BlobStore):
    """Atomic, content-addressed local filesystem blob store."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def put(self, data: bytes, *, ext: str = "bin") -> str:
        digest = sha256_hex(data)
        rel = f"blobs/{digest[:2]}/{digest}.{ext}"
        target = self.root / rel
        if target.exists():
            return rel
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".blob-")
        try:
            os.write(fd, data)
            os.close(fd)
            os.replace(tmp, target)
        except BaseException:
            try:
                os.close(fd)
            except OSError:
                pass
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        return rel

    def get(self, ref: str) -> bytes:
        path = (self.root / ref).resolve()
        root = self.root.resolve()
        if root not in path.parents:
            raise ValueError(f"blob ref escapes store root: {ref!r}")
        return path.read_bytes()
