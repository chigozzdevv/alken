import dataclasses
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from alken.chain.evidence import (
    Event,
    Pending,
    RoundContext,
    Store,
    check_proof,
    digest,
    encode,
    last_commitments,
    merkle_proof,
    sign_batch,
    tree,
    verify_receipt_batches,
)
from alken.chain.node import prepare, released
from alken.chain.settlement import (
    make_manifest,
    proposal_in_attempt,
    revision,
    select_snapshot,
    select_versioned,
    settlement_key,
    snapshot_header,
    verified_manifest,
    vote,
)
from alken.chain.signing import ReplayKey, public_key, sign
from alken.chain.subtensor import commitment_call, decode_block, remark_call
from alken.protocol import bundle_hash, opt_in_message
from alken.rounds import get


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Store(Path(self.temp.name) / "a.sqlite")
        self.signers = sorted((ReplayKey(), ReplayKey()), key=lambda s: public_key(s.ss58_address))
        self.miner = ReplayKey().ss58_address
        self.r = "2026-12-23/day-ahead-1"
        self.ctx = RoundContext(
            "00" * 32,
            1,
            "11" * 32,
            (self.r,),
            100,
            200,
            tuple(v.ss58_address for v in self.signers),
            (self.miner,),
            6,
            0,
        )
        bundle = {"round": self.r, "hotkey": self.miner, "schedules": []}
        self.reveal = {"round": self.r, "hotkey": self.miner, "bundle": bundle, "salt": "01" * 32}
        self.commit = Event(
            5,
            0,
            99,
            self.miner,
            "commit",
            {
                "netuid": 1,
                "rounds": [self.r],
                "hashes": [bundle_hash(bundle, bytes.fromhex(self.reveal["salt"])).hex()],
            },
        )

    def receipt(self, reveals):
        signatures = {}
        for key in self.signers:
            header, signatures[key.ss58_address] = sign_batch(
                self.ctx, [self.commit], self.db, reveals, key
            )
        return Event(
            10, 0, 100, self.miner, "receipt", {"header": header, "signatures": signatures}
        )

    def test_deadline_quorum_and_recovery(self):
        anchor = self.receipt([self.reveal])
        events = [self.commit, anchor]
        self.assertEqual(
            verify_receipt_batches(self.ctx, events, self.db),
            ({self.miner: self.reveal}, [[10, 0]]),
        )
        fresh = Store(Path(self.temp.name) / "new.sqlite")
        with self.assertRaises(Pending):
            verify_receipt_batches(self.ctx, events, fresh)
        bad = dict(
            anchor.data,
            signatures={
                self.signers[0].ss58_address: anchor.data["signatures"][
                    self.signers[0].ss58_address
                ]
            },
        )
        for changed in (
            dataclasses.replace(anchor, time=200),
            dataclasses.replace(anchor, data=bad),
        ):
            self.assertEqual(
                verify_receipt_batches(self.ctx, [self.commit, changed], self.db), ({}, [])
            )
        self.assertEqual(
            verify_receipt_batches(self.ctx, events, self.db, observer_at=99), ({}, [])
        )
        self.assertEqual(
            verify_receipt_batches(self.ctx, events, self.db, observer_at=250)[0],
            {self.miner: self.reveal},
        )

    def test_merkle_paths_and_last_commitments(self):
        leaves = [digest(i) for i in range(3)]
        for target in leaves:
            self.assertTrue(check_proof(target, merkle_proof(leaves, target), tree(leaves)[-1][0]))
            self.assertFalse(check_proof(target, [[3, target]], tree(leaves)[-1][0]))
        self.assertFalse(check_proof(leaves[0], ["broken"], leaves[0]))
        late = dataclasses.replace(
            self.commit, index=1, time=100, data=dict(self.commit.data, hashes=[])
        )
        self.assertEqual(
            last_commitments(self.ctx, [self.commit, late])[self.miner, self.r],
            self.commit.data["hashes"][0],
        )
        self.assertIsNone(
            last_commitments(self.ctx, [self.commit, dataclasses.replace(late, time=99)])[
                self.miner, self.r
            ]
        )

    def test_copied_commitment_cannot_reassign_a_revealed_bundle(self):
        copier = ReplayKey().ss58_address
        ctx = dataclasses.replace(self.ctx, miners=(self.miner, copier))
        copied = dataclasses.replace(self.commit, index=1, signer=copier)
        events = [self.commit, copied]
        reveal = dict(self.reveal, hotkey=copier)
        with self.assertRaisesRegex(ValueError, "identity mismatch"):
            sign_batch(ctx, events, self.db, [reveal], self.signers[0])
        reveal["bundle"] = dict(reveal["bundle"], hotkey=copier)
        with self.assertRaisesRegex(ValueError, "no matching timely commitment"):
            sign_batch(ctx, events, self.db, [reveal], self.signers[0])

    def test_empty_batch_and_absent_batch_differ(self):
        key = settlement_key(self.ctx, self.r, "ieso", "storage", 300)

        def manifest(events):
            return make_manifest(
                self.ctx,
                events,
                self.db,
                key,
                {"x": {"price": "spot"}},
                {"spot": {"complete": True}},
                adapter_version="a",
                scoring_version="s",
                frozen_scenarios={
                    "x": {
                        "id": "x",
                        "source": "synthetic",
                        "round": self.r,
                        "market": "ieso",
                        "template": "storage",
                    }
                },
            )

        self.assertEqual(manifest([])["scenarios"]["x"]["reason"], "receipt-outage")
        self.assertEqual(manifest([self.receipt([])])["scenarios"]["x"]["status"], "scored")

    def test_rotating_proposals_and_scoped_votes(self):
        key = settlement_key(self.ctx, self.r, "ieso", "storage", 300)
        body = {"key": key, "test": 1}
        ref = self.db.put(body)
        a, b = self.signers

        def proposal(h, i, attempt, signer):
            return Event(
                h,
                i,
                300,
                signer.ss58_address,
                "proposal",
                {"key": key, "attempt": attempt, "digest": ref},
            )

        events = [
            proposal(40, 0, 0, b),
            proposal(40, 1, 0, a),
            proposal(41, 0, 0, a),
            proposal(46, 0, 1, b),
        ]
        self.assertEqual(proposal_in_attempt(self.ctx, events, key, 40, 0).ref, [40, 1])
        signatures = {
            v.ss58_address: vote(self.ctx, events, self.db, key, 40, 0, v, body)
            for v in self.signers
        }
        stale = Event(
            47,
            0,
            306,
            self.miner,
            "certificate",
            {"key": key, "attempt": 1, "proposal": [46, 0], "signatures": signatures},
        )
        self.assertIsNone(verified_manifest(self.ctx, [*events, stale], self.db, key, 40, body))
        valid = Event(
            44,
            0,
            304,
            self.miner,
            "certificate",
            {"key": key, "attempt": 0, "proposal": [40, 1], "signatures": signatures},
        )
        self.assertEqual(
            verified_manifest(self.ctx, [*events, valid], self.db, key, 40, body), body
        )
        with self.assertRaises(Pending):
            verified_manifest(self.ctx, [*events, valid], self.db, key, 40, dict(body, test=2))

    def test_source_edition_and_snapshot_cutoff(self):
        data = [{"interval_start": "t1", "price": "1.5", "fetched_at": "local"}]
        a = revision("price", 1, 100, data, ["t1"], source_id="a")
        b = dict(a, revision="b", edition=2, published_at=101)
        self.assertTrue(a["complete"])
        self.assertEqual(select_versioned([a, b], 100), a)
        with self.assertRaises(Pending):
            select_versioned([a, dict(a, digest="ff" * 32)], 100)
        self.assertFalse(revision("price", 1, 100, data, ["t1", "t2"], source_id="a")["complete"])
        votes = {
            k.ss58_address: sign(k, encode(snapshot_header(self.ctx, a))) for k in self.signers
        }
        anchor = Event(
            5, 1, 100, self.miner, "snapshot", {"snapshots": [{"source": a, "signatures": votes}]}
        )
        self.assertEqual(select_snapshot(self.ctx, [anchor], "price", 100), a)
        self.assertIsNone(select_snapshot(self.ctx, [anchor], "price", 99))

    def test_miner_restart_and_release(self):
        h = prepare(self.db, self.r, self.miner, [])
        self.assertEqual(h, prepare(Store(self.db.path), self.r, self.miner, []))
        self.assertEqual(self.db.path.stat().st_mode & 0o077, 0)
        with self.assertRaises(ValueError):
            prepare(self.db, self.r, self.miner, [{}])
        cutoff = get(self.r).commit_at.timestamp()
        with self.assertRaises(Pending):
            released(self.db, self.r, self.miner, cutoff - 0.01)
        self.assertEqual(released(self.db, self.r, self.miner, cutoff)["hotkey"], self.miner)

    def test_sdk_uses_successful_extrinsics(self):
        tc = commitment_call(1, ["ab" * 32])
        self.assertEqual(tc.params["info"]["fields"], [{"Raw32": bytes.fromhex("ab" * 32)}])
        tx = remark_call("receipt", {"x": "y"})
        ex = {
            "address": self.miner,
            "call": {
                "call_module": "System",
                "call_function": "remark_with_event",
                "call_args": [{"name": "remark", "value": "0x" + tx.params["remark"].hex()}],
            },
        }
        from datetime import UTC, datetime

        info = SimpleNamespace(
            number=11, timestamp=datetime.fromtimestamp(110, UTC), extrinsics=[ex, ex]
        )
        records = [
            {"extrinsic_idx": i, "event": {"module_id": "System", "event_id": out}}
            for i, out in enumerate(("ExtrinsicSuccess", "ExtrinsicFailed"))
        ]
        events = decode_block(info, records, self.ctx)
        self.assertEqual([(e.index, e.kind, e.data) for e in events], [(0, "receipt", {"x": "y"})])

    def test_signed_peer_response_is_bound_to_the_request(self):
        from http.client import parse_headers
        from io import BytesIO

        from alken.chain.peer import handler
        from bittensor import http_auth
        from bittensor.keyfiles import Keypair

        caller, responder = [Keypair.create_from_uri("//" + dev) for dev in ("Alice", "Bob")]
        path = "/v1/reveal/" + self.r
        headers = http_auth.sign(
            caller, method="GET", path=path, receiver_ss58=responder.ss58_address
        )
        raw = (
            "GET "
            + path
            + " HTTP/1.0\r\n"
            + "".join(f"{k}: {v}\r\n" for k, v in headers.items())
            + "\r\n"
        ).encode()

        class Connection:
            def __init__(self):
                self.out = BytesIO()

            def makefile(self, *args):
                return BytesIO(raw)

            def sendall(self, data):
                self.out.write(data)

        H = handler(responder, lambda method, path, body, who: {"caller": who}, self.db)
        conn = Connection()
        with patch.object(H, "log_message"):
            H(conn, ("127.0.0.1", 0), None)
            second = Connection()
            H(second, ("127.0.0.1", 0), None)
        self.assertIn(b"401", second.out.getvalue().splitlines()[0])
        conn.out.seek(0)
        self.assertIn(b"200", conn.out.readline())
        signed = parse_headers(conn.out)
        content = conn.out.read()
        response = http_auth.verify(
            signed,
            content,
            method="RESPONSE",
            path=path,
            self_hotkey_ss58=caller.ss58_address,
            expected_crypto_type=1,
        )
        self.assertEqual(response.hotkey_ss58, responder.ss58_address)
        self.assertEqual(
            json.loads(content),
            {
                "nonce": int(headers[http_auth.HEADER_NONCE]),
                "status": 200,
                "result": {"caller": caller.ss58_address},
            },
        )

    def test_partial_local_journal_cannot_publish_weights(self):
        import asyncio
        from datetime import timedelta
        from unittest.mock import AsyncMock

        from alken.chain.ledger import reconcile_window
        from alken.evaluation import Journal

        journal = Journal(self.db.path)
        r = get(self.r)
        ctx = dataclasses.replace(
            self.ctx, commit_at=r.commit_at.timestamp(), reveal_at=r.reveal_at.timestamp()
        )
        cutoff = int(r.checkpoint("storage").timestamp())
        key = settlement_key(ctx, r.id, "ieso", "storage", cutoff)
        m = {"key": key}
        events = [
            Event(
                20,
                0,
                cutoff,
                self.signers[0].ss58_address,
                "proposal",
                {"key": key, "attempt": 0, "digest": digest(m)},
            )
        ]
        sigs = {s.ss58_address: vote(ctx, events, self.db, key, 20, 0, s, m) for s in self.signers}
        events.append(
            Event(
                21,
                0,
                cutoff + 1,
                self.miner,
                "certificate",
                {"key": key, "attempt": 0, "proposal": [20, 0], "signatures": sigs},
            )
        )
        final = r.checkpoint("storage") + timedelta(seconds=20)

        async def stamp(block):
            return final if block == 21 else r.seed_at - timedelta(seconds=2)

        client = SimpleNamespace(
            finalized_block=AsyncMock(return_value=21),
            timestamp=stamp,
            subnets=SimpleNamespace(
                metagraph=AsyncMock(return_value=SimpleNamespace(network_registered_at=5))
            ),
            _substrate=SimpleNamespace(block_hash=AsyncMock(return_value="0x" + ctx.genesis)),
        )
        chain = SimpleNamespace(
            client=client,
            context=AsyncMock(
                side_effect=lambda net, ids, *args: dataclasses.replace(ctx, rounds=tuple(ids))
            ),
            block_at_or_after=AsyncMock(return_value=20),
        )
        with (
            patch("alken.chain.ledger.anchors", new=AsyncMock(return_value=events)),
            self.assertRaises(Pending),
        ):
            asyncio.run(
                reconcile_window(chain, self.db, journal, 1, as_of=r.day, mechanism="day-ahead")
            )

    def test_owner_list_verified_before_scenario_derivation(self):
        from validator.cli import _view

        owner = self.signers[0]
        envelope = {
            "round": self.r,
            "owner": owner.ss58_address,
            "scenarios": [],
            "signature": sign(owner, opt_in_message(self.r, [])),
        }
        path = Path(self.temp.name) / "assets.json"
        path.write_text(json.dumps(envelope))
        args = SimpleNamespace(
            round=self.r,
            public_assets=str(path),
            market="ieso",
            template="storage",
            archive=self.db.path,
        )
        with patch("alken.catalog.from_snapshots", return_value={}) as reconstruct:
            _view(args, self.ctx, [], self.db, owner.ss58_address)
            reconstruct.assert_called_once()
            with self.assertRaises(ValueError):
                _view(args, self.ctx, [], self.db, self.signers[1].ss58_address)


if __name__ == "__main__":
    unittest.main()
