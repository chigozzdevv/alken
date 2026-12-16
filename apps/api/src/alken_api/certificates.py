"""Consume the finalized certificate and its content-addressed evidence for an opted-in job."""

from alken.chain.evidence import Pending, digest, hash32
from alken.chain.settlement import settlement_key, verified_manifest
from alken.evaluation import market_inputs


def settlement_inputs(
    ctx, events, store, expected, checkpoint_height, scenario, checkpoint, observer_at
):
    key = settlement_key(
        ctx, scenario["round"], scenario["market"], scenario["template"], int(checkpoint)
    )
    sid = scenario["id"]
    if expected.get("scoring_version") == "alken/2":
        if set(expected["scenarios"]) != {sid} or not hash32(expected.get("result_digest")):
            raise ValueError("invalid single-scenario proof")
        key.append(sid)
    elif expected.get("scoring_version") != "alken/1" or "result_digest" in expected:
        raise ValueError("unsupported settlement format")
    if expected.get("key") != key:
        raise ValueError("certificate scope differs from customer job")
    final = verified_manifest(
        ctx, [e for e in events if e.time <= observer_at], store, key, checkpoint_height, expected
    )
    if final is None:
        raise Pending("settlement has no verified quorum certificate")
    outcome = final["scenarios"].get(sid)
    if not outcome:
        raise ValueError("customer scenario absent from certified manifest")
    if outcome.get("scenario_digest") != digest(scenario):
        raise ValueError("certified frozen asset inputs differ from the customer job")
    if outcome["status"] == "void":
        return {"void": True, "reason": outcome["reason"], "reference": digest(final)}
    if outcome["status"] != "scored":
        raise ValueError("unknown scenario outcome")

    prices, generation, history = market_inputs(scenario, outcome, final["sources"], store)
    return {
        "void": False,
        "prices": prices,
        "generation": generation,
        "history": history,
        "reference": digest(final),
    }
