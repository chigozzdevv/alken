"""Reconstruct one settlement manifest from finalized snapshots and the local operator archive."""

import json
from datetime import date
from math import inf, nextafter

from alken.chain.evidence import Pending
from alken.chain.settlement import make_manifest, select_snapshot, settlement_key
from alken.evaluation import read_series
from alken.rounds import get


class MissingRevision(Pending):
    def __init__(self, name, reference):
        super().__init__(f"recover the certified revision for {name}")
        self.reference = reference


def from_snapshots(ctx, events, store, archive, round_id, market, template, scenarios):
    """Call after scanning finalized blocks through the checkpoint, including quiet blocks.

    Each source is an overwritten operator view. An absent quorum snapshot at the cutoff
    is a shared void. A node missing bytes for an existing snapshot must recover them.
    """
    r = get(round_id)
    checkpoint = int(r.checkpoint(template).timestamp())
    prices_cutoff = int(r.checkpoint("storage").timestamp())
    before_commit = nextafter(ctx.commit_at, -inf)
    registry = [
        s
        for s in scenarios
        if s["round"] == r.id
        and s["market"] == market
        and s["template"] == template
        and s["source"] in {"customer", "synthetic"}
    ]
    sources, roles = {}, {}
    candidates = set()
    for event in events:
        if event.kind != "snapshot" or event.time > before_commit:
            continue
        for item in event.data.get("snapshots", []):
            source = item.get("source") if isinstance(item, dict) else None
            if not isinstance(source, dict) or not isinstance(source.get("series"), str):
                continue
            parts = source["series"].split("/")
            if len(parts) == 5 and parts[:2] == [market, r.mechanism]:
                try:
                    d = date.fromisoformat(parts[-1])
                except ValueError:
                    continue
                if d < r.day:
                    candidates.add(d)
    prior = sorted(candidates, reverse=True)
    selected = {}

    def load(s, role, day, cutoff):
        gen = role == "generation"
        loc = s["asset"]["generation_region"] if gen else s["location"]
        kind = s["asset"]["plant"] if gen else "price"
        name = f"{market}/{r.mechanism}/{loc}/{kind}/{day}"
        if (name, cutoff) not in selected:
            selected[name, cutoff] = select_snapshot(ctx, events, name, cutoff)
        meta = selected[name, cutoff]
        # Distinguish the same series selected at different cutoffs.
        ref = f"{name}@{meta['digest']}" if meta else f"{name}@absent"
        if ref not in sources:
            sources[ref] = meta
            if meta and meta["complete"]:
                try:
                    rows = json.loads(archive.read(meta["digest"]))
                except KeyError as exc:
                    raise MissingRevision(name, meta["digest"]) from exc
                read_series(s, rows, day, generation=gen)
                if len(rows) != meta["intervals"] or store.put(rows) != meta["digest"]:
                    raise ValueError(f"rows differ from the signed snapshot for {name}")
        return ref, bool(meta and meta["complete"])

    for s in registry:
        inputs = {}
        roles[s["id"]] = inputs
        inputs["prices"], _ = load(s, "prices", r.day, prices_cutoff)
        producer = template == "producer"
        if producer:
            inputs["generation"], _ = load(s, "generation", r.day, checkpoint)
        history = []
        for day in prior:
            gen_ref = None
            if producer:
                gen_ref, found = load(s, "generation", day, before_commit)
                if not found:
                    continue
                if len(history) < 30:
                    history.append(gen_ref)
            if "baseline_prices" not in inputs:
                p_ref, found = load(s, "prices", day, before_commit)
                if found:
                    inputs["baseline_prices"] = p_ref
                    if producer:
                        inputs["baseline_generation"] = gen_ref
            if "baseline_prices" in inputs and (not producer or len(history) == 30):
                break
        if "baseline_prices" not in inputs:
            name = f"{s['id']}/no-eligible-baseline"
            inputs["baseline_prices"] = name
            sources[name] = None
        if producer:
            name = f"{market}/{r.mechanism}/{s['asset']['plant']}/scaling-history/{r.day}"
            inputs["generation_history"] = name
            if len(history) != 30:
                sources[name] = None
            else:
                from decimal import Decimal

                combined = [
                    row for part in reversed(history) for row in store.get(sources[part]["digest"])
                ]
                sources[name] = {
                    "series": name,
                    "parts": list(reversed(history)),
                    "digest": store.put(combined),
                    "complete": any(Decimal(row["generation_mw"]) > 0 for row in combined),
                    "intervals": len(combined),
                }
    key = settlement_key(ctx, round_id, market, template, checkpoint)
    return make_manifest(
        ctx,
        events,
        store,
        key,
        roles,
        sources,
        frozen_scenarios={s["id"]: s for s in registry},
        adapter_version="alken-markets/1",
        scoring_version="alken/1",
    )
