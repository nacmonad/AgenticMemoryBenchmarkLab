"""Stateless externalized store for Gateway v2 (SQLite WAL locally, Postgres/Redis in prod).

No HTTP worker keeps mutable session, reservation, linear-chain, or hash-chain state in RAM.
All concurrency-sensitive operations execute inside ACID transactions (`BEGIN IMMEDIATE` in
SQLite; row locks / `FOR UPDATE` in Postgres).
"""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .crypto import GENESIS_HASH, Ed25519Signer, hash_chain_entry, merkle_root, sha256_hex, token_prefix


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def utc_epoch_id() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d")


@dataclass(frozen=True)
class SessionRecord:
    session_id: str
    token_hash: str
    token_prefix: str
    labels: dict[str, Any]
    policy_dict: dict[str, Any]
    linear_chain: bool
    created_at: str
    revoked_at: str | None
    stored_bytes: int
    turn_index: int
    last_messages_count: int
    last_expected_prefix_hash: str | None
    req_seq: int
    req_chain_head: str
    ledger_seq: int
    ledger_chain_head: str


@dataclass(frozen=True)
class ReservationResult:
    ok: bool
    reservation_id: str | None = None
    denial_status: int = 200
    denial_code: str | None = None
    denial_message: str = ""


class GatewayStore(ABC):
    """Abstract store backing stateless gateway HTTP workers."""

    @abstractmethod
    def register_session(
        self,
        *,
        token: str,
        session_id: str,
        labels: dict[str, Any],
        policy_dict: dict[str, Any],
        linear_chain: bool,
    ) -> SessionRecord: ...

    @abstractmethod
    def get_session(self, token: str) -> SessionRecord | None: ...

    @abstractmethod
    def revoke_session(self, token: str) -> bool: ...

    @abstractmethod
    def list_sessions(self, *, active_only: bool = True) -> list[SessionRecord]: ...

    @abstractmethod
    def reserve_spend(
        self,
        *,
        budget_key: str | None,
        max_total_tokens: int | None,
        max_cost_usd: float | None,
        wallet_id: str | None,
        epoch_id: str,
        wallet_diem_limit: float | None,
        wallet_usd_limit: float | None,
        wallet_safety_margin: float,
        est_tokens: int,
        est_cost_usd: float,
    ) -> ReservationResult: ...

    @abstractmethod
    def settle_spend(
        self,
        *,
        reservation_id: str,
        actual_tokens: int,
        actual_diem: float,
        actual_usd: float,
        state: str,
    ) -> None: ...

    @abstractmethod
    def begin_linear_turn(
        self,
        *,
        token_hash: str,
        messages_count: int,
        prefix_hash_at_prev_len: str | None,
    ) -> tuple[bool, int, str]:
        """Atomically verify & lock linear conversation turn.

        Returns (ok, expected_turn_index, error_message).
        """

    @abstractmethod
    def finish_linear_turn(
        self,
        *,
        token_hash: str,
        turn_index: int,
        next_messages_count: int | None,
        next_expected_prefix_hash: str | None,
        succeeded: bool,
    ) -> None: ...

    @abstractmethod
    def try_consume_body_quota(self, token_hash: str, add_bytes: int, max_bytes: int) -> bool: ...

    @abstractmethod
    def append_request(self, session_id: str, record: dict[str, Any]) -> dict[str, Any]: ...

    @abstractmethod
    def append_ledger(self, session_id: str, record: dict[str, Any]) -> dict[str, Any]: ...

    @abstractmethod
    def get_budget_status(self, budget_key: str) -> dict[str, Any]: ...

    @abstractmethod
    def get_wallet_epoch_status(self, wallet_id: str, epoch_id: str) -> dict[str, Any]: ...

    @abstractmethod
    def get_session_requests(self, session_id: str) -> list[dict[str, Any]]: ...

    @abstractmethod
    def get_session_ledger(self, session_id: str) -> list[dict[str, Any]]: ...

    @abstractmethod
    def get_wallet_epoch_ledger(self, wallet_id: str, epoch_id: str) -> list[dict[str, Any]]: ...

    @abstractmethod
    def sign_checkpoint(self, signer: Ed25519Signer) -> dict[str, Any]: ...


_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    token_prefix TEXT NOT NULL,
    session_id TEXT NOT NULL UNIQUE,
    labels_json TEXT NOT NULL,
    policy_json TEXT NOT NULL,
    linear_chain INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    revoked_at TEXT,
    stored_bytes INTEGER NOT NULL DEFAULT 0,
    turn_index INTEGER NOT NULL DEFAULT 0,
    in_flight_turn INTEGER NOT NULL DEFAULT 0,
    last_messages_count INTEGER NOT NULL DEFAULT 0,
    last_expected_prefix_hash TEXT,
    req_seq INTEGER NOT NULL DEFAULT 0,
    req_chain_head TEXT NOT NULL,
    ledger_seq INTEGER NOT NULL DEFAULT 0,
    ledger_chain_head TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS budgets (
    budget_key TEXT PRIMARY KEY,
    charged_tokens INTEGER NOT NULL DEFAULT 0,
    reserved_tokens INTEGER NOT NULL DEFAULT 0,
    charged_cost_usd REAL NOT NULL DEFAULT 0.0,
    reserved_cost_usd REAL NOT NULL DEFAULT 0.0
);

CREATE TABLE IF NOT EXISTS wallet_epochs (
    wallet_id TEXT NOT NULL,
    epoch_id TEXT NOT NULL,
    spent_diem REAL NOT NULL DEFAULT 0.0,
    reserved_diem REAL NOT NULL DEFAULT 0.0,
    spent_usd REAL NOT NULL DEFAULT 0.0,
    reserved_usd REAL NOT NULL DEFAULT 0.0,
    PRIMARY KEY (wallet_id, epoch_id)
);

CREATE TABLE IF NOT EXISTS reservations (
    reservation_id TEXT PRIMARY KEY,
    budget_key TEXT,
    wallet_id TEXT,
    epoch_id TEXT NOT NULL,
    est_tokens INTEGER NOT NULL,
    est_cost_usd REAL NOT NULL,
    state TEXT NOT NULL,
    created_at TEXT NOT NULL,
    settled_at TEXT
);

CREATE TABLE IF NOT EXISTS request_log (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    seq_no INTEGER NOT NULL,
    prev_hash TEXT NOT NULL,
    entry_hash TEXT NOT NULL,
    record_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_request_session ON request_log(session_id, seq_no);

CREATE TABLE IF NOT EXISTS ledger_log (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    wallet_id TEXT,
    epoch_id TEXT,
    seq_no INTEGER NOT NULL,
    prev_hash TEXT NOT NULL,
    entry_hash TEXT NOT NULL,
    record_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ledger_session ON ledger_log(session_id, seq_no);
CREATE INDEX IF NOT EXISTS idx_ledger_wallet_epoch ON ledger_log(wallet_id, epoch_id);

CREATE TABLE IF NOT EXISTS checkpoints (
    checkpoint_id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    session_count INTEGER NOT NULL,
    merkle_root TEXT NOT NULL,
    signer_key_id TEXT NOT NULL,
    signature TEXT NOT NULL,
    payload_json TEXT NOT NULL
);
"""


class SqliteGatewayStore(GatewayStore):
    """ACID SQLite (WAL) implementation of GatewayStore for single-host & multi-process setups."""

    def __init__(self, db_path: Path, *, jsonl_dir: Path | None = None) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.jsonl_dir = Path(jsonl_dir) if jsonl_dir else None
        if self.jsonl_dir:
            self.jsonl_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with self._connect() as conn:
            conn.executescript(_SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA busy_timeout=30000")
        return conn

    def _mirror_jsonl(self, filename: str, entry: dict[str, Any]) -> None:
        if not self.jsonl_dir:
            return
        path = self.jsonl_dir / filename
        line = json.dumps(entry, sort_keys=True, ensure_ascii=False) + "\n"
        with open(path, "a", encoding="utf-8") as f:
            f.write(line)

    @staticmethod
    def _row_to_session(row: sqlite3.Row) -> SessionRecord:
        return SessionRecord(
            session_id=row["session_id"],
            token_hash=row["token_hash"],
            token_prefix=row["token_prefix"],
            labels=json.loads(row["labels_json"]),
            policy_dict=json.loads(row["policy_json"]),
            linear_chain=bool(row["linear_chain"]),
            created_at=row["created_at"],
            revoked_at=row["revoked_at"],
            stored_bytes=int(row["stored_bytes"]),
            turn_index=int(row["turn_index"]),
            last_messages_count=int(row["last_messages_count"]),
            last_expected_prefix_hash=row["last_expected_prefix_hash"],
            req_seq=int(row["req_seq"]),
            req_chain_head=row["req_chain_head"],
            ledger_seq=int(row["ledger_seq"]),
            ledger_chain_head=row["ledger_chain_head"],
        )

    def register_session(
        self,
        *,
        token: str,
        session_id: str,
        labels: dict[str, Any],
        policy_dict: dict[str, Any],
        linear_chain: bool,
    ) -> SessionRecord:
        th = sha256_hex(token)
        pref = token_prefix(token)
        now = utc_now_iso()
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute(
                    """
                    INSERT INTO sessions (
                        token_hash, token_prefix, session_id, labels_json, policy_json,
                        linear_chain, created_at, req_chain_head, ledger_chain_head
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        th,
                        pref,
                        session_id,
                        json.dumps(labels, sort_keys=True),
                        json.dumps(policy_dict, sort_keys=True),
                        1 if linear_chain else 0,
                        now,
                        GENESIS_HASH,
                        GENESIS_HASH,
                    ),
                )
                row = conn.execute("SELECT * FROM sessions WHERE token_hash = ?", (th,)).fetchone()
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            self._mirror_jsonl(
                "sessions.jsonl",
                {
                    "event": "registered",
                    "ts": now,
                    "session_id": session_id,
                    "token_hash": th,
                    "token_prefix": pref,
                    "labels": labels,
                    "linear_chain": linear_chain,
                },
            )
            return self._row_to_session(row)

    def get_session(self, token: str) -> SessionRecord | None:
        th = sha256_hex(token)
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM sessions WHERE token_hash = ? AND revoked_at IS NULL",
                (th,),
            ).fetchone()
            return self._row_to_session(row) if row else None

    def revoke_session(self, token: str) -> bool:
        th = sha256_hex(token)
        now = utc_now_iso()
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                cur = conn.execute(
                    "UPDATE sessions SET revoked_at = ? WHERE token_hash = ? AND revoked_at IS NULL",
                    (now, th),
                )
                changed = cur.rowcount > 0
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            if changed:
                self._mirror_jsonl(
                    "sessions.jsonl",
                    {"event": "revoked", "ts": now, "token_hash": th, "token_prefix": token_prefix(token)},
                )
            return changed

    def list_sessions(self, *, active_only: bool = True) -> list[SessionRecord]:
        sql = "SELECT * FROM sessions"
        if active_only:
            sql += " WHERE revoked_at IS NULL"
        sql += " ORDER BY created_at ASC"
        with self._connect() as conn:
            return [self._row_to_session(r) for r in conn.execute(sql).fetchall()]

    def reserve_spend(
        self,
        *,
        budget_key: str | None,
        max_total_tokens: int | None,
        max_cost_usd: float | None,
        wallet_id: str | None,
        epoch_id: str,
        wallet_diem_limit: float | None,
        wallet_usd_limit: float | None,
        wallet_safety_margin: float,
        est_tokens: int,
        est_cost_usd: float,
    ) -> ReservationResult:
        res_id = f"res_{uuid.uuid4().hex[:16]}"
        now = utc_now_iso()
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                if budget_key:
                    conn.execute(
                        "INSERT OR IGNORE INTO budgets (budget_key) VALUES (?)",
                        (budget_key,),
                    )
                    b = conn.execute(
                        "SELECT * FROM budgets WHERE budget_key = ?", (budget_key,)
                    ).fetchone()
                    committed_tokens = int(b["charged_tokens"]) + int(b["reserved_tokens"])
                    committed_usd = float(b["charged_cost_usd"]) + float(b["reserved_cost_usd"])
                    if max_total_tokens is not None and committed_tokens >= max_total_tokens:
                        conn.execute("ROLLBACK")
                        return ReservationResult(
                            ok=False,
                            denial_status=429,
                            denial_code="membench_budget_exhausted",
                            denial_message=(
                                f"budget {budget_key!r} reached token cap "
                                f"({committed_tokens}/{max_total_tokens})"
                            ),
                        )
                    if max_cost_usd is not None and (committed_usd + est_cost_usd) > max_cost_usd:
                        conn.execute("ROLLBACK")
                        return ReservationResult(
                            ok=False,
                            denial_status=429,
                            denial_code="membench_budget_exhausted",
                            denial_message=(
                                f"budget {budget_key!r} cannot reserve ${est_cost_usd:.6f} "
                                f"(committed ${committed_usd:.6f} / cap ${max_cost_usd:.6f})"
                            ),
                        )

                if wallet_id:
                    conn.execute(
                        "INSERT OR IGNORE INTO wallet_epochs (wallet_id, epoch_id) VALUES (?, ?)",
                        (wallet_id, epoch_id),
                    )
                    w = conn.execute(
                        "SELECT * FROM wallet_epochs WHERE wallet_id = ? AND epoch_id = ?",
                        (wallet_id, epoch_id),
                    ).fetchone()
                    committed_diem = float(w["spent_diem"]) + float(w["reserved_diem"])
                    if wallet_diem_limit is not None:
                        effective_cap = wallet_diem_limit * wallet_safety_margin
                        if (committed_diem + est_cost_usd) > effective_cap:
                            conn.execute("ROLLBACK")
                            return ReservationResult(
                                ok=False,
                                denial_status=402,
                                denial_code="membench_allowance_exhausted",
                                denial_message=(
                                    f"wallet {wallet_id!r} epoch {epoch_id} cannot reserve "
                                    f"{est_cost_usd:.6f} DIEM "
                                    f"(committed {committed_diem:.6f} / effective cap {effective_cap:.6f})"
                                ),
                            )
                    if wallet_usd_limit is not None:
                        committed_w_usd = float(w["spent_usd"]) + float(w["reserved_usd"])
                        if wallet_usd_limit == 0.0 and wallet_diem_limit is None and est_cost_usd > 0:
                            conn.execute("ROLLBACK")
                            return ReservationResult(
                                ok=False,
                                denial_status=402,
                                denial_code="membench_allowance_exhausted",
                                denial_message=f"wallet {wallet_id!r} has USD limit 0 and no DIEM cap",
                            )
                        if wallet_usd_limit > 0 and (committed_w_usd + est_cost_usd) > wallet_usd_limit:
                            conn.execute("ROLLBACK")
                            return ReservationResult(
                                ok=False,
                                denial_status=402,
                                denial_code="membench_allowance_exhausted",
                                denial_message=(
                                    f"wallet {wallet_id!r} epoch {epoch_id} reached USD cap "
                                    f"({committed_w_usd:.6f}/{wallet_usd_limit:.6f})"
                                ),
                            )

                if budget_key:
                    conn.execute(
                        """
                        UPDATE budgets
                        SET reserved_tokens = reserved_tokens + ?,
                            reserved_cost_usd = reserved_cost_usd + ?
                        WHERE budget_key = ?
                        """,
                        (est_tokens, est_cost_usd, budget_key),
                    )
                if wallet_id:
                    conn.execute(
                        """
                        UPDATE wallet_epochs
                        SET reserved_diem = reserved_diem + ?
                        WHERE wallet_id = ? AND epoch_id = ?
                        """,
                        (est_cost_usd, wallet_id, epoch_id),
                    )
                conn.execute(
                    """
                    INSERT INTO reservations (
                        reservation_id, budget_key, wallet_id, epoch_id,
                        est_tokens, est_cost_usd, state, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, 'reserved', ?)
                    """,
                    (res_id, budget_key, wallet_id, epoch_id, est_tokens, est_cost_usd, now),
                )
                conn.execute("COMMIT")
                return ReservationResult(ok=True, reservation_id=res_id)
            except BaseException:
                conn.execute("ROLLBACK")
                raise

    def settle_spend(
        self,
        *,
        reservation_id: str,
        actual_tokens: int,
        actual_diem: float,
        actual_usd: float,
        state: str,
    ) -> None:
        now = utc_now_iso()
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                r = conn.execute(
                    "SELECT * FROM reservations WHERE reservation_id = ? AND state = 'reserved'",
                    (reservation_id,),
                ).fetchone()
                if r is None:
                    conn.execute("ROLLBACK")
                    return
                est_tokens = int(r["est_tokens"])
                est_usd = float(r["est_cost_usd"])
                budget_key = r["budget_key"]
                wallet_id = r["wallet_id"]
                epoch_id = r["epoch_id"]
                total_money = actual_diem + actual_usd

                if budget_key:
                    conn.execute(
                        """
                        UPDATE budgets
                        SET reserved_tokens = MAX(0, reserved_tokens - ?),
                            charged_tokens = charged_tokens + ?,
                            reserved_cost_usd = MAX(0.0, reserved_cost_usd - ?),
                            charged_cost_usd = charged_cost_usd + ?
                        WHERE budget_key = ?
                        """,
                        (est_tokens, actual_tokens, est_usd, total_money, budget_key),
                    )
                if wallet_id:
                    conn.execute(
                        """
                        UPDATE wallet_epochs
                        SET reserved_diem = MAX(0.0, reserved_diem - ?),
                            spent_diem = spent_diem + ?,
                            spent_usd = spent_usd + ?
                        WHERE wallet_id = ? AND epoch_id = ?
                        """,
                        (est_usd, actual_diem, actual_usd, wallet_id, epoch_id),
                    )
                conn.execute(
                    "UPDATE reservations SET state = ?, settled_at = ? WHERE reservation_id = ?",
                    (state, now, reservation_id),
                )
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise

    def begin_linear_turn(
        self,
        *,
        token_hash: str,
        messages_count: int,
        prefix_hash_at_prev_len: str | None,
    ) -> tuple[bool, int, str]:
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute(
                    "SELECT turn_index, in_flight_turn, last_messages_count, last_expected_prefix_hash "
                    "FROM sessions WHERE token_hash = ? AND revoked_at IS NULL",
                    (token_hash,),
                ).fetchone()
                if row is None:
                    conn.execute("ROLLBACK")
                    return False, 0, "session not found"
                if int(row["in_flight_turn"]) != 0:
                    conn.execute("ROLLBACK")
                    return False, int(row["turn_index"]), "concurrent request attempted to fork linear session"

                turn_idx = int(row["turn_index"])
                prev_len = int(row["last_messages_count"])
                expected_hash = row["last_expected_prefix_hash"]
                if turn_idx > 0:
                    if messages_count <= prev_len:
                        conn.execute("ROLLBACK")
                        return (
                            False,
                            turn_idx,
                            f"linear chain violation: expected > {prev_len} messages, got {messages_count}",
                        )
                    if expected_hash and prefix_hash_at_prev_len != expected_hash:
                        conn.execute("ROLLBACK")
                        return (
                            False,
                            turn_idx,
                            "linear chain violation: message prefix does not match prior notarized turn",
                        )

                conn.execute(
                    "UPDATE sessions SET in_flight_turn = 1 WHERE token_hash = ?",
                    (token_hash,),
                )
                conn.execute("COMMIT")
                return True, turn_idx, ""
            except BaseException:
                conn.execute("ROLLBACK")
                raise

    def finish_linear_turn(
        self,
        *,
        token_hash: str,
        turn_index: int,
        next_messages_count: int | None,
        next_expected_prefix_hash: str | None,
        succeeded: bool,
    ) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                if succeeded and next_messages_count is not None:
                    conn.execute(
                        """
                        UPDATE sessions
                        SET in_flight_turn = 0,
                            turn_index = ?,
                            last_messages_count = ?,
                            last_expected_prefix_hash = ?
                        WHERE token_hash = ?
                        """,
                        (turn_index + 1, next_messages_count, next_expected_prefix_hash, token_hash),
                    )
                else:
                    conn.execute(
                        "UPDATE sessions SET in_flight_turn = 0 WHERE token_hash = ?",
                        (token_hash,),
                    )
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise

    def try_consume_body_quota(self, token_hash: str, add_bytes: int, max_bytes: int) -> bool:
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute(
                    "SELECT stored_bytes FROM sessions WHERE token_hash = ?",
                    (token_hash,),
                ).fetchone()
                if row is None:
                    conn.execute("ROLLBACK")
                    return False
                cur = int(row["stored_bytes"])
                if cur + add_bytes > max_bytes:
                    conn.execute("ROLLBACK")
                    return False
                conn.execute(
                    "UPDATE sessions SET stored_bytes = ? WHERE token_hash = ?",
                    (cur + add_bytes, token_hash),
                )
                conn.execute("COMMIT")
                return True
            except BaseException:
                conn.execute("ROLLBACK")
                raise

    def append_request(self, session_id: str, record: dict[str, Any]) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute(
                    "SELECT req_seq, req_chain_head FROM sessions WHERE session_id = ?",
                    (session_id,),
                ).fetchone()
                if row is not None:
                    seq = int(row["req_seq"]) + 1
                    prev = str(row["req_chain_head"])
                else:
                    seq = 1
                    prev = GENESIS_HASH
                payload = dict(record)
                payload["seq_no"] = seq
                payload["prev_hash"] = prev
                entry_hash = hash_chain_entry(prev, payload)
                payload["entry_hash"] = entry_hash
                conn.execute(
                    """
                    INSERT INTO request_log (id, session_id, seq_no, prev_hash, entry_hash, record_json)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(payload["id"]),
                        session_id,
                        seq,
                        prev,
                        entry_hash,
                        json.dumps(payload, sort_keys=True),
                    ),
                )
                if row is not None:
                    conn.execute(
                        "UPDATE sessions SET req_seq = ?, req_chain_head = ? WHERE session_id = ?",
                        (seq, entry_hash, session_id),
                    )
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            self._mirror_jsonl("requests.jsonl", payload)
            return payload

    def append_ledger(self, session_id: str, record: dict[str, Any]) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute(
                    "SELECT ledger_seq, ledger_chain_head FROM sessions WHERE session_id = ?",
                    (session_id,),
                ).fetchone()
                if row is not None:
                    seq = int(row["ledger_seq"]) + 1
                    prev = str(row["ledger_chain_head"])
                else:
                    seq = 1
                    prev = GENESIS_HASH
                payload = dict(record)
                payload["seq_no"] = seq
                payload["prev_hash"] = prev
                entry_hash = hash_chain_entry(prev, payload)
                payload["entry_hash"] = entry_hash
                conn.execute(
                    """
                    INSERT INTO ledger_log (
                        id, session_id, wallet_id, epoch_id, seq_no, prev_hash, entry_hash, record_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(payload["id"]),
                        session_id,
                        payload.get("wallet_id"),
                        payload.get("epoch_id"),
                        seq,
                        prev,
                        entry_hash,
                        json.dumps(payload, sort_keys=True),
                    ),
                )
                if row is not None:
                    conn.execute(
                        "UPDATE sessions SET ledger_seq = ?, ledger_chain_head = ? WHERE session_id = ?",
                        (seq, entry_hash, session_id),
                    )
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            self._mirror_jsonl("ledger.jsonl", payload)
            return payload

    def get_budget_status(self, budget_key: str) -> dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM budgets WHERE budget_key = ?", (budget_key,)).fetchone()
            if row is None:
                return {
                    "budget_key": budget_key,
                    "charged_tokens": 0,
                    "reserved_tokens": 0,
                    "charged_cost_usd": 0.0,
                    "reserved_cost_usd": 0.0,
                }
            return dict(row)

    def get_wallet_epoch_status(self, wallet_id: str, epoch_id: str) -> dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM wallet_epochs WHERE wallet_id = ? AND epoch_id = ?",
                (wallet_id, epoch_id),
            ).fetchone()
            if row is None:
                return {
                    "wallet_id": wallet_id,
                    "epoch_id": epoch_id,
                    "spent_diem": 0.0,
                    "reserved_diem": 0.0,
                    "spent_usd": 0.0,
                    "reserved_usd": 0.0,
                }
            return dict(row)

    def get_session_requests(self, session_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT record_json FROM request_log WHERE session_id = ? ORDER BY seq_no ASC",
                (session_id,),
            ).fetchall()
            return [json.loads(r["record_json"]) for r in rows]

    def get_session_ledger(self, session_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT record_json FROM ledger_log WHERE session_id = ? ORDER BY seq_no ASC",
                (session_id,),
            ).fetchall()
            return [json.loads(r["record_json"]) for r in rows]

    def get_wallet_epoch_ledger(self, wallet_id: str, epoch_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT record_json FROM ledger_log WHERE wallet_id = ? AND epoch_id = ? ORDER BY id ASC",
                (wallet_id, epoch_id),
            ).fetchall()
            return [json.loads(r["record_json"]) for r in rows]

    def sign_checkpoint(self, signer: Ed25519Signer) -> dict[str, Any]:
        """Compute and sign a Merkle checkpoint over all sessions' hash-chain heads."""
        now = utc_now_iso()
        cp_id = f"cp_{uuid.uuid4().hex[:16]}"
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT session_id, req_seq, req_chain_head, ledger_seq, ledger_chain_head "
                "FROM sessions ORDER BY session_id ASC"
            ).fetchall()
            sessions_map = {
                r["session_id"]: {
                    "req_seq": int(r["req_seq"]),
                    "req_chain_head": r["req_chain_head"],
                    "ledger_seq": int(r["ledger_seq"]),
                    "ledger_chain_head": r["ledger_chain_head"],
                }
                for r in rows
            }
            leaves = [
                sha256_hex(f"{sid}:{info['req_chain_head']}:{info['ledger_chain_head']}")
                for sid, info in sessions_map.items()
            ]
            root = merkle_root(leaves)
            payload = {
                "checkpoint_id": cp_id,
                "created_at": now,
                "session_count": len(sessions_map),
                "merkle_root": root,
                "signer_key_id": signer.key_id,
                "signer_public_key": signer.public_key_b64(),
                "sessions": sessions_map,
            }
            sig = signer.sign_json(payload)
            conn.execute(
                """
                INSERT INTO checkpoints (
                    checkpoint_id, created_at, session_count, merkle_root,
                    signer_key_id, signature, payload_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cp_id,
                    now,
                    len(sessions_map),
                    root,
                    signer.key_id,
                    sig,
                    json.dumps(payload, sort_keys=True),
                ),
            )
        result = {"payload": payload, "signature": sig}
        self._mirror_jsonl("checkpoints.jsonl", result)
        return result


def verify_hash_chain(entries: list[dict[str, Any]]) -> tuple[bool, str]:
    """Verify integrity of a per-session request or ledger hash chain."""
    expected_prev = GENESIS_HASH
    for idx, raw in enumerate(entries, start=1):
        entry = dict(raw)
        claimed_hash = entry.pop("entry_hash", None)
        seq = entry.get("seq_no")
        prev = entry.get("prev_hash")
        if seq != idx:
            return False, f"sequence mismatch at index {idx}: got {seq}"
        if prev != expected_prev:
            return False, f"prev_hash mismatch at seq {idx}"
        recomputed = hash_chain_entry(prev, entry)
        if recomputed != claimed_hash:
            return False, f"entry_hash mismatch at seq {idx}"
        expected_prev = recomputed
    return True, f"verified {len(entries)} entries (head={expected_prev[:12]})"
