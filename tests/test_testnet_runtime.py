import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from alken.chain.evidence import Event, Pending, RoundContext
from alken.chain.signing import ReplayKey
from alken.rounds import on

from deploy.testnet.runtime import NODES, TrialMiner, check_seed, snapshot


class TrialWorkerTests(unittest.IsolatedAsyncioTestCase):
    async def test_copier_uses_only_this_deadlines_forecast_hash(self):
        keys = [ReplayKey().ss58_address for _ in range(3)]
        r = on("2026-12-16")[0]
        ctx = RoundContext(
            "1" * 64,
            713,
            "2" * 64,
            (r.id,),
            r.commit_at.timestamp(),
            r.reveal_at.timestamp(),
            (keys[0],),
            tuple(keys[1:]),
        )
        m = TrialMiner(
            None,
            None,
            713,
            None,
            SimpleNamespace(ss58_address=keys[2]),
            {keys[0]: "http://localhost:8781"},
            None,
            role="copier",
            forecast_hotkey=keys[1],
            trial_start=r.day,
        )
        m.context = AsyncMock(return_value=ctx)

        def entry(sender, seconds):
            return Event(
                1,
                0,
                ctx.commit_at - seconds,
                sender,
                "commit",
                {"netuid": 713, "rounds": [r.id], "hashes": ["c" * 64]},
            )

        chain = SimpleNamespace(
            client=SimpleNamespace(finalized_block=AsyncMock(return_value=100)),
            commitments=AsyncMock(),
            commit=AsyncMock(),
        )
        chain.commitments.return_value = [entry(keys[1], 86401)]
        with self.assertRaises(Pending):
            await m.commit(chain, [r])
        chain.commit.assert_not_awaited()
        chain.commitments.return_value = [entry(keys[1], 86300)]
        await m.commit(chain, [r])
        chain.commit.assert_awaited_once_with(ctx, {r.id: "c" * 64}, None)
        chain.commitments.return_value.append(entry(keys[2], 90))
        self.assertEqual(await m.commit(chain, [r]), "already-finalized")
        self.assertEqual(chain.commit.await_count, 1)
        m.trial_start = on("2026-12-15")[0].day
        with self.assertRaises(Pending):
            await m.commit(chain, [r])
        self.assertEqual(await m.push(chain, [r]), "copied-hash-has-no-valid-reveal")
        m.role = "late"
        self.assertEqual(await m.push(chain, [r]), "withheld-for-deadline-test")

    async def test_trial_requires_both_permits_and_separate_miner_owners(self):
        keys = {k: k for k in NODES}
        g = SimpleNamespace(
            owner_hotkey="v1",
            owner_coldkey="owner",
            validators=[SimpleNamespace(hotkey="v1")],
            by_hotkey=lambda k: SimpleNamespace(coldkey=k),
        )
        sub = SimpleNamespace(
            metagraph=AsyncMock(return_value=g),
            mechanism_count=AsyncMock(return_value=2),
            mechanism_emission_split=AsyncMock(return_value=[]),
        )
        c = SimpleNamespace(
            client=SimpleNamespace(subnets=sub, query=AsyncMock(return_value=1)),
            block_at_or_after=AsyncMock(return_value=21),
        )
        seed = on("2026-12-16")[0].seed_at
        with self.assertRaisesRegex(Pending, "permits"):
            await check_seed(c, seed, keys)
        g.validators.append(SimpleNamespace(hotkey="v2"))
        await check_seed(c, seed, keys)
        g.by_hotkey = lambda k: SimpleNamespace(coldkey="owner")
        with self.assertRaisesRegex(Pending, "separately"):
            await check_seed(c, seed, keys)

    def test_price_snapshot_contains_committed_rows_and_replaces_old_copy(self):
        with tempfile.TemporaryDirectory() as d:
            src, dst = Path(d) / "markets.sqlite", Path(d) / "copy.sqlite"
            with closing(sqlite3.connect(src)) as db:
                db.execute("PRAGMA journal_mode=WAL")
                db.execute("CREATE TABLE prices (value INTEGER)")
                for i in range(2):
                    db.execute("INSERT INTO prices VALUES (?)", (i,))
                    db.commit()
                    snapshot(src, dst)
                    with closing(sqlite3.connect(dst)) as copy:
                        self.assertEqual(
                            copy.execute("SELECT COUNT(*) FROM prices").fetchone()[0], i + 1
                        )
