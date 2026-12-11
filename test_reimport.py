"""Offline importer contract checks; graph effects are exercised by live QA."""

import unittest

from graph_store import import_coins, normalise_coin
from test_graph_store import FakeDriver


class ReimportInputTests(unittest.TestCase):
    def test_duplicate_coin_snapshots_are_rejected_before_any_write(self):
        coin = normalise_coin({"id": 1})
        driver = FakeDriver()
        with self.assertRaisesRegex(ValueError, "duplicate coin ids"):
            import_coins(driver, [coin, coin], "neo4j", batch_size=1)
        self.assertEqual(driver.constraints, [])
        self.assertEqual(driver.batches, [])

    def test_conflicting_shared_dynasties_are_rejected_before_any_write(self):
        for batch_size in (1, 2):
            with self.subTest(batch_size=batch_size):
                coins = [
                    normalise_coin(
                        {
                            "id": coin_id,
                            "ruler": [
                                {
                                    "id": "shared",
                                    "name": "Ruler",
                                    "group": {"id": dynasty, "name": dynasty},
                                }
                            ],
                        }
                    )
                    for coin_id, dynasty in [(1, "old"), (2, "new")]
                ]
                driver = FakeDriver()
                with self.assertRaisesRegex(ValueError, "Conflicting dynasty"):
                    import_coins(driver, coins, "neo4j", batch_size=batch_size)
                self.assertEqual(driver.constraints, [])
                self.assertEqual(driver.batches, [])

    def test_absence_and_same_coin_conflicts_are_also_rejected(self):
        from copy import deepcopy

        ruler = {
            "id": "shared",
            "name": "Ruler",
            "group": {"id": "dynasty", "name": "Dynasty"},
        }
        present = normalise_coin({"id": 1, "ruler": [ruler]})
        absent = normalise_coin({"id": 2, "ruler": [{"id": "shared", "name": "Ruler"}]})
        same_coin = deepcopy(present)
        same_coin["rulers"].append(absent["rulers"][0])
        for coins in ([present, absent], [absent, present], [same_coin]):
            with self.subTest(records=len(coins)):
                snapshot = deepcopy(coins)
                driver = FakeDriver()
                with self.assertRaisesRegex(ValueError, "Conflicting dynasty"):
                    import_coins(driver, coins, "neo4j")
                self.assertEqual(coins, snapshot)
                self.assertEqual(driver.constraints, [])
                self.assertEqual(driver.batches, [])

    def test_consistent_shared_rulers_and_empty_batches_are_supported(self):
        from copy import deepcopy

        for with_dynasty in (False, True):
            ruler = {"id": "shared", "name": "Ruler"}
            if with_dynasty:
                ruler["group"] = {"id": "dynasty", "name": "Dynasty"}
            coins = [
                normalise_coin({"id": value, "ruler": [ruler, ruler]})
                for value in (1, 2)
            ]
            snapshot = deepcopy(coins)
            driver = FakeDriver()
            self.assertEqual(import_coins(driver, coins, "neo4j", batch_size=1), 2)
            self.assertEqual(coins, snapshot)
        self.assertEqual(import_coins(FakeDriver(), [], "neo4j"), 0)


if __name__ == "__main__":
    unittest.main()
