import json
import unittest
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from socket import gaierror
from tempfile import TemporaryDirectory
from unittest.mock import call, patch
from urllib.error import HTTPError, URLError

from alken.chain.evidence import Event, Pending, RoundContext, Store
from alken.chain.settlement import snapshot_header
from alken.chain.signing import ReplayKey, sign, verify
from alken.catalog import from_snapshots
from alken.markets import Archive, IncompleteSeries, international, normalized
from alken.protocol import canonical, opt_in_message
from alken.rehearsal import replay
from alken.rounds import for_market, intervals, on
from alken.scenarios import derive, validate_asset, verify_public_assets


class CalendarTests(unittest.TestCase):
    def test_seed_and_clock(self):
        day = "2026-03-08"
        rounds = on(day)
        seed = bytes(range(32))
        self.assertEqual([len(derive(r, seed)) for r in rounds], [6, 42, 12, 54])
        self.assertEqual(derive(rounds[0], seed), derive(rounds[0], seed.hex()))
        self.assertNotEqual(derive(rounds[0], seed), derive(rounds[0], bytes(reversed(seed))))
        for r in rounds:
            for s in derive(r, seed):
                validate_asset(s["template"], s["asset"])
        self.assertEqual(len(intervals(day, "nyiso", "day-ahead")), 23)
        self.assertEqual(len(intervals("2026-11-01", "nyiso", "real-time")), 300)
        self.assertEqual(len(intervals("2026-10-25", "gb", "real-time")), 50)
        self.assertEqual(len(intervals(day, "ieso", "real-time")), 288)
        self.assertEqual(rounds[1].checkpoint("producer"), datetime(2026, 3, 10, 8, tzinfo=UTC))

    def test_unreachable_customer_load_is_rejected_at_enrollment(self):
        from alken.scenarios import validate_public

        r = on("2026-03-15")[0]
        s = next(s for s in derive(r, bytes(32)) if s["template"] == "consumer")
        s.update(source="customer", id=f"{r.id}/nyiso/customer-load")
        s["asset"].update(
            min_mw=0, start_load_mw=0, max_mw=10, ramp_mw_per_hour=0, min_energy_mwh=1
        )
        with self.assertRaisesRegex(ValueError, "required daily energy"):
            validate_public(r, s)

    def test_public_registry_requires_owner_and_frozen_fields(self):
        r = on("2026-05-01")[0]
        signer = ReplayKey()
        s = dict(derive(r, bytes(32))[0], source="customer", id=f"{r.id}/nyiso/customer-example")
        payload = {
            "round": r.id,
            "scenarios": [s],
            "owner": signer.ss58_address,
            "signature": sign(signer, opt_in_message(r.id, [s])),
        }

        def verify_bytes(address, message, sig):
            return verify(address, message, sig.hex())

        self.assertEqual(verify_public_assets(r, payload, signer.ss58_address, verify_bytes), [s])
        s["customer_email"] = "private"
        with self.assertRaises(ValueError):
            verify_public_assets(r, payload, signer.ss58_address, verify_bytes)
        payload["signature"] = sign(signer, opt_in_message(r.id, [s]))
        with self.assertRaises(ValueError):
            verify_public_assets(r, payload, signer.ss58_address, verify_bytes)


class MarketTests(unittest.TestCase):
    def test_nem_fallback_records_the_successful_operator_locator(self):
        day = date(2026, 6, 30)
        primary = international.reports("nem", day, "NSW1")[0]
        alternate = primary.replace("www.aemo.com.au", "aemo.com.au")
        start = datetime(2026, 6, 30)
        lines = ["REGION,SETTLEMENTDATE,RRP,PERIODTYPE"]
        for i in range(1, 289):
            end = start + timedelta(minutes=5 * i)
            lines.append(f"NSW1,{end:%Y/%m/%d %H:%M:%S},-1.25,TRADE")
        body = "\n".join(lines).encode()
        with TemporaryDirectory() as tmp:
            archive = Archive(Path(tmp) / "nem.sqlite")
            with patch.object(international, "download", return_value=body) as fetch:
                primary_result = archive.fetch("nem", "real-time", day)
                fetch.assert_called_once_with(primary)
            with patch.object(
                international, "download", side_effect=[URLError(gaierror()), body]
            ) as fetch:
                recovered = archive.fetch("nem", "real-time", day)
                self.assertEqual(fetch.call_args_list, [call(primary), call(alternate)])
            self.assertEqual(primary_result["sources"][0]["locator"], primary)
            self.assertEqual(recovered["digest"], primary_result["digest"])
            self.assertEqual(recovered["intervals"], 288)
            digest = sha256(body).hexdigest()
            self.assertEqual(recovered["sources"], [{"locator": alternate, "sha256": digest}])
            self.assertEqual(archive.read(digest), body)

    def test_alternate_is_only_used_for_nem_connection_failures(self):
        day = date(2026, 6, 30)
        nem = international.reports("nem", day, "NSW1")[0]
        wem = international.reports("wem", day, "WEM")[0]
        for url, failure in (
            (nem, HTTPError(nem, 403, "Forbidden", None, None)),
            (wem, URLError(gaierror())),
        ):
            with patch.object(international, "download", side_effect=failure) as fetch:
                with self.assertRaises(URLError):
                    international.fetch_report(url)
                fetch.assert_called_once_with(url)

    def test_month_end_price_interval_and_missing_row(self):
        b = b"REGION,SETTLEMENTDATE,TOTALDEMAND,RRP,PERIODTYPE\nNSW1,2026/07/01 00:00:00,0,-12.4400,TRADE\n"
        rows = list(international.parse("nem", date(2026, 6, 30), "NSW1", b))
        self.assertEqual(rows[0][0], datetime(2026, 6, 30, 13, 55, tzinfo=UTC))
        with self.assertRaises(IncompleteSeries):
            normalized("nem", "real-time", "2026-06-30", "NSW1", "price", rows)
        self.assertEqual(len(international.reports("wem", date(2026, 1, 1), "WEM")), 2)

    def test_exact_decimal_revision_and_dst(self):
        day = "2026-03-29"
        times = intervals(day, "gb", "real-time")
        a = normalized(
            "gb",
            "real-time",
            day,
            "GB",
            "price",
            [(t, Decimal("-12.4400")) for t in reversed(times)],
        )
        self.assertEqual((len(a), a[0]["price"]), (46, "-12.44"))
        with self.assertRaises(IncompleteSeries):
            normalized(
                "gb", "real-time", day, "GB", "price", [(t, 1) for t in times] + [(times[0], 2)]
            )
        with TemporaryDirectory() as tmp:
            archive = Archive(Path(tmp) / "data.sqlite")
            key = archive.put(canonical(a))
            self.assertEqual(json.loads(archive.read(key)), a)

    def test_da_producer_prices_freeze_before_generation(self):
        r = for_market("2026-06-24", "ercot", "day-ahead")
        s = next(
            s
            for s in derive(r, bytes(32))
            if s["template"] == "producer" and s["market"] == "ercot"
        )
        signer = ReplayKey()
        ctx = RoundContext(
            "00" * 32,
            1,
            "11" * 32,
            (r.id,),
            r.commit_at.timestamp(),
            r.reveal_at.timestamp(),
            (signer.ss58_address,),
            (),
        )
        with TemporaryDirectory() as tmp:
            archive = Archive(Path(tmp) / "data.sqlite")
            store = Store(Path(tmp) / "node.sqlite")
            events = []

            def snap(day, role, when, value):
                loc = s["location"] if role == "price" else "ercot"
                times = intervals(day, "ercot", r.mechanism)
                rows = normalized("ercot", r.mechanism, day, loc, role, [(t, value) for t in times])
                name = f"ercot/{r.mechanism}/{loc}/{role}/{day}"
                meta = dict(
                    series=name,
                    digest=archive.put(canonical(rows)),
                    intervals=len(rows),
                    complete=True,
                )
                payload = {
                    "source": meta,
                    "signatures": {
                        signer.ss58_address: sign(signer, canonical(snapshot_header(ctx, meta)))
                    },
                }
                events.append(
                    Event(
                        len(events) + 1,
                        0,
                        when.timestamp(),
                        signer.ss58_address,
                        "snapshot",
                        {"snapshots": [payload]},
                    )
                )
                return meta

            plant = s["asset"]["plant"]
            for i in range(31, 1, -1):
                day = r.day - timedelta(days=i)
                snap(day, plant, r.commit_at - timedelta(seconds=1), i)
            prior = r.day - timedelta(days=2)
            hist = snap(prior, "price", r.commit_at - timedelta(seconds=1), -10)
            snap(r.day - timedelta(days=1), "price", r.commit_at, 99)
            fixed = snap(r.day, "price", r.checkpoint("storage"), 7)
            snap(r.day, "price", r.checkpoint("storage") + timedelta(seconds=1), 42)
            observed = snap(r.day, plant, r.checkpoint("producer"), 19)
            expected = from_snapshots(ctx, events, store, archive, r.id, "ercot", "producer", [s])
            roles = expected["scenarios"][s["id"]]["inputs"]
            sources = expected["sources"]
            for role, meta in [
                ("prices", fixed),
                ("baseline_prices", hist),
                ("generation", observed),
            ]:
                self.assertEqual(sources[roles[role]]["digest"], meta["digest"])
            self.assertEqual(sources[roles["generation_history"]]["intervals"], 30 * 24)
            with self.assertRaises(Pending):
                from_snapshots(
                    ctx,
                    events,
                    store,
                    Archive(Path(tmp) / "empty.sqlite"),
                    r.id,
                    "ercot",
                    "producer",
                    [s],
                )


class CertifiedReplayTests(unittest.TestCase):
    def test_retry_reuses_proven_results_and_rejects_changed_inputs(self):
        from unittest.mock import patch
        from alken.chain.replay import certify_fixture_round
        from alken.evaluation import evaluate, _evaluate_scenario
        from alken.scoring import BenchmarkUnavailable

        r = for_market("2026-06-01", "nyiso", "day-ahead")
        base = derive(r, bytes(32))[0]
        base["asset"] = {
            "power_mw": 1,
            "energy_mwh": 1,
            "start_energy_mwh": 0,
            "round_trip_efficiency": 1,
            "wear_cost_per_mwh": 0,
        }
        cases = [dict(base, id=f"{base['id']}-{i}") for i in range(2)]

        def rows(day):
            return normalized(
                "nyiso",
                r.mechanism,
                day,
                base["location"],
                "price",
                [(t, 20) for t in intervals(day, "nyiso", r.mechanism)],
            )

        with TemporaryDirectory() as tmp:
            run = certify_fixture_round(
                cases,
                {"idle": []},
                commit_at=r.commit_at,
                checkpoint_at=r.checkpoint("storage"),
                sources={"prices": rows(r.day), "baseline_prices": rows(r.day - timedelta(days=2))},
                directory=tmp,
            )
            ctx = RoundContext(**run["transcript"]["context"])
            events = [Event(**e) for e in run["transcript"]["events"]]
            store = Store(Path(tmp) / "validator-0.sqlite")
            args = (ctx, events, store, run["manifest"], run["transcript"]["checkpoint_height"])

            def sometimes_pending(s, *other):
                if s["id"] == cases[1]["id"]:
                    raise BenchmarkUnavailable("time limit")
                return _evaluate_scenario(s, *other)

            with patch("alken.evaluation._evaluate_scenario", side_effect=sometimes_pending):
                with self.assertRaises(Pending):
                    evaluate(*args, cases)
            with patch("alken.evaluation._evaluate_scenario", wraps=_evaluate_scenario) as prove:
                self.assertEqual(len(evaluate(*args, cases)), 2)
                self.assertEqual(prove.call_count, 1)
            changed = [{**cases[0], "asset": {**base["asset"], "start_energy_mwh": 1}}, cases[1]]
            with self.assertRaisesRegex(ValueError, "frozen asset"):
                evaluate(*args, changed)

    def test_two_validators_and_restart(self):
        with TemporaryDirectory() as tmp:
            result = replay(tmp)
            self.assertEqual(result, replay(tmp))
            self.assertEqual(result["days"][0]["weights"]["owner"], "1")
            self.assertEqual(
                result["days"][1]["weights"],
                {"forecast": "0.8", "idle": "0.2", "missing": "0", "owner": "0"},
            )
