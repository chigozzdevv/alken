"""Domain payload signatures using Substrate hotkey identities."""

from collections.abc import Mapping
from typing import Protocol

from bittensor.sp_core import ss58_decode, ss58_encode, verify_strict
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


class Signer(Protocol):
    ss58_address: str
    crypto_type: int

    def sign(self, data: bytes) -> bytes: ...


class ReplayKey:
    """An ephemeral ed25519 signer for offline rounds. No wallet access."""

    crypto_type = 0

    def __init__(self, *, fixture_seed: bytes | None = None) -> None:
        self._key = (
            Ed25519PrivateKey.generate()
            if fixture_seed is None
            else Ed25519PrivateKey.from_private_bytes(fixture_seed)
        )
        self.public_key = self._key.public_key().public_bytes_raw()
        self.ss58_address = ss58_encode(self.public_key, 42)

    def sign(self, data: bytes) -> bytes:
        return self._key.sign(data)


def public_key(address: str) -> bytes:
    raw = bytes(ss58_decode(address))
    if len(raw) != 32 or ss58_encode(raw, 42) != address:
        raise ValueError("expected a canonical Bittensor hotkey")
    return raw


def sign(key: Signer, message: bytes) -> str:
    if key.crypto_type not in (0, 1):
        raise ValueError("round signatures support ed25519 and sr25519")
    return (bytes([key.crypto_type]) + bytes(key.sign(message))).hex()


def verify(address: str, message: bytes, signature: str, scheme=None) -> bool:
    try:
        public_key(address)
        raw = bytes.fromhex(signature)
        return (
            len(raw) == 65
            and raw[0] in (0, 1)
            and (scheme is None or raw[0] == scheme)
            and bool(verify_strict(message, raw[1:], address, raw[0]))
        )
    except (TypeError, ValueError):
        return False


def quorum(
    permits: tuple[str, ...], message: bytes, signatures: Mapping[str, str], scheme=None
) -> bool:
    if not isinstance(signatures, Mapping):
        return False
    valid = sum(
        verify(key, message, signatures[key], scheme) for key in permits if key in signatures
    )
    return 3 * valid > 2 * len(permits)
