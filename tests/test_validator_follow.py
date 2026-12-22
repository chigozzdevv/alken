import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from alken.chain.evidence import Event, RoundContext, Store
from alken.chain.signing import ReplayKey, public_key
from validator.follow import advance


class FollowerTests(unittest.IsolatedAsyncioTestCase):
    async def test_two_nodes_anchor_once_and_resume(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            keys = sorted([ReplayKey(), ReplayKey()], key=lambda k: public_key(k.ss58_address))
            states = [Store(root / f"node-{i}.sqlite") for i in range(2)]
            ctx = RoundContext(
                "00" * 32,
                1,
                "22" * 32,
                ("2026-05-12/day-ahead-1",),
                10,
                20,
                tuple(k.ss58_address for k in keys),
                (),
                20,
            )
            scope = [ctx.genesis, 1, ctx.rounds[0], "ieso", "storage", 30]
            expected = {"key": scope, "fixture": "certification logic"}
            events = []

            async def anchor(kind, data, signer):
                events.append(Event(31 + len(events), 0, 60, signer.ss58_address, kind, data))

            async def finalized():
                return head

            head = 39
            chain = SimpleNamespace(
                anchor=anchor, client=SimpleNamespace(finalized_block=finalized)
            )

            async def cycle(i, height):
                return await advance(
                    chain,
                    ctx,
                    events,
                    states[i],
                    keys[i],
                    keys[i],
                    expected,
                    30,
                    height,
                    root / "votes",
                )

            self.assertEqual(await cycle(1, 30), "waiting for proposer")
            self.assertEqual(await cycle(0, 30), "proposal window closed")
            self.assertEqual(events, [])
            head = 30
            self.assertEqual(await cycle(0, 30), "proposed")
            self.assertEqual(await cycle(0, 31), "waiting for quorum")
            self.assertEqual(await cycle(1, 31), "waiting for proposer to anchor quorum")
            head = 49
            self.assertEqual(await cycle(0, 31), "certificate window closed")
            self.assertEqual(len(events), 1)
            head = 31
            self.assertEqual(await cycle(0, 31), "anchored quorum")
            self.assertEqual(await cycle(1, 32), "certified")
            states[0] = Store(root / "node-0.sqlite")
            self.assertEqual(await cycle(0, 32), "certified")
            self.assertEqual([e.kind for e in events], ["proposal", "certificate"])
