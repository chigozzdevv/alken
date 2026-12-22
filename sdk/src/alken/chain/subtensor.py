"""Adapter for bittensor 11.3.8. The caller supplies its connection and signer."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace

from bittensor import calls, storage
from bittensor.intents.weights import SetWeights

from .committee import participants
from .evidence import Event, Pending, RoundContext, encode, hash32

PREFIX = b"alken/evidence/1\x00"
KINDS = {"receipt", "snapshot", "proposal", "certificate"}
SETTLEMENT_BATCH = "settlement_batch_v1"
MAX_PACKET_ITEMS = 12
MAX_PACKET_BYTES = 8192


def commitment_call(netuid, hashes):
    if not hashes or any(not hash32(h) for h in hashes):
        raise ValueError("commitments require 32-byte digests")
    return calls.Commitments.set_commitment(
        netuid, {"fields": [{"Raw32": bytes.fromhex(h)} for h in hashes]}
    )


def _remark_bytes(kind, data):
    return PREFIX + encode({"kind": kind, "data": data})


def remark_call(kind, data):
    if kind not in KINDS:
        raise ValueError("unsupported evidence type")
    return calls.System.remark_with_event(_remark_bytes(kind, data))


def _natural(value):
    return type(value) is int and value >= 0


def _check_items(kind, items):
    if kind not in ("proposal", "certificate"):
        raise ValueError("only settlement proposals or certificates can be packed")
    fields = (
        {"key", "attempt", "digest"}
        if kind == "proposal"
        else {"key", "attempt", "proposal", "signatures"}
    )
    seen = set()
    for item in items:
        if not isinstance(item, dict) or item.keys() != fields or not _natural(item["attempt"]):
            raise ValueError(f"invalid settlement {kind}")
        key = item["key"]
        if (
            not isinstance(key, list)
            or len(key) not in (6, 7)
            or not hash32(key[0])
            or not _natural(key[1])
            or not _natural(key[5])
            or not all(isinstance(s, str) and s for s in key[2:5] + key[6:])
            or tuple(key) in seen
        ):
            raise ValueError("invalid or duplicate settlement key")
        seen.add(tuple(key))
        if kind == "proposal":
            if not hash32(item["digest"]):
                raise ValueError("invalid proposal digest")
        else:
            ref, signatures = item["proposal"], item["signatures"]
            if not isinstance(ref, list) or len(ref) != 2 or not all(map(_natural, ref)):
                raise ValueError("invalid proposal reference")
            if (
                not isinstance(signatures, dict)
                or not signatures
                or not all(
                    isinstance(k, str) and k and isinstance(v, str) and v
                    for k, v in signatures.items()
                )
            ):
                raise ValueError("invalid certificate signatures")


def settlement_packets(kind, items):
    """Yield (remark data, item count) in input order, retaining legacy singletons."""
    items = list(items)
    _check_items(kind, items)
    if any(len(_remark_bytes(kind, item)) > MAX_PACKET_BYTES for item in items):
        raise ValueError("settlement item exceeds the packet byte limit")
    start = 0
    while start < len(items):
        count = min(MAX_PACKET_ITEMS, len(items) - start)
        while count > 1:
            packet = {SETTLEMENT_BATCH: items[start : start + count]}
            if len(_remark_bytes(kind, packet)) <= MAX_PACKET_BYTES:
                break
            count -= 1
        yield (packet if count > 1 else items[start]), count
        start += count


def expand_settlement(event):
    """The key and digest bind each vote independently to the shared extrinsic reference."""
    data = event.data
    if not isinstance(data, dict):
        return []
    if (
        event.kind not in ("proposal", "certificate")
        or "key" in data
        or SETTLEMENT_BATCH not in data
    ):
        return [event]
    items = data[SETTLEMENT_BATCH]
    if len(data) != 1 or not isinstance(items, list) or not 2 <= len(items) <= MAX_PACKET_ITEMS:
        return []
    try:
        _check_items(event.kind, items)
        if len(_remark_bytes(event.kind, data)) > MAX_PACKET_BYTES:
            return []
    except (TypeError, ValueError, RecursionError):
        return []
    return [replace(event, data=item) for item in items]


def _blob(value):
    if isinstance(value, str):
        if value.startswith("0x"):
            return bytes.fromhex(value[2:])
        return value.encode()
    if isinstance(value, int):
        raise TypeError("expected bytes")
    return bytes(value)


def _records(records):
    """Decode System.Events from the normalized SDK representation or SCALE variants."""
    success, failed = set(), set()
    for rec in records:
        idx = rec.get("extrinsic_idx")
        if idx is None and isinstance(rec.get("phase"), dict):
            idx = rec["phase"].get("ApplyExtrinsic")
        if idx is None:
            continue
        ev = rec.get("event", rec)
        if ev.get("module_id") == "System":
            name = ev.get("event_id")
        elif isinstance(ev.get("System"), dict):
            name = next(iter(ev["System"]), None)
        else:
            continue
        if name == "ExtrinsicSuccess":
            success.add(int(idx))
        if name == "ExtrinsicFailed":
            failed.add(int(idx))
    return success, failed


def decode_block(info, records, ctx):
    success, failed = _records(records)
    out = []
    for i, ex in enumerate(info.extrinsics):
        if not isinstance(ex, dict):
            if ex is None:
                raise Pending(f"undecodable extrinsic at {info.number}:{i}")
            continue
        call = ex.get("call") or {}
        module, fn = call.get("call_module"), call.get("call_function")
        if (module, fn) not in (("System", "remark_with_event"), ("Commitments", "set_commitment")):
            continue
        if i not in success:
            if i not in failed:
                raise Pending(f"extrinsic outcome unavailable at {info.number}:{i}")
            continue
        args = {
            arg["name"]: arg["value"] for arg in call.get("call_args", []) if isinstance(arg, dict)
        }
        signer = ex.get("address")
        if isinstance(signer, dict):
            signer = signer.get("Id")
        if not isinstance(signer, str):
            continue
        if module == "System":
            try:
                raw = _blob(args["remark"])
                if not raw.startswith(PREFIX):
                    continue
                notice = json.loads(raw[len(PREFIX) :])
                kind, data = notice["kind"], notice["data"]
                if kind not in KINDS or not isinstance(data, dict):
                    continue
                if kind == "snapshot" and not isinstance(data.get("snapshots"), list):
                    continue
                # Remarks are arbitrary bytes. A non-canonical JSON number is
                # outside the format even if the standard decoder accepted it.
                encode(data)
            except (TypeError, ValueError, KeyError, RecursionError):
                continue
        else:
            if args.get("netuid") != ctx.netuid or info.timestamp.timestamp() >= ctx.commit_at:
                continue
            fields = args.get("info", {}).get("fields", [])
            hashes = []
            for field in fields:
                try:
                    value = _blob(field["Raw32"])
                    hashes.append(value.hex() if len(value) == 32 else None)
                except (KeyError, ValueError, TypeError):
                    hashes.append(None)
            kind = "commit"
            data = {"netuid": ctx.netuid, "rounds": list(ctx.rounds), "hashes": hashes}
        event = Event(info.number, i, info.timestamp.timestamp(), signer, kind, data)
        out.extend(expand_settlement(event))
    return out


class Subtensor:
    def __init__(self, client):
        self.client = client
        self._cutoffs = {}

    async def block_at_or_after(self, moment):
        if moment in self._cutoffs:
            return self._cutoffs[moment]
        end = await self.client.finalized_block()
        if (await self.client.timestamp(block=end)).timestamp() < moment:
            raise Pending("the requested cutoff has not reached finality")
        # Bracket backwards from finality. Recent rounds on pruned nodes must
        # not touch old state just because it falls midway through chain history.
        hi = end
        step = 1
        while hi > 1:
            lower = max(1, end - step)
            if (await self.client.timestamp(block=lower)).timestamp() < moment:
                break
            hi = lower
            step *= 2
        lo = lower + 1 if hi > 1 else 1
        while lo < hi:
            mid = (lo + hi) // 2
            if (await self.client.timestamp(block=mid)).timestamp() < moment:
                lo = mid + 1
            else:
                hi = mid
        self._cutoffs[moment] = lo
        return lo

    async def context(self, netuid, round_ids, commit_at, reveal_at, seed_at):
        h = await self.block_at_or_after(seed_at)
        # Read permits at the seed, membership at the last precommit block
        # when available. Pre-deadline workers refresh this view at close.
        graph = await self.client.subnets.metagraph(netuid, block=h, commitments=False)
        if graph is None:
            raise ValueError("subnet did not exist at seed")
        last = await self.client.finalized_block()
        if (await self.client.timestamp(block=last)).timestamp() >= commit_at:
            last = (await self.block_at_or_after(commit_at)) - 1
        members = await self.client.subnets.metagraph(netuid, block=last, commitments=False)
        if members is None:
            raise ValueError("subnet unavailable at commit")
        raw = self.client._substrate  # Narrow access to the pinned SDK's block_hash API.
        genesis = (await raw.block_hash(0)).removeprefix("0x")
        seed = (await raw.block_hash(h)).removeprefix("0x")
        voters, miners = participants(
            (genesis, netuid, getattr(graph, "network_registered_at", None)),
            seed_at,
            tuple(v.hotkey for v in graph.validators),
            tuple(members.hotkeys),
        )
        return RoundContext(
            genesis,
            netuid,
            seed,
            tuple(sorted(round_ids)),
            commit_at,
            reveal_at,
            voters,
            miners,
            graph.tempo,
            signature_scheme=1,
        )

    async def events(self, ctx, start_height, end_height):
        last = await self.client.finalized_block()
        if end_height > last:
            raise Pending("scan must end on a finalized block")

        async def decode(h):
            info, records = await asyncio.gather(
                self.client.block_info(h), self.client.query(storage.System.Events, block=h)
            )
            if info is None:
                raise Pending(f"block {h} unavailable")
            return decode_block(info, records, ctx)

        result = []
        for lo in range(start_height, end_height + 1, 16):
            groups = await asyncio.gather(
                *(decode(h) for h in range(lo, min(lo + 16, end_height + 1)))
            )
            for items in groups:
                result.extend(items)
        return result

    async def commitments(self, ctx, at):
        rows = await self.client.query_map(storage.Commitments.CommitmentOf, [ctx.netuid], block=at)
        result = []
        times = {}
        for address, record in rows:
            if address not in ctx.miners:
                continue
            h = record["block"]
            if h not in times:
                times[h] = (await self.client.timestamp(block=h)).timestamp()
            hashes = []
            for field in record["info"]["fields"]:
                try:
                    raw = _blob(field["Raw32"])
                    hashes.append(raw.hex() if len(raw) == 32 else None)
                except (KeyError, TypeError, ValueError):
                    hashes.append(None)
            # Pinned storage is the last successful value, even if set inside a batch.
            result.append(
                Event(
                    h,
                    -1,
                    times[h],
                    address,
                    "commit",
                    {"netuid": ctx.netuid, "rounds": list(ctx.rounds), "hashes": hashes},
                )
            )
        return result

    async def registrations(self, netuid):
        now = await self.client.finalized_block()
        graph = await self.client.subnets.metagraph(netuid, block=now, commitments=False)
        if graph is None:
            raise ValueError("unknown subnet")
        heights = sorted({n.block_at_registration for n in graph.neurons})
        times = {}
        for height in heights:
            times[height] = await self.client.timestamp(block=height)
        return graph, {n.hotkey: times[n.block_at_registration] for n in graph.neurons}

    async def commit(self, ctx, hashes_by_round, wallet):
        if set(hashes_by_round) != set(ctx.rounds):
            raise ValueError("provide a hash for every round sharing this deadline")
        if (await self.client.timestamp()).timestamp() >= ctx.commit_at:
            raise ValueError("commit deadline has passed")
        tx = commitment_call(ctx.netuid, [hashes_by_round[r] for r in ctx.rounds])
        result = await self.client.submit_call(
            tx, wallet, signer="hotkey", wait_for_finalization=True
        )
        result.raise_for_failure()
        if not result.extrinsic_id:
            raise Pending("finalized inclusion reference unavailable")
        included = int(result.extrinsic_id.split("-")[0])
        if (await self.client.timestamp(block=included)).timestamp() >= ctx.commit_at:
            raise ValueError("commitment finalized in a block after the cutoff")
        return result

    async def anchor(self, kind, data, wallet):
        result = await self.client.submit_call(
            remark_call(kind, data), wallet, signer="hotkey", wait_for_finalization=True
        )
        return result.raise_for_failure()

    async def weights(self, netuid, mechanism, weights, wallet):
        if not await self.client.subnets.commit_reveal_enabled(netuid):
            raise ValueError("Alken requires weight commit-reveal enabled on the subnet")
        if mechanism not in (0, 1) or not weights:
            raise ValueError("invalid mechanism or empty weight vector")
        uids = sorted(weights)
        result = await self.client.execute(
            SetWeights(
                netuid=netuid, mechid=mechanism, uids=uids, weights=[weights[uid] for uid in uids]
            ),
            wallet,
            wait_for_finalization=True,
        )
        return result.raise_for_failure()
