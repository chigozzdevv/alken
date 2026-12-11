import unittest
from datetime import date
from types import SimpleNamespace

from deploy.localnet.exercise import record_reward_events, reward_fixture


class LocalRewardTests(unittest.TestCase):
    def test_fixture_rewards_only_the_miner_in_each_product(self):
        keys = ["owner", "validator", "miner"]
        graph = SimpleNamespace(
            hotkeys=keys,
            owner_hotkey=keys[0],
            neurons=[SimpleNamespace(hotkey=k, uid=i) for i, k in enumerate(keys)],
        )
        for mechanism in (0, 1):
            self.assertEqual(
                reward_fixture(graph, "miner", date(2026, 12, 11), mechanism), {0: 0, 1: 0, 2: 1}
            )

    def test_counts_only_positive_emissions_after_both_mechanism_reveals(self):
        commits = {(2, "alice"), (2, "bob"), (4098, "alice"), (4098, "bob")}
        reveals, emissions = {}, {}

        def record(name, attrs):
            return {
                "event": {"module_id": "SubtensorModule", "event_id": name, "attributes": attrs}
            }

        def reveal(index, who):
            return record("TimelockedWeightsRevealed", (index, who))

        def credit(index, amount):
            return record(
                "IncentiveAlphaEmittedToMiners", {"netuid": index, "emissions": [0, 0, amount]}
            )

        record_reward_events(
            [reveal(2, "alice"), credit(2, 5), reveal(4098, "someone")],
            7,
            2,
            commits,
            reveals,
            emissions,
        )
        self.assertEqual(reveals, {(2, "alice"): 7})
        self.assertFalse(emissions)
        record_reward_events(
            [
                reveal(2, "bob"),
                credit(2, 5),
                reveal(4098, "alice"),
                reveal(4098, "bob"),
                credit(4098, 0),
            ],
            9,
            2,
            commits,
            reveals,
            emissions,
        )
        self.assertEqual(emissions, {2: {"block": 9, "miner_rao": 5}})
        record_reward_events([credit(4098, 8)], 10, 2, commits, reveals, emissions)
        self.assertEqual(emissions[4098], {"block": 10, "miner_rao": 8})
