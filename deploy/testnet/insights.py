"""Public benchmark evidence. Never export private jobs, raw rankings or worker messages."""

from collections import defaultdict
from datetime import datetime

from alken.chain.evidence import hash32
from alken.rounds import get
from alken.simulator.model import fixed_context, number

from deploy.testnet.trial import campaign, planned_slots
from deploy.testnet.value import money, outcomes

STRATEGIES = ("m2", "m6", "m7", "m8")


def unresolved(workers, sid):
    left, right = (workers[node] for node in ("v1", "v2"))
    a, b = ((w.get("scores") or {}).get(sid) for w in (left, right))
    if hash32(a) and hash32(b) and a != b:
        return {"reason": "disagreement"}
    x, y = (w.get("voids", {}).get(sid) for w in (left, right))
    if (
        not a
        and not b
        and isinstance(x, dict)
        and x == y
        and hash32(x.get("certificate"))
        and x.get("reason") in ("missing-data", "receipt-outage")
    ):
        return {"reason": x["reason"], "certificate": x["certificate"]}
    pending = [w.get("pending", {}).get(sid) for w in (left, right)]
    if pending == ["quorum", "quorum"]:
        return {"reason": "quorum"}
    if "benchmark" in pending:
        return {"reason": "benchmark"}
    return {"reason": "pending"}


def public_orders(registry, first, now):
    from alken_api.selection import CHECK_TTL, POLICY, candidates

    from deploy.testnet.verify_delivery import registry_reader

    orders = {}
    with registry_reader(registry) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        for r in campaign(first):
            if r.commit_at > now:
                continue
            cutoff = int(r.commit_at.timestamp())
            groups = sorted({(market, kind) for _, market, kind in planned_slots(r)})
            for market, kind in groups:
                group = (r.mechanism, market, kind)
                eligible, evidence = candidates(db, group, cutoff, {}, private=False, freeze=True)
                checked = evidence.get("checked_at")
                recent = checked is not None and 0 < cutoff - checked <= CHECK_TTL
                orders[f"{r.id}/{market}/{kind}"] = {
                    "policy": POLICY,
                    "checked": checked if recent else None,
                    "order": [x["hotkey"] for x in eligible] if recent else [],
                    "basis": {
                        x["hotkey"]: {
                            "days": x["metrics"]["valid_days"],
                            "valid": x["metrics"]["valid"],
                            "due": x["metrics"]["due"],
                            "adjusted": x["adjusted_per_mw"],
                            "sumDaily": x["metrics"]["sum_daily_per_mw"],
                            "worst": x["metrics"]["worst_loss_per_mw"],
                        }
                        for x in eligible
                        if recent
                    },
                }
    return orders


@fixed_context
def comparisons(records, participants, registrations, orders):
    from alken_api.selection import CHECK_TTL, POLICY

    roster = {p["node"]: p for p in participants if p["uid"] is not None}
    if not orders or not all(n in roster for n in STRATEGIES):
        return None
    ids = {roster[n]["hotkey"]: roster[n]["uid"] for n in STRATEGIES}
    if not ids.keys() <= registrations.keys():
        return None
    start = max(datetime.fromisoformat(registrations[k]["at"]) for k in ids)
    decisions = {}
    groups = defaultdict(list)
    for row in records:
        s = row.scenario
        if row.commit_time <= start or s["source"] != "synthetic":
            continue
        key = f"{s['round']}/{s['market']}/{s['template']}"
        evidence = orders.get(key)
        if not isinstance(evidence, dict) or evidence.get("policy") != POLICY:
            return None
        deadline = int(get(s["round"]).commit_at.timestamp())
        check = evidence["checked"]
        if check is not None and (
            type(check) not in (int, float) or not 0 < deadline - check <= CHECK_TTL
        ):
            return None
        order = [k for k in evidence["order"] if k in ids] if check else []
        if len(order) != len(set(order)) or row.commit_time.timestamp() != deadline:
            return None
        basis = {}
        for k in order:
            metrics = evidence["basis"][k]
            basis[ids[k]] = {
                **{name: int(metrics[name]) for name in ("days", "valid", "due")},
                **{name: str(number(metrics[name])) for name in ("adjusted", "sumDaily", "worst")},
            }
        selected = next((k for k in order if k in row.profits), None)
        decisions[s["id"]] = {
            "checked": check,
            "deadline": deadline,
            "order": [ids[k] for k in order],
            "selected": ids.get(selected),
            "change": money(row.profits.get(selected, row.baseline) - row.baseline),
            "basis": basis,
        }
        groups[s["currency"]].append((row, selected, order))
    currencies = {}
    forecast = roster["m2"]["hotkey"]
    for currency, group in groups.items():
        rows = [r for r, _, _ in group]

        def compare(choices, rows=rows):
            return outcomes(
                rows, [r.profits.get(k, r.baseline) for r, k in zip(rows, choices, strict=True)]
            )

        currencies[currency] = {
            "cases": len(rows),
            "selected": sum(k is not None for _, k, _ in group),
            "multiple": sum(len(order) > 1 for _, _, order in group),
            "automatic": compare(k for _, k, _ in group),
            "qualifiedForecast": compare(
                forecast if forecast in order else None for _, _, order in group
            ),
            "fixed": {uid: compare([k] * len(rows)) for k, uid in ids.items()},
        }
    return {
        "policy": POLICY,
        "after": start.isoformat(),
        "decisions": decisions,
        "currencies": currencies,
    }


def calculation(ranking, miners):
    result = {}
    for key, uid in miners.items():
        parts = []
        for (market, template), score in sorted(ranking["pairs"][key].items()):
            m = ranking["metrics"][key][market, template]
            parts.append(
                {
                    "market": market,
                    "template": template,
                    "score": float(score),
                    "net": str(m["net"]),
                    "missed": str(m["missed_opportunity"]),
                    "gap": str(m["gap"]),
                }
            )
        result[uid] = {
            "parts": parts,
            "raw": str(ranking["raw"].get(key, 0)),
            "credit": str(ranking["credit"].get(key, 0)),
            "overlap": {
                miners[other]: {"matching": count, "rounds": total}
                for other, (count, total) in ranking["similarity"].get(key, {}).items()
            },
            "shared": sorted(miners[k] for k in ranking["shared"].get(key, ()) if k != key),
        }
    return result
