"""Cryptographic primitives for Gateway v2: canonical hashing, Ed25519 signing, and Merkle roots."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

GENESIS_HASH = "0" * 64
SIGNED_TOKEN_PREFIX = "mlt1."


def canonical_json_bytes(obj: Any) -> bytes:
    """Deterministic UTF-8 JSON representation for hashing and signing."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sha256_hex(data: bytes | str) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def hash_chain_entry(prev_hash: str, payload: dict[str, Any]) -> str:
    """Compute next link in a per-session hash chain."""
    body = canonical_json_bytes({"prev_hash": prev_hash, "payload": payload})
    return sha256_hex(body)


def merkle_root(hashes: list[str]) -> str:
    """Deterministic binary SHA-256 Merkle root over hex-encoded leaf hashes."""
    if not hashes:
        return GENESIS_HASH
    level = sorted(hashes)
    while len(level) > 1:
        if len(level) % 2 == 1:
            level.append(level[-1])
        next_level: list[str] = []
        for i in range(0, len(level), 2):
            next_level.append(sha256_hex((level[i] + level[i + 1]).encode("ascii")))
        level = next_level
    return level[0]


def _b64u_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64u_decode(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + pad)


@dataclass(frozen=True)
class Ed25519Signer:
    """Ed25519 notary/token signing keypair."""

    private_key: Ed25519PrivateKey
    public_key: Ed25519PublicKey
    key_id: str

    @classmethod
    def generate(cls) -> Ed25519Signer:
        priv = Ed25519PrivateKey.generate()
        pub = priv.public_key()
        pub_raw = pub.public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )
        return cls(private_key=priv, public_key=pub, key_id=sha256_hex(pub_raw)[:16])

    @classmethod
    def load_or_create(cls, path: Path) -> Ed25519Signer:
        if path.exists():
            priv = serialization.load_pem_private_key(path.read_bytes(), password=None)
            if not isinstance(priv, Ed25519PrivateKey):
                raise ValueError(f"{path} is not an Ed25519 private key")
            pub = priv.public_key()
            pub_raw = pub.public_bytes(
                encoding=serialization.Encoding.Raw,
                format=serialization.PublicFormat.Raw,
            )
            return cls(private_key=priv, public_key=pub, key_id=sha256_hex(pub_raw)[:16])

        signer = cls.generate()
        path.parent.mkdir(parents=True, exist_ok=True)
        pem = signer.private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, pem)
        finally:
            os.close(fd)
        return signer

    def public_key_b64(self) -> str:
        raw = self.public_key.public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )
        return _b64u_encode(raw)

    def sign_bytes(self, data: bytes) -> str:
        return _b64u_encode(self.private_key.sign(data))

    def verify_bytes(self, data: bytes, sig_b64: str) -> bool:
        try:
            self.public_key.verify(_b64u_decode(sig_b64), data)
            return True
        except (InvalidSignature, ValueError):
            return False

    def sign_json(self, payload: dict[str, Any]) -> str:
        return self.sign_bytes(canonical_json_bytes(payload))

    def verify_json(self, payload: dict[str, Any], sig_b64: str) -> bool:
        return self.verify_bytes(canonical_json_bytes(payload), sig_b64)

    def issue_signed_token(self, claims: dict[str, Any]) -> str:
        """Issue a stateless Ed25519-signed session token: mlt1.<b64u_claims>.<b64u_sig>."""
        payload = dict(claims)
        payload.setdefault("jti", secrets.token_urlsafe(18))
        payload.setdefault("kid", self.key_id)
        encoded = _b64u_encode(canonical_json_bytes(payload))
        sig = self.sign_bytes(encoded.encode("ascii"))
        return f"{SIGNED_TOKEN_PREFIX}{encoded}.{sig}"

    def verify_signed_token(self, token: str) -> dict[str, Any] | None:
        """Verify and decode a signed session token, or return None if invalid."""
        if not token.startswith(SIGNED_TOKEN_PREFIX):
            return None
        rest = token[len(SIGNED_TOKEN_PREFIX) :]
        parts = rest.split(".")
        if len(parts) != 2:
            return None
        encoded, sig = parts
        if not self.verify_bytes(encoded.encode("ascii"), sig):
            return None
        try:
            claims = json.loads(_b64u_decode(encoded))
        except (ValueError, UnicodeDecodeError):
            return None
        return claims if isinstance(claims, dict) else None


def token_prefix(token: str) -> str:
    """Safe non-secret log prefix for any token."""
    if token.startswith(SIGNED_TOKEN_PREFIX):
        return f"mlt1:{sha256_hex(token)[:8]}"
    return token[:12]


def generate_opaque_token() -> str:
    return f"mlt_{secrets.token_urlsafe(24)}"
