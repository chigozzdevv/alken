"""Offline finalized-event replay. No RPC, token transfers or network credentials."""

from __future__ import annotations

import hashlib
from dataclasses import asdict
from pathlib import Path

from alken.protocol import bundle_hash

from .evidence import Event, RoundContext, Store, digest, encode, sign_batch, verify_receipt_batches
from .settlement import make_manifest, settlement_key, verified_manifest, vote
from .signing import ReplayKey, public_key


def _fixture_key(role, name):
    seed = hashlib.sha256(encode(["alken/offline-fixture/key", role, name])).digest()
    return ReplayKey(fixture_seed=seed)


def certify_fixture_round(
    scenarios,
    bundles,
    *,
    commit_at,
    checkpoint_at,
    sources,
    directory,
    genesis_hash=None,
    seed_hash=None,
    individual=False,
):
    """Certify one synthetic group with two independent stores and fixed replay keys.

    Each source is an already normalized local fixture. No official market source
    or live permit is asserted. Outputs include certified reveals per validator.
    """
    if not scenarios or not sources:
        raise ValueError("the fixture needs public scenarios and market inputs")
    first = scenarios[0]
    group = (first["round"], first["market"], first["template"])
    if any(
        (s["round"], s["market"], s["template"]) != group or s.get("source") == "private"
        for s in scenarios
    ):
        raise ValueError("fixture must contain a single public settlement group")
    round_id, market, template = group
    commit_at = int(commit_at.timestamp()) if hasattr(commit_at, "timestamp") else int(commit_at)
    checkpoint_at = (
        int(checkpoint_at.timestamp())
        if hasattr(checkpoint_at, "timestamp")
        else int(checkpoint_at)
    )
    if checkpoint_at < commit_at + 1800:
        raise ValueError("settlement precedes the reveal deadline")
    path = Path(directory)
    miners = {name: _fixture_key("miner", name) for name in bundles}
    validators = [_fixture_key("validator", str(i)) for i in range(2)]
    validators.sort(key=lambda k: public_key(k.ss58_address))
    ctx = RoundContext(
        genesis_hash or digest("alken/offline-finality/1"),
        1,
        seed_hash or digest(["alken/offline-seed", round_id]),
        (round_id,),
        commit_at,
        commit_at + 1800,
        tuple(k.ss58_address for k in validators),
        tuple(k.ss58_address for k in miners.values()),
        tempo=10,
        signature_scheme=0,
    )
    dbs = [Store(path / f"validator-{i}.sqlite") for i in range(2)]
    events, reveals = [], []
    for i, (name, schedules) in enumerate(bundles.items()):
        if schedules is None:
            continue
        hotkey = miners[name].ss58_address
        bundle = {"round": round_id, "hotkey": hotkey, "schedules": schedules}
        # Public, deterministic replay salt. The miner CLI uses secrets.token_bytes.
        salt = bytes.fromhex(digest(["alken/offline-salt", name, bundle]))
        events.append(
            Event(
                1,
                i,
                commit_at - 12,
                hotkey,
                "commit",
                {"netuid": 1, "rounds": [round_id], "hashes": [bundle_hash(bundle, salt).hex()]},
            )
        )
        reveals.append({"round": round_id, "hotkey": hotkey, "bundle": bundle, "salt": salt.hex()})
    signatures = {}
    for key, db in zip(validators, dbs, strict=True):
        header, signature = sign_batch(ctx, events, db, reveals, key)
        signatures[key.ss58_address] = signature
    events.append(
        Event(
            2,
            0,
            commit_at + 12,
            validators[0].ss58_address,
            "receipt",
            {"header": header, "signatures": signatures},
        )
    )
    key = settlement_key(ctx, round_id, market, template, checkpoint_at)
    manifests = []
    for db in dbs:
        metadata = {
            label: {
                "series": label,
                "revision": "local-fixture",
                "edition": 0,
                "published_at": checkpoint_at,
                "digest": db.put(rows),
                "complete": True,
                "intervals": len(rows),
            }
            for label, rows in sources.items()
        }
        roles = {s["id"]: {label: label for label in sources} for s in scenarios}
        manifests.append(
            make_manifest(
                ctx,
                events,
                db,
                key,
                roles,
                metadata,
                frozen_scenarios={s["id"]: s for s in scenarios},
                adapter_version="replay/1",
                scoring_version="alken/1",
            )
        )
    if individual:
        from alken.evaluation import prove_scenario

        if len(scenarios) != 1:
            raise ValueError("an individual certificate requires one scenario")
        manifests = [
            prove_scenario(ctx, events, db, manifest, first)
            for db, manifest in zip(dbs, manifests, strict=True)
        ]
        key = manifests[0]["key"]
    events.append(
        Event(
            3,
            0,
            checkpoint_at,
            validators[0].ss58_address,
            "proposal",
            {"key": key, "attempt": 0, "digest": digest(manifests[0])},
        )
    )
    signatures = {
        v.ss58_address: vote(ctx, events, db, key, 3, 0, v, m)
        for v, db, m in zip(validators, dbs, manifests, strict=True)
    }
    events.append(
        Event(
            4,
            0,
            checkpoint_at + 12,
            validators[1].ss58_address,
            "certificate",
            {"key": key, "attempt": 0, "proposal": [3, 0], "signatures": signatures},
        )
    )
    views = []
    for validator, db, manifest in zip(validators, dbs, manifests, strict=True):
        final = verified_manifest(ctx, events, db, key, 3, manifest)
        if final is None:
            raise RuntimeError("offline fixture failed to certify")
        accepted, refs = verify_receipt_batches(ctx, events, db)
        views.append(
            {
                "validator": validator.ss58_address,
                "accepted": accepted,
                "manifest_digest": digest(final),
                "receipt_refs": refs,
            }
        )
    transcript = {
        "kind": "offline-replay",
        "context": asdict(ctx),
        "events": [asdict(e) for e in events],
        "checkpoint_height": 3,
        "manifest": manifests[0],
    }
    Store(path / "transcript.sqlite").put(transcript)
    return {
        "kind": "offline-replay",
        "accepted": views[0]["accepted"],
        "validators": views,
        "miner_keys": {n: k.ss58_address for n, k in miners.items()},
        "manifest": manifests[0],
        "transcript": transcript,
    }
