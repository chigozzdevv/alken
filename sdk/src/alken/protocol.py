"""Canonical bytes shared by planners, the customer service and validators."""

import hashlib
import json


def canonical(value: object) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def bundle_hash(bundle: dict, salt: bytes) -> bytes:
    if not isinstance(salt, bytes) or len(salt) != 32:
        raise ValueError("commitment salt must be 32 bytes")
    if set(bundle) != {"round", "hotkey", "schedules"} or not isinstance(bundle["schedules"], list):
        raise ValueError("invalid bundle envelope")
    for field in ("round", "hotkey"):
        if not isinstance(bundle[field], str) or not bundle[field]:
            raise ValueError(f"invalid bundle {field}")
    return hashlib.sha256(
        b"alken/round/v1"
        + bundle["round"].encode()
        + bundle["hotkey"].encode()
        + canonical(bundle)
        + salt
    ).digest()


def opt_in_message(round_id: str, scenarios: list[dict]) -> bytes:
    return canonical(["alken/public-assets/1", round_id, scenarios])
