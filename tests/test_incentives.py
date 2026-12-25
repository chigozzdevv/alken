import unittest
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D
from itertools import product

from alken.scoring.incentives import (
    Specialist,
    _allocate,
    _repeat_cap,
    _similarity,
    evaluate,
    multiplier,
    prepare,
    specialists,
)
from alken.scoring.penalties import profit_floor
from alken.scoring.window import ScenarioResult, rank, ranking_plan
from alken.simulator import project, settle

from deploy.testnet.incentive_audit import _omissions, _variant

DAY = date(2026, 12, 14)
START = datetime(2026, 11, 1, tzinfo=UTC)
OPTIONS = dict(as_of=DAY, mechanism="day-ahead", owner="owner")
BATTERY = dict(
    power_mw=2,
    energy_mwh=4,
    start_energy_mwh=2,
    wear_cost_per_mwh=2,
    round_trip_efficiency="0.82",
)
PRODUCER = dict(
    capacity_mw=3,
    connection_mw=2,
    battery=BATTERY,
    production_credit_per_mwh=5,
    grid_charging=False,
)
LOAD = dict(
    min_mw=0, max_mw=10, min_energy_mwh=0, ramp_mw_per_hour=10, start_load_mw=5, value_per_mwh=20
)


def scenario(i=0, template="consumer", asset=LOAD):
    day = DAY - timedelta(days=i // 2)
    return dict(
        id=str(i),
        day=str(day),
        market="caiso",
        source="synthetic",
        product="da",
        template=template,
        intervals=2,
        interval_minutes=60,
        asset=asset,
        round=str(day),
    )


def contest(count=20):
    result = []
    for i in range(count):
        s = scenario(i)
        actions = {"a": ["10.000", "0.000"], "b": ["10.000", "0.000"], "c": ["7.000", "1.000"]}
        if i == 0:
            actions["a"] = ["0.000", "10.000"]
        plans = {k: project(s, dict(load_mw=v)) for k, v in actions.items()}
        prices = (10, 30)
        profits = {k: settle(s, plan, prices)["profit"] for k, plan in plans.items()}
        r = ScenarioResult(s, START + timedelta(days=i + 1), D(50), D(100), profits, plans)
        result.append(prepare(r, prices))
    return result


class Bounds(unittest.TestCase):
    def test_lower_bound_over_both_tariff_signs_inventory_limits_and_shortfall(self):
        cases = [scenario(template="storage", asset=BATTERY)]
        cases.extend(
            scenario(template="producer", asset=dict(PRODUCER, grid_charging=grid))
            for grid in (True, False)
        )
        cases.extend(scenario(asset=dict(LOAD, min_energy_mwh=9, value_per_mwh=v)) for v in (0, 45))
        for s, prices, actions in product(
            cases,
            product((-40, 0, 30), repeat=2),
            product(("-2.000", "0.000", "2.000", "10.000"), repeat=2),
        ):
            generation = None
            if s["template"] == "consumer":
                proposal = {"load_mw": actions}
            elif s["template"] == "producer":
                generation = (3, 1)
                proposal = {"output_share": ["1.000", "0.500"], "battery_mw": actions}
            else:
                proposal = {"net_mw": actions}
            plan = project(s, proposal)
            profit = settle(s, plan, prices, generation)["profit"]
            self.assertLessEqual(profit_floor(s, prices, generation), profit)

    def test_rejects_altered_cashflows_and_actions_before_testing_omissions(self):
        r = contest(1)[0].row
        with self.assertRaisesRegex(ValueError, "reproduce"):
            prepare(replace(r, profits={**r.profits, "a": D(0)}), [10, 30])
        s = scenario(template="producer", asset=PRODUCER)
        proposal = project(s, {"battery_mw": ["2.000"] * 2, "output_share": ["1.000"] * 2})
        settled = settle(s, proposal, [10, 30], [3, 1])
        policy = ranking_plan(s, proposal, settled)
        row = replace(
            r,
            scenario=s,
            profits={"k": settled["profit"]},
            plans={"k": policy},
            baseline=D(0),
            hindsight=D(500),
        )
        prepare(row, [10, 30], [3, 1])
        policy["retained_generation_mw"][0] = "100.000"
        with self.assertRaisesRegex(ValueError, "reproduce"):
            prepare(row, [10, 30], [3, 1])

    def test_no_gap_does_not_excuse_a_loss_or_a_miss(self):
        row = replace(contest(1)[0].row, baseline=D(100))
        case = prepare(row, [10, 30])
        self.assertGreaterEqual(case.penalty, D(200))
        self.assertEqual(case.overlap, {})
        with self.assertRaises(ValueError):
            profit_floor(dict(row.scenario, source="private"), [10, 30])


class IncentiveTests(unittest.TestCase):
    def test_hiding_a_loss_cannot_improve_score_or_normalized_credit(self):
        cases = contest()
        since = dict.fromkeys("abc", START)
        actual = evaluate(cases, since, **OPTIONS)
        self.assertEqual(actual["stats"]["a"]["score"], D(".8"))
        self.assertGreater(actual["weights"]["a"], 0)
        self.assertGreater(actual["weights"]["c"], 0)
        live = rank([case.row for case in cases], since, **OPTIONS)
        self.assertEqual(live["scores"]["a"], D(".8"))
        for miner, index in product(since, range(len(cases))):
            removal = {str(index)}
            for j in range(4):
                test = evaluate(cases, since, omit={miner: removal}, **OPTIONS)
                self.assertLessEqual(test["stats"][miner]["score"], actual["stats"][miner]["score"])
                self.assertLessEqual(test["weights"][miner], actual["weights"][miner])
                for other in since.keys() - {miner}:
                    self.assertGreaterEqual(test["credits"][other], actual["credits"][other])
                removal.add(str((index + j + 1) % len(cases)))
        self.assertEqual(live, rank([case.row for case in cases], since, **OPTIONS))

    def test_exact_clone_has_no_additional_credit_against_a_distinct_rival(self):
        cases = contest()[1:]
        base = evaluate(cases, dict.fromkeys("ac", START), **OPTIONS)
        copies = evaluate(cases, dict.fromkeys("abc", START), **OPTIONS)
        self.assertEqual(copies["weights"]["a"], copies["weights"]["b"])
        self.assertAlmostEqual(base["weights"]["a"], copies["weights"]["a"] * 2)
        self.assertAlmostEqual(base["weights"]["c"], copies["weights"]["c"])
        self.assertEqual(copies, evaluate(reversed(cases), dict.fromkeys("cba", START), **OPTIONS))

    def test_identical_actions_cannot_dilute_a_partially_similar_rival(self):
        cases = []
        perturbed = []
        for item in contest()[1:]:
            r = item.row
            plans = {**r.plans, "c": project(r.scenario, {"load_mw": ["9.850", "0.150"]})}
            changed = replace(r, profits={**r.profits, "c": D(97)}, plans=plans)
            cases.append(prepare(changed, [10, 30]))
            perturbed.append(prepare(_variant(changed, "a", "b", [10, 30], None), [10, 30]))
        base = evaluate(cases, dict.fromkeys("ac", START), **OPTIONS)
        copies = evaluate(cases, dict.fromkeys("abc", START), **OPTIONS)
        self.assertAlmostEqual(base["weights"]["a"], copies["weights"]["a"] * 2)
        self.assertAlmostEqual(base["weights"]["c"], copies["weights"]["c"])
        near = evaluate(perturbed, dict.fromkeys("abc", START), **OPTIONS)
        self.assertGreaterEqual(near["weights"]["c"], base["weights"]["c"])
        for index in range(1, 20):
            partial = evaluate(
                cases, dict.fromkeys("abc", START), omit={"a": {str(index)}}, **OPTIONS
            )
            self.assertLess(partial["weights"]["a"], copies["weights"]["a"])
            self.assertGreaterEqual(partial["credits"]["c"], copies["credits"]["c"])

    def test_duplicate_cap_shares_common_credit_and_retains_unique_excess(self):
        offers = {"a": D(5), "b": D(3), "c": D(1)}
        overlap = {(a, b): D(1) for a, b in product(offers, repeat=2) if a != b}
        paid = dict(_allocate(offers, overlap))
        self.assertAlmostEqual(sum(paid.values()), D(5))
        self.assertAlmostEqual(paid["a"] - paid["b"], D(2))
        self.assertAlmostEqual(paid["b"] - paid["c"], D(1))

    def test_one_decoy_win_cannot_release_a_repeated_copy(self):
        shared = [D(".5")] * 12
        self.assertEqual(_repeat_cap(shared + [D(1)], 0), D(".5"))
        self.assertEqual(_repeat_cap(shared, 1), D(".5"))
        self.assertEqual(_repeat_cap([D(1)] * 12, 0), D(1))

    def test_bridge_does_not_merge_unrelated_miners_and_noise_has_no_cliff(self):
        actions = [[D(0)] * 2]

        def similar(distance):
            return _similarity(actions, [[D(distance)] * 2], D(0))

        self.assertEqual(similar(".010"), 1)
        self.assertEqual(similar(".020"), D(".5"))
        self.assertEqual(similar(".030"), 0)
        self.assertEqual(_similarity(actions, [[D(".001")] * 2], D(1)), 1)
        overlap = {(a, b): D(1) for a, b in ("ab", "ba", "bc", "cb")}
        credit = dict(_allocate(dict.fromkeys("abc", D(1)), overlap))
        self.assertEqual(credit["a"], D(".5"))
        self.assertEqual(credit["c"], D(".5"))
        self.assertAlmostEqual(credit["b"], D(1) / 3)

    def test_graduated_rule_has_no_jump_at_ninety_five(self):
        self.assertEqual(multiplier(".94999", False), 0)
        self.assertTrue(D(".949") < multiplier(".94999") < D(".95"))
        self.assertEqual(multiplier(".80"), 0)
        self.assertEqual(multiplier(".90"), D(".6"))
        self.assertEqual(multiplier(".95"), D(".95"))
        self.assertEqual(multiplier(1), 1)
        values = [multiplier(D(i) / 1000) for i in range(1001)]
        self.assertEqual(values, sorted(values))
        cases = contest()
        since = dict.fromkeys("abc", START)
        omit = {"b": {"5", "6"}}
        hard = evaluate(cases, since, omit=omit, graduated=False, **OPTIONS)
        soft = evaluate(cases, since, omit=omit, **OPTIONS)
        self.assertEqual(hard["weights"]["b"], 0)
        self.assertGreater(soft["weights"]["b"], 0)

    def test_window_eligibility_excludes_other_mechanisms_and_late_registrations(self):
        cases = contest()
        since = {"a": cases[-1].row.commit_time}
        self.assertEqual(evaluate(cases, since, **OPTIONS)["stats"]["a"]["due"], 0)
        since = {"a": START}
        self.assertEqual(evaluate(cases[:9], since, **OPTIONS)["weights"]["owner"], 1)
        other = dict(OPTIONS, mechanism="real-time")
        self.assertEqual(evaluate(cases, since, **other)["stats"]["a"]["due"], 0)
        with self.assertRaises(ValueError):
            evaluate(cases + cases, since, **OPTIONS)

    def test_profitable_market_cannot_pay_a_net_loser(self):
        cases = contest()
        since = dict.fromkeys("abc", START)
        for case in list(cases):
            r = case.row
            s = dict(r.scenario, market="miso", id="other-" + r.scenario["id"])
            plan = project(s, {"load_mw": ["0.000", "10.000"]})
            other = replace(
                r,
                scenario=s,
                profits=dict.fromkeys(since, D(-100)),
                plans=dict.fromkeys(since, plan),
            )
            cases.append(prepare(other, [10, 30]))
        strict = evaluate(cases, since, **OPTIONS)
        local = evaluate(cases, since, **OPTIONS, per_market=True)
        self.assertEqual(strict["weights"]["a"], 0)
        self.assertEqual(local["stats"]["a"]["score"], strict["stats"]["a"]["score"])
        self.assertLess(local["stats"]["a"]["score"], 0)
        self.assertEqual(local["weights"]["a"], 0)
        self.assertEqual(local["weights"]["owner"], 1)
        self.assertIn("nonpositive_score", local["stats"]["a"]["blocked"])
        missing = evaluate(cases, since, **OPTIONS, per_market=True, omit={"a": {"other-2"}})
        self.assertEqual(missing["weights"]["a"], 0)

    def test_market_rewards_average_squared_positive_market_scores(self):
        cases = contest()[1:]
        others = []
        for item in cases:
            r = item.row
            s = dict(r.scenario, market="ieso", id="cad-" + r.scenario["id"])
            plan = project(s, {"load_mw": ["8.000", "0.000"]})
            other = replace(r, scenario=s, profits={"a": D(80)}, plans={"a": plan})
            others.append(prepare(other, [10, 30]))
        board = evaluate(cases + others, {"a": START}, **OPTIONS, per_market=True)
        data = board["stats"]["a"]
        self.assertEqual(data["score"], D(".8"))
        self.assertEqual(data["raw"], D(".68"))
        self.assertEqual(data["blocked"], [])

    def test_unscored_loss_and_unrelated_currency_cannot_be_hidden(self):
        cases = contest()[1:]
        r = cases[0].row
        s = dict(r.scenario, market="ieso", id="other")
        plan = project(s, {"load_mw": ["0.000", "10.000"]})
        loss = replace(r, scenario=s, profits={"a": D(-100)}, plans={"a": plan})
        case = prepare(loss, [10, 30])
        board = evaluate(cases + [case], {"a": START}, **OPTIONS, per_market=True)
        stats = board["stats"]["a"]
        self.assertEqual(stats["score"], 1)
        self.assertEqual(stats["accounted_change"], {"USD": D(950), "CAD": D(-150)})
        self.assertEqual(stats["blocked"], ["currency_loss"])
        self.assertEqual(board["weights"]["a"], 0)
        invalid = replace(case, row=replace(loss, scenario=dict(s, currency="USD")))
        with self.assertRaisesRegex(ValueError, "currency"):
            evaluate(cases + [invalid], {"a": START}, **OPTIONS, per_market=True)

    def test_zero_overall_score_keeps_credit_at_zero(self):
        cases = contest()[1:]
        for item in list(cases):
            r = item.row
            s = dict(r.scenario, market="miso", id="other-" + r.scenario["id"])
            plan = project(s, {"load_mw": ["0.000", "0.000"]})
            cases.append(
                prepare(replace(r, scenario=s, profits={"a": D(0)}, plans={"a": plan}), [10, 30])
            )
        result = evaluate(cases, {"a": START}, per_market=True, **OPTIONS)
        self.assertEqual(result["stats"]["a"]["score"], 0)
        self.assertEqual(result["stats"]["a"]["raw"], 0)
        self.assertEqual(result["weights"]["owner"], 1)

    def test_report_compares_baseline_with_every_single_and_round_omission(self):
        cases = contest()
        since = dict.fromkeys("abc", START)
        for mode in (True, False):
            kw = dict(OPTIONS, per_market=mode)
            board = evaluate(cases, since, **kw)
            tests = _omissions(cases, since, kw, board, "a")
            self.assertEqual(tests["live_single_score_gains"], 1)
            self.assertEqual(tests["single"]["tested"], 20)
            self.assertEqual(tests["round"]["tested"], 10)
            self.assertEqual(tests["single"]["score_gains"], [])
            self.assertEqual(tests["round"]["weight_gains"], [])
            if mode:
                for kind in ("recovered_single", "recovered_round"):
                    self.assertEqual(tests[kind]["score_gains"], [])
                    self.assertEqual(tests[kind]["weight_gains"], [])
                self.assertEqual(tests["latest_round_removed"]["recovered"]["recovered"], 2)


class SpecialistAudit(unittest.TestCase):
    def test_fixed_budget_misses_and_declaration_cutoff(self):
        first = DAY - timedelta(days=13)
        args = dict(first_day=first, **OPTIONS)
        start = dict.fromkeys("ab", START)
        declaration = Specialist("a", "caiso", "day-ahead", first, START)
        cases = contest()[1:]
        panel = specialists(cases, start, (declaration,), **args)
        self.assertAlmostEqual(panel["weights"]["a"], D(1) / 3)
        self.assertEqual(panel["weights"]["b"], 0)
        self.assertAlmostEqual(panel["weights"]["owner"], D(2) / 3)
        omitted = specialists(cases, start, (declaration,), omit={"a": {"1"}}, **args)
        self.assertEqual(omitted["markets"]["caiso"]["stats"]["a"]["due"], len(cases))
        self.assertEqual(omitted["markets"]["caiso"]["stats"]["a"]["valid"], len(cases) - 1)
        seed = datetime.combine(first - timedelta(days=2), datetime.min.time(), UTC) + timedelta(
            hours=8
        )
        for invalid in [
            (declaration, replace(declaration, market="ieso")),
            (replace(declaration, observed_at=seed),),
            (replace(declaration, market="gb"),),
            (replace(declaration, mechanism="real-time"),),
            (replace(declaration, first_day=DAY),),
        ]:
            with self.assertRaises(ValueError):
                specialists(cases, start, invalid, **args)

    def test_repeated_near_identical_history_does_not_multiply_weight(self):
        cases = []
        copies = {f"copy{i}" for i in range(9)}
        for item in contest()[1:]:
            row = item.row
            variant = _variant(row, "a", "b", [10, 30], None)
            expanded = replace(
                row,
                plans={**row.plans, **dict.fromkeys(copies, variant.plans["b"])},
                profits={**row.profits, **dict.fromkeys(copies, variant.profits["b"])},
            )
            cases.append(prepare(expanded, [10, 30]))
        base = evaluate(cases, dict.fromkeys("ac", START), **OPTIONS)
        replicated = evaluate(cases, dict.fromkeys({"a", "c"} | copies, START), **OPTIONS)
        self.assertAlmostEqual(replicated["weights"]["c"], base["weights"]["c"])
        self.assertGreater(replicated["weights"]["copy0"], 0)
