import unittest
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock

from alken.chain.evidence import Event, RoundContext, Store, digest, encode
from alken.chain.node import remarks
from alken.chain.settlement import certified_digest, settlement_key, vote_payload
from alken.chain.signing import ReplayKey, public_key, sign
from alken.chain.subtensor import (
    MAX_PACKET_BYTES,
    SETTLEMENT_BATCH,
    decode_block,
    remark_call,
    settlement_packets,
)


class SettlementPackets(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.voters = sorted([ReplayKey(), ReplayKey()], key=lambda k: public_key(k.ss58_address))
        rid = "2026-12-20/real-time-2"
        permits = tuple(k.ss58_address for k in self.voters)
        self.ctx = RoundContext("a" * 64, 713, "b" * 64, (rid,), 1, 2, permits, (), 20, 0)
        group = settlement_key(self.ctx, rid, "ieso", "storage", 3)
        self.items = [
            {"key": [*group, f"{rid}/ieso/{i:02}"], "attempt": 0, "digest": digest(i)}
            for i in range(26)
        ]

    def decode(self, kind, data, height=31, *, signer=0, failed=False):
        raw = remark_call(kind, data).params["remark"]
        extrinsic = {
            "address": self.ctx.permits[signer],
            "call": {
                "call_module": "System",
                "call_function": "remark_with_event",
                "call_args": [{"name": "remark", "value": "0x" + raw.hex()}],
            },
        }
        info = SimpleNamespace(
            number=height, timestamp=datetime.fromtimestamp(5, UTC), extrinsics=[extrinsic]
        )
        name = "ExtrinsicFailed" if failed else "ExtrinsicSuccess"
        records = [{"phase": {"ApplyExtrinsic": 0}, "event": {"System": {name: {}}}}]
        return decode_block(info, records, self.ctx)

    def test_order_bounds_and_singleton_compatibility(self):
        self.assertEqual(list(settlement_packets("proposal", [])), [])
        packets = list(settlement_packets("proposal", iter(self.items)))
        self.assertEqual([n for _, n in packets], [12, 12, 2])
        events = [e for data, _ in packets for e in self.decode("proposal", data)]
        self.assertEqual([e.data for e in events], self.items)
        last = list(settlement_packets("proposal", self.items[:13]))[-1]
        self.assertEqual(last, (self.items[12], 1))
        self.assertEqual(self.decode("proposal", last[0])[0].data, self.items[12])
        self.assertEqual(self.decode("proposal", packets[0][0], failed=True), [])

    def test_exact_byte_limit_and_oversize_item(self):
        pair = self.items[:2]
        data = {SETTLEMENT_BATCH: pair}
        remaining = MAX_PACKET_BYTES - len(remark_call("proposal", data).params["remark"])
        pair[0]["key"][-1] += "é" * (remaining // 2) + "a" * (remaining % 2)
        self.assertEqual(list(settlement_packets("proposal", pair)), [(data, 2)])
        self.assertEqual(len(self.decode("proposal", data)), 2)
        pair[0]["key"][-1] += "a"
        self.assertEqual(list(settlement_packets("proposal", pair)), [(item, 1) for item in pair])
        self.assertEqual(self.decode("proposal", data), [])
        pair[0]["key"][-1] += "b" * MAX_PACKET_BYTES
        with self.assertRaises(ValueError):
            next(settlement_packets("proposal", pair))

    def test_malformed_envelopes_cannot_inject_or_duplicate_claims(self):
        first, second = self.items[:2]
        for payload in (
            None,
            {},
            [],
            [first],
            self.items[:13],
            [first, first],
            [first, {"key": second["key"], "attempt": 0, "proposal": [1, 0], "signatures": {}}],
            [first, {SETTLEMENT_BATCH: [second]}],
            [first, dict(second, key=[{}] * 7)],
            [first, dict(second, attempt=True)],
            [first, dict(second, digest="")],
        ):
            with self.subTest(payload=payload):
                self.assertEqual(self.decode("proposal", {SETTLEMENT_BATCH: payload}), [])
        mixed = {SETTLEMENT_BATCH: self.items[:2], "extra": "unexpected"}
        self.assertEqual(self.decode("proposal", mixed), [])
        for kind, items in (
            ("receipt", self.items),
            ("certificate", self.items),
            ("proposal", [*self.items, first]),
            ("proposal", [*self.items, None]),
        ):
            with self.assertRaises(ValueError):
                next(settlement_packets(kind, items))

    def test_shared_reference_still_requires_independent_votes_and_timely_proposer(self):
        packet, _ = next(settlement_packets("proposal", self.items[:2]))
        proposals = self.decode("proposal", packet)
        self.assertEqual([e.ref for e in proposals], [[31, 0], [31, 0]])
        certificates = []
        for event in proposals:
            key = event.data["key"]
            payload = encode(vote_payload(key, 0, event))
            certificates.append(
                {
                    "key": key,
                    "attempt": 0,
                    "proposal": event.ref,
                    "signatures": {v.ss58_address: sign(v, payload) for v in self.voters},
                }
            )

        def check(proposals, height=32):
            data, _ = next(settlement_packets("certificate", certificates))
            events = proposals + self.decode("certificate", data, height)
            return [certified_digest(self.ctx, events, item["key"], 31) for item in self.items[:2]]

        self.assertEqual(check(proposals), [digest(0), digest(1)])
        self.assertEqual(check(self.decode("proposal", packet, signer=1)), [None, None])
        self.assertEqual(check(proposals, 51), [None, None])
        self.assertEqual(check(proposals, 31), [None, None])
        certificates[1]["signatures"] = certificates[0]["signatures"]
        self.assertEqual(check(proposals), [digest(0), None])

    async def test_old_cache_and_fresh_block_expand_exactly_once(self):
        old, _ = next(settlement_packets("proposal", self.items[:2]))
        fresh, _ = next(settlement_packets("proposal", self.items[2:4]))
        cached = Event(31, 0, 5, self.ctx.permits[0], "proposal", old)
        chain = SimpleNamespace(
            events=AsyncMock(side_effect=[[cached], self.decode("proposal", fresh, 32)])
        )
        with TemporaryDirectory() as root:
            store = Store(Path(root) / "state.sqlite")
            await remarks(chain, self.ctx, store, 31, 31)
            for end, count in [(32, 4), (31, 2), (32, 4)]:
                replay = await remarks(chain, self.ctx, store, 31, end)
                self.assertEqual([e.data for e in replay], self.items[:count])
            self.assertEqual(chain.events.await_count, 2)
