import unittest
from dataclasses import replace
from decimal import Decimal as D
from pathlib import Path
from tempfile import TemporaryDirectory

from alken.chain.evidence import (
    Event,
    Pending,
    RoundContext,
    Store,
    sign_batch,
    verify_receipt_batches,
)
from alken.chain.node import prepare as commit
from alken.chain.signing import ReplayKey
from alken.rounds import get
from alken.scoring.incentives import evaluate, prepare
from alken.scoring.recovery import GRACE, ReceiptHistory, verify_recovery
from alken.scoring.window import ScenarioResult

from deploy.testnet.incentive_audit import _recoveries
from deploy.testnet.status import TESTNET_GENESIS
from tests.test_incentives import OPTIONS, START, scenario


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(Path(temp.name) / "receipts.sqlite")
        self.miner = ReplayKey().ss58_address
        self.validators = [ReplayKey(), ReplayKey()]
        self.r = get("2026-12-14/day-ahead-1")
        self.ctx = RoundContext(
            TESTNET_GENESIS.removeprefix("0x"),
            1,
            "02" * 32,
            (self.r.id,),
            self.r.commit_at.timestamp(),
            self.r.reveal_at.timestamp(),
            tuple(k.ss58_address for k in self.validators),
            (self.miner,),
            6,
            0,
        )
        self.end = (self.r.reveal_at + GRACE).timestamp()
        s = dict(scenario(), id=self.r.id + "/ieso/00", round=self.r.id, market="ieso")
        self.row = ScenarioResult(s, self.r.commit_at, D(50), D(100), {}, {})

    def history(self, load=("10.000", "0.000"), duplicate=False):
        plan = {"scenario": self.row.scenario["id"], "load_mw": list(load)}
        plans = [plan, plan] if duplicate else [plan]
        h = commit(self.store, self.r.id, self.miner, plans)
        reveal = self.store.choice(["miner", self.miner, self.r.id])
        event = Event(
            1,
            0,
            self.ctx.commit_at - 1,
            self.miner,
            "commit",
            {"netuid": 1, "rounds": [self.r.id], "hashes": [h]},
        )
        signatures = {}
        for key in self.validators:
            header, signatures[key.ss58_address] = sign_batch(
                self.ctx, [event], self.store, [reveal], key
            )
        receipt = Event(
            2,
            0,
            self.ctx.reveal_at,
            self.miner,
            "receipt",
            {"header": header, "signatures": signatures},
        )
        return event, receipt

    def recover(self, *events):
        proof = verify_recovery(self.ctx, events, self.store, self.r.id, finalized_through=self.end)
        return prepare(self.row, [10, 30], recovery=proof)

    def test_late_commitment_opening_counts_no_upside_or_attendance(self):
        events = self.history()
        self.assertEqual(verify_receipt_batches(self.ctx, events, self.store), ({}, []))
        case = self.recover(*events)
        self.assertEqual(case.late_losses, {self.miner: 0})
        with self.assertRaisesRegex(ValueError, "per-market"):
            evaluate([case], {self.miner: START}, **OPTIONS)
        board = evaluate([case], {self.miner: START}, **OPTIONS, per_market=True)
        stats = board["stats"][self.miner]
        self.assertEqual((stats["due"], stats["valid"], stats["recovered"]), (1, 0, 1))
        self.assertEqual(stats["accounted_change"], {"CAD": 0})
        self.assertEqual(stats["raw"], 0)
        self.assertEqual(verify_receipt_batches(self.ctx, events, self.store), ({}, []))

    def test_real_loss_stays_in_currency_balance(self):
        event, receipt = self.history(("1.000", "8.000"))
        case = self.recover(event, replace(receipt, time=self.end - 1))
        self.assertEqual(case.late_losses, {self.miner: D(-120)})
        board = evaluate([case], {self.miner: START}, **OPTIONS, per_market=True)
        self.assertEqual(board["stats"][self.miner]["accounted_change"], {"CAD": D(-120)})

    def test_report_binds_recovery_to_the_registered_round_and_network(self):
        history = ReceiptHistory(self.ctx, self.history(), self.store, self.end)
        status = {"netuid": 1, "roundSeeds": {self.r.seed_at.isoformat(): {"hash": self.ctx.seed}}}
        proofs = _recoveries(status, [self.row], {self.r.id: history})
        case = prepare(self.row, [10, 30], recovery=proofs[self.r.id])
        self.assertEqual(case.late_losses, {self.miner: 0})
        with self.assertRaisesRegex(ValueError, "Unexpected round"):
            _recoveries(status, [], {self.r.id: history})
        for change in (dict(seed="cc" * 32), dict(netuid=2), dict(genesis="ff" * 32)):
            foreign = replace(history, context=replace(self.ctx, **change))
            with self.assertRaisesRegex(ValueError, "network"):
                _recoveries(status, [self.row], {self.r.id: foreign})

    def test_signed_material_cannot_recover_a_different_schedule(self):
        events = self.history()
        altered = replace(self.row, scenario=dict(self.row.scenario, id=self.r.id + "/ieso/01"))
        proof = verify_recovery(self.ctx, events, self.store, self.r.id, finalized_through=self.end)
        self.assertEqual(prepare(altered, [10, 30], recovery=proof).late_losses, {})

    def test_quorum_cutoff_and_repeated_receipt(self):
        event, receipt = self.history()
        signatures = dict(receipt.data["signatures"])
        signatures.popitem()
        partial = replace(receipt, data=dict(receipt.data, signatures=signatures))
        timely = replace(receipt, time=self.ctx.reveal_at - 1)
        for events in (
            (event,),
            (event, partial),
            (event, replace(receipt, time=self.end)),
            (event, timely, replace(receipt, height=3)),
        ):
            self.assertEqual(self.recover(*events).late_losses, {})
        with self.assertRaises(Pending):
            verify_recovery(
                self.ctx, [event, receipt], self.store, self.r.id, finalized_through=self.end - 1
            )

    def test_replaced_or_late_commitment_is_rejected(self):
        event, receipt = self.history()
        changed = replace(event, index=1, data=dict(event.data, hashes=["ab" * 32]))
        for events in (
            (replace(event, time=self.ctx.commit_at), receipt),
            (event, changed, receipt),
        ):
            with self.assertRaisesRegex(ValueError, "timely commitment"):
                self.recover(*events)

    def test_missing_signed_material_is_pending(self):
        events = self.history()
        missing = Store(self.store.path.with_name("empty.sqlite"))
        with self.assertRaises(Pending):
            verify_recovery(self.ctx, events, missing, self.r.id, finalized_through=self.end)

    def test_invalid_plan_still_misses(self):
        case = self.recover(*self.history(("9.000",)))
        self.assertEqual(case.late_losses, {})

    def test_ambiguous_plan_still_misses(self):
        case = self.recover(*self.history(duplicate=True))
        self.assertEqual(case.late_losses, {})

    def test_wrong_round_cannot_grant_relief(self):
        events = self.history()
        proof = verify_recovery(self.ctx, events, self.store, self.r.id, finalized_through=self.end)
        bad = replace(self.row, scenario=dict(self.row.scenario, round="2026-12-15/day-ahead-1"))
        with self.assertRaisesRegex(ValueError, "match settlement"):
            prepare(bad, [10, 30], recovery=proof)
        with self.assertRaisesRegex(ValueError, "window"):
            verify_recovery(
                replace(self.ctx, reveal_at=self.end),
                events,
                self.store,
                self.r.id,
                finalized_through=self.end,
            )
