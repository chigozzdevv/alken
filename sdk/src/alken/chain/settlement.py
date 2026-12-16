"""Settlement inputs, quorum-certified editions and resumable proposal attempts."""

from __future__ import annotations

from .evidence import Pending, digest, encode, hash32, verify_receipt_batches
from .signing import public_key, quorum, sign


def snapshot_header(ctx, source):
    return ["alken/snapshot/1", ctx.genesis, ctx.netuid, ctx.seed, source]


def revision(series, edition, published_at, rows, expected_intervals, *, source_id, complete=True):
    """Fingerprint canonical operator rows in interval order, excluding local fetch times."""
    normalized = []
    for row in rows:
        cleaned = {k: v for k, v in row.items() if k != "fetched_at"}
        normalized.append(cleaned)
    normalized.sort(key=lambda r: (r.get("series", series), r["interval_start"]))
    keys = [r["interval_start"] for r in normalized]
    if len(set(keys)) != len(keys):
        raise ValueError("duplicate market interval in official series")
    expected_intervals = tuple(expected_intervals)
    if len(set(expected_intervals)) != len(expected_intervals):
        raise ValueError("duplicate expected interval")
    return {
        "series": series,
        "revision": source_id,
        "published_at": published_at,
        "edition": edition,
        "digest": digest(normalized),
        "intervals": len(keys),
        "complete": bool(complete and sorted(expected_intervals) == keys),
    }


def select_versioned(editions, cutoff):
    eligible = [s for s in editions if s["published_at"] <= cutoff]
    if not eligible:
        raise Pending("no eligible official revision or evidence of non-publication")
    rank = max((s["published_at"], s["edition"]) for s in eligible)
    newest = {digest(s): s for s in eligible if (s["published_at"], s["edition"]) == rank}
    if len(newest) != 1:
        raise Pending("conflicting official revision")
    return next(iter(newest.values()))


def select_snapshot(ctx, events, series, cutoff):
    """A missing certified snapshot at its finalized cutoff is a shared void."""
    selected = None
    versions = []
    for event in sorted(events, key=lambda e: (e.height, e.index)):
        if event.kind != "snapshot" or event.time > cutoff:
            continue
        for item in event.data.get("snapshots") or []:
            if not isinstance(item, dict):
                continue
            source = item.get("source")
            if not isinstance(source, dict) or source.get("series") != series:
                continue
            if (
                not hash32(source.get("digest"))
                or type(source.get("complete")) is not bool
                or type(source.get("intervals")) is not int
            ):
                continue
            if quorum(
                ctx.permits,
                encode(snapshot_header(ctx, source)),
                item.get("signatures"),
                ctx.signature_scheme,
            ):
                if "published_at" in source:
                    if (
                        type(source["published_at"]) in (int, float)
                        and source["published_at"] <= event.time
                        and type(source.get("edition")) is int
                    ):
                        versions.append(source)
                else:
                    selected = source
    if versions:
        if selected is not None:
            raise Pending("conflicting snapshot and publication policies")
        return select_versioned(versions, cutoff)
    return selected


def settlement_key(ctx, round_id, market, template, checkpoint):
    if round_id not in ctx.rounds:
        raise ValueError("round outside seed context")
    return [ctx.genesis, ctx.netuid, round_id, market, template, checkpoint]


def make_manifest(
    ctx,
    events,
    store,
    key,
    scenarios,
    sources,
    *,
    frozen_scenarios,
    adapter_version,
    scoring_version,
):
    """Sources must already be independently selected at each input's own cutoff.

    Each scenario maps settlement/baseline roles to a source series name.
    An explicit None source denotes verified absence, not a local download error.
    """
    _, _, round_id, market, template, _ = key
    if set(scenarios) != set(frozen_scenarios) or any(
        s.get("id") != sid for sid, s in frozen_scenarios.items()
    ):
        raise ValueError("expected the frozen inputs for every settlement scenario")
    accepted, receipts = verify_receipt_batches(ctx, events, store, round_id)
    outcomes = {}
    for sid, roles in scenarios.items():
        missing = [s for s in roles.values() if s not in sources]
        if missing:
            raise Pending("unverified settlement input: " + ", ".join(sorted(set(missing))))
        if not roles:
            raise ValueError("scenario requires named settlement inputs")
        unavailable = [
            role
            for role, name in roles.items()
            if sources[name] is None or not sources[name]["complete"]
        ]
        outcomes[sid] = {
            "status": "void" if not receipts or unavailable else "scored",
            "reason": "receipt-outage"
            if not receipts
            else ("missing-data" if unavailable else None),
            "inputs": roles,
            "scenario_digest": digest(frozen_scenarios[sid]),
        }
    if not outcomes:
        raise ValueError("no expected public scenarios for settlement")
    from alken.scoring import BENCHMARK_VERSION
    from alken.simulator import MODEL_VERSION

    return {
        "benchmark_version": BENCHMARK_VERSION,
        "model_version": MODEL_VERSION,
        "key": key,
        "seed": ctx.seed,
        "round": round_id,
        "market": market,
        "template": template,
        "operating_day": round_id.split("/")[0],
        "mechanism": "day-ahead" if "/day-ahead-" in round_id else "real-time",
        "accepted": {miner: digest(r) for miner, r in accepted.items()},
        "batches": receipts,
        "scenarios": outcomes,
        "sources": sources,
        "adapter_version": adapter_version,
        "scoring_version": scoring_version,
    }


def proposal_in_attempt(ctx, events, key, checkpoint_height, attempt):
    if type(attempt) is not int or attempt < 0:
        raise ValueError("invalid attempt")
    start = checkpoint_height + ctx.tempo * attempt
    stop = start + (ctx.tempo + 1) // 2
    proposer = sorted(ctx.permits, key=public_key)[attempt % len(ctx.permits)]
    for e in sorted(events, key=lambda e: (e.height, e.index)):
        if (
            e.kind == "proposal"
            and start <= e.height < stop
            and e.signer == proposer
            and e.data.get("key") == key
            and e.data.get("attempt") == attempt
            and hash32(e.data.get("digest"))
        ):
            return e
    return None


def vote_payload(key, attempt, proposal):
    return ["alken/settlement/1", key, attempt, proposal.ref, proposal.data["digest"]]


def vote(ctx, events, store, key, checkpoint_height, attempt, signer, expected):
    if (
        signer.ss58_address not in ctx.permits
        or ctx.signature_scheme not in (None, signer.crypto_type)
        or expected.get("key") != key
    ):
        raise ValueError("wrong settlement scope or unauthorized validator")
    proposal = proposal_in_attempt(ctx, events, key, checkpoint_height, attempt)
    if proposal is None or digest(expected) != proposal.data["digest"]:
        raise Pending("no eligible proposal matching independently verified inputs")
    store.put(expected)
    payload = vote_payload(key, attempt, proposal)
    store.bind(["settlement-vote", signer.ss58_address, key, attempt], payload)
    return sign(signer, encode(payload))


def certified_digest(ctx, events, key, checkpoint_height):
    """Return the digest fixed by the first timely quorum certificate."""
    for e in sorted(events, key=lambda e: (e.height, e.index)):
        if e.kind != "certificate" or e.height < checkpoint_height or e.data.get("key") != key:
            continue
        attempt = (e.height - checkpoint_height) // ctx.tempo
        if e.data.get("attempt") != attempt:
            continue
        proposal = proposal_in_attempt(ctx, events, key, checkpoint_height, attempt)
        if proposal is None or proposal.ref >= e.ref or e.data.get("proposal") != proposal.ref:
            continue
        payload = vote_payload(key, attempt, proposal)
        if not quorum(ctx.permits, encode(payload), e.data.get("signatures"), ctx.signature_scheme):
            continue
        return proposal.data["digest"]
    return None


def verified_manifest(ctx, events, store, key, checkpoint_height, expected):
    if expected.get("key") != key:
        raise ValueError("expected manifest key differs")
    ref = certified_digest(ctx, events, key, checkpoint_height)
    if ref is None:
        return None
    manifest = store.get(ref)
    if manifest != expected:
        raise Pending("certified manifest differs from locally verified inputs")
    return manifest
