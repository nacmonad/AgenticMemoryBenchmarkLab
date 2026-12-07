"""Canonical request/response cassette recording and deterministic replay."""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .crypto import canonical_json_bytes, sha256_hex

DEFAULT_VOLATILE_FIELDS = frozenset({"user"})


def cassette_request_key(
    request_json: dict[str, Any],
    *,
    volatile_fields: frozenset[str] = DEFAULT_VOLATILE_FIELDS,
) -> str:
    """Deterministic SHA-256 key over canonical request JSON excluding volatile fields."""
    cleaned = {k: v for k, v in request_json.items() if k not in volatile_fields}
    return sha256_hex(canonical_json_bytes(cleaned))


@dataclass(frozen=True)
class CassetteEntry:
    key: str
    status: int
    content_type: str
    response_body: bytes
    headers: dict[str, str]


class CassetteRecorder:
    """Appends recorded upstream exchanges to a JSONL cassette file."""

    def __init__(self, path: Path, *, volatile_fields: frozenset[str] = DEFAULT_VOLATILE_FIELDS) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.volatile_fields = volatile_fields
        if not self.path.exists():
            header = {
                "kind": "membench_cassette",
                "version": 2,
                "volatile_fields": sorted(volatile_fields),
            }
            self.path.write_text(json.dumps(header, sort_keys=True) + "\n", encoding="utf-8")

    def record(
        self,
        *,
        request_json: dict[str, Any],
        status: int,
        content_type: str,
        response_body: bytes,
        headers: dict[str, str] | None = None,
    ) -> str:
        key = cassette_request_key(request_json, volatile_fields=self.volatile_fields)
        entry = {
            "key": key,
            "status": status,
            "content_type": content_type,
            "headers": headers or {},
            "response_body_b64": base64.b64encode(response_body).decode("ascii"),
        }
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, sort_keys=True) + "\n")
        return key


class CassettePlayer:
    """Replays recorded responses by canonical request hash (FIFO per key)."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.volatile_fields: frozenset[str] = DEFAULT_VOLATILE_FIELDS
        self._entries: dict[str, list[CassetteEntry]] = {}
        self._cursors: dict[str, int] = {}
        self._load()

    def _load(self) -> None:
        for idx, line in enumerate(self.path.read_text(encoding="utf-8").splitlines()):
            if not line.strip():
                continue
            obj = json.loads(line)
            if idx == 0 and obj.get("kind") == "membench_cassette":
                self.volatile_fields = frozenset(obj.get("volatile_fields") or DEFAULT_VOLATILE_FIELDS)
                continue
            entry = CassetteEntry(
                key=str(obj["key"]),
                status=int(obj["status"]),
                content_type=str(obj.get("content_type") or "application/json"),
                response_body=base64.b64decode(obj["response_body_b64"]),
                headers=dict(obj.get("headers") or {}),
            )
            self._entries.setdefault(entry.key, []).append(entry)

    def lookup(self, request_json: dict[str, Any]) -> CassetteEntry:
        key = cassette_request_key(request_json, volatile_fields=self.volatile_fields)
        bucket = self._entries.get(key)
        if not bucket:
            raise KeyError(f"cassette miss for request hash {key}")
        idx = self._cursors.get(key, 0)
        entry = bucket[min(idx, len(bucket) - 1)]
        self._cursors[key] = idx + 1
        return entry
