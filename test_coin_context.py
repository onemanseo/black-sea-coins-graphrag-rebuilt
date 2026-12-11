"""Card context aggregation must not discard distinct values from later rows."""

import unittest

from graphrag import collect_coins


class CoinContextTests(unittest.TestCase):
    def test_repeated_nan_values_do_not_create_duplicate_display_entries(self):
        import math

        rows = [
            {"coin": {"id": 1, "title": "Fixture"}, "number": float("nan")}
            for _ in range(3)
        ]
        value = collect_coins(rows)[0]["context"]["number"]
        self.assertIsInstance(value, float)
        self.assertTrue(math.isnan(value))

    def test_binary_context_values_are_retained_without_hash_errors(self):
        rows = [
            {"coin": {"id": 1, "title": "Fixture"}, "binary": value}
            for value in (
                bytearray(b"one"),
                bytearray(b"two"),
                bytearray(b"one"),
                b"one",
            )
        ]
        try:
            context = collect_coins(rows)[0]["context"]["binary"]
        except TypeError:
            self.fail("Valid binary context must not fail aggregation")
        self.assertEqual(context, [bytearray(b"one"), bytearray(b"two"), b"one"])
        self.assertEqual(
            [type(value) for value in context], [bytearray, bytearray, bytes]
        )

    def test_equal_looking_values_of_different_types_are_retained(self):
        cases = [
            (False, 0, 0.0),
            ({"value": False}, {"value": 0}, {"value": 0.0}),
            ([False], [0], [0.0]),
        ]
        for values in cases:
            with self.subTest(value_type=type(values[0]).__name__):
                rows = [
                    {"coin": {"id": 1, "title": "Fixture"}, "value": value}
                    for value in values
                ]
                merged = collect_coins(rows)[0]["context"]["value"]
                self.assertIsInstance(merged, list)
                self.assertEqual(len(merged), 3)
                if isinstance(values[0], dict):
                    types = [type(value["value"]) for value in merged]
                else:
                    types = [type(value) for value in merged]
                self.assertEqual(types, [bool, int, float])

    def test_distinct_rulers_from_repeated_coin_rows_are_retained(self):
        coin = {"id": 1, "title": "Fixture"}
        cards = collect_coins(
            [
                {"coin": coin, "rulers": ["Ruler A"]},
                {"coin": coin, "rulers": ["Ruler B"]},
                {"coin": coin, "rulers": ["Ruler A"]},
            ]
        )
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0]["context"]["rulers"], ["Ruler A", "Ruler B"])

    def test_scalars_and_overlapping_lists_form_first_seen_unique_values(self):
        rows = [
            {"coin": {"id": 1, "title": "Fixture"}, "rulers": value}
            for value in ("A", ["A", "B", "B"], ["B", "C"], "D", "A")
        ]
        self.assertEqual(
            collect_coins(rows)[0]["context"]["rulers"], ["A", "B", "C", "D"]
        )
        single = collect_coins(
            [{"coin": {"id": 1, "title": "Fixture"}, "issuer": "Tyra"}]
        )
        self.assertEqual(single[0]["context"]["issuer"], "Tyra")

    def test_nested_records_remain_whole_and_dictionary_order_is_not_identity(self):
        first = {"ruler": "A", "refs": ["X", "Y"]}
        second = {"ruler": "B", "refs": ["Z"]}
        reordered = {"refs": ["X", "Y"], "ruler": "A"}
        rows = [
            {"coin": {"id": 1, "title": "Fixture"}, "record": value}
            for value in (first, second, reordered)
        ]
        self.assertEqual(collect_coins(rows)[0]["context"]["record"], [first, second])
        nested = [
            {"coin": {"id": 1, "title": "Fixture"}, "groups": value}
            for value in ([["A", "B"]], [["B", "A"]], [["A", "B"]])
        ]
        self.assertEqual(
            collect_coins(nested)[0]["context"]["groups"], [["A", "B"], ["B", "A"]]
        )

    def test_empty_columns_do_not_erase_existing_context_or_false_and_zero(self):
        rows = [
            {"coin": {"id": 1, "title": "Fixture"}, "metadata": value}
            for value in ("A", None, [], "")
        ]
        self.assertEqual(collect_coins(rows)[0]["context"]["metadata"], "A")
        empty = collect_coins(
            [
                {
                    "coin": {"id": 1, "title": "Fixture"},
                    "none": None,
                    "list": [],
                    "text": "",
                    "zero": 0,
                    "flag": False,
                    "mapping": {},
                }
            ]
        )[0]["context"]
        self.assertEqual(empty, {"zero": 0, "flag": False, "mapping": {}})
        self.assertIs(type(empty["zero"]), int)
        self.assertIs(type(empty["flag"]), bool)

    def test_coins_aliases_and_first_projection_keep_existing_identity_policy(self):
        first = {"id": 2, "title": "First projection", "weight": 5}
        second = {"id": 1, "title": "Other coin"}
        rows = [
            {"left": first, "right": second, "ruler": "A"},
            {
                "alias": {"id": 2, "title": "Later projection", "weight": 6},
                "ruler": "B",
            },
        ]
        cards = collect_coins(rows)
        self.assertEqual([card["id"] for card in cards], [2, 1])
        self.assertEqual(cards[0]["title"], "First projection")
        self.assertEqual(cards[0]["weight"], 5)
        self.assertEqual(cards[0]["context"], {"ruler": ["A", "B"]})
        self.assertEqual(cards[1]["context"], {"ruler": "A"})
        self.assertEqual(collect_coins([{"count": 3}]), [])
        self.assertEqual(collect_coins([]), [])

    def test_aggregation_does_not_mutate_raw_rows_or_reserve_state_across_calls(self):
        import copy

        rows = [
            {
                "coin": {"id": 1, "title": "Fixture"},
                "rulers": ["A"],
                "record": {"a": [1, 2]},
            },
            {
                "coin": {"id": 1, "title": "Fixture"},
                "rulers": ["B"],
                "record": {"a": [2, 3]},
            },
        ]
        before = copy.deepcopy(rows)
        first = collect_coins(rows)
        self.assertEqual(rows, before)
        self.assertEqual(collect_coins(rows), first)
        fresh = collect_coins(
            [{"coin": {"id": 1, "title": "Fixture"}, "rulers": ["C"]}]
        )
        self.assertEqual(fresh[0]["context"]["rulers"], ["C"])
        self.assertEqual(first[0]["context"]["rulers"], ["A", "B"])

    def test_large_distinct_lists_are_not_truncated(self):
        rows = [
            {
                "coin": {"id": 1, "title": "Fixture"},
                "references": [str(n) for n in range(start, start + 1000)],
            }
            for start in range(0, 5000, 1000)
        ]
        merged = collect_coins(rows)[0]["context"]["references"]
        self.assertEqual(merged, [str(n) for n in range(5000)])
        self.assertTrue(all(len(row["references"]) == 1000 for row in rows))

    def test_seeded_nested_values_match_a_separate_equality_oracle(self):
        import copy
        import random

        rng = random.Random(384)  # noqa: S311 - deterministic nonsecurity fixtures
        choices = [
            False,
            0,
            0.0,
            True,
            1,
            1.0,
            "A",
            "B",
            {"a": False},
            {"a": 0},
            [False],
            [0],
            {"a": [1, 2]},
        ]

        def equal(a, b):
            if type(a) is not type(b):
                return False
            if isinstance(a, dict):
                return a.keys() == b.keys() and all(equal(a[k], b[k]) for k in a)
            if isinstance(a, list):
                return len(a) == len(b) and all(
                    equal(x, y) for x, y in zip(a, b, strict=True)
                )
            return a == b

        for _ in range(100):
            values = [copy.deepcopy(rng.choice(choices)) for _ in range(20)]
            expected = []
            for value in values:
                for item in value if isinstance(value, list) else [value]:
                    if not any(equal(item, seen) for seen in expected):
                        expected.append(item)
            rows = [
                {"coin": {"id": 1, "title": "Fixture"}, "value": value}
                for value in values
            ]
            actual = collect_coins(rows)[0]["context"]["value"]
            self.assertTrue(equal(actual, expected))

    def engine(self, rows, fail_answer=False):
        from unittest.mock import Mock

        from graphrag import GraphRAG

        engine = GraphRAG(None, None, openrouter_key="fake-test-key")
        engine._vocab = {}
        engine.read = Mock(return_value=rows)
        prompts = []

        def provider(prompt, system, model=None):
            prompts.append((prompt, system))
            if system is None:
                return "RETURN 1 AS n", "fixture-model"
            if fail_answer:
                raise RuntimeError("Fixture summary unavailable")
            return "Grounded fixture answer", "fixture-model"

        engine._openrouter_call = provider
        return engine, prompts

    def test_public_ask_preserves_raw_row_associations_for_grounded_answer(self):
        import copy
        import json

        rows = [
            {"coin": {"id": 1, "title": "Fixture"}, "ruler": "A", "ref": "X"},
            {"coin": {"id": 1, "title": "Fixture"}, "ruler": "B", "ref": "Y"},
        ]
        before = copy.deepcopy(rows)
        engine, prompts = self.engine(rows)
        result = engine.ask("fixture")
        self.assertIsNone(result.error)
        self.assertIsNone(result.answer_error)
        self.assertEqual(
            result.coins[0]["context"], {"ruler": ["A", "B"], "ref": ["X", "Y"]}
        )
        self.assertEqual(rows, before)
        self.assertIs(result.rows, rows)
        self.assertIn(json.dumps(before, ensure_ascii=False), prompts[1][0])

    def test_public_ask_keeps_merged_cards_when_summary_fails(self):
        rows = [
            {"coin": {"id": 1, "title": "Fixture"}, "rulers": ["A"]},
            {"coin": {"id": 1, "title": "Fixture"}, "rulers": ["B"]},
        ]
        engine, _ = self.engine(rows, fail_answer=True)
        result = engine.ask("fixture")
        self.assertIsNone(result.error)
        self.assertEqual(result.answer_error, "Fixture summary unavailable")
        self.assertEqual(result.coins[0]["context"]["rulers"], ["A", "B"])
        self.assertEqual(result.rows, rows)

    def test_streamlit_form_renders_both_context_values_on_one_card(self):
        from pathlib import Path
        from unittest.mock import Mock, patch

        import streamlit as st
        from streamlit.testing.v1 import AppTest

        st.cache_resource.clear()
        st.cache_data.clear()
        self.addCleanup(st.cache_resource.clear)
        self.addCleanup(st.cache_data.clear)
        rows = [
            {"coin": {"id": 1, "title": "Unique fixture card"}, "rulers": ["Ruler A"]},
            {"coin": {"id": 1, "title": "Unique fixture card"}, "rulers": ["Ruler B"]},
        ]
        engine, _ = self.engine(rows)
        engine.stats = Mock(return_value=None)
        view = AppTest.from_file(str(Path(__file__).with_name("app.py")))
        view.secrets.update(
            {
                "NEO4J_URI": "bolt://unused",
                "NEO4J_PASSWORD": "fixture-only",
                "OPENROUTER_API_KEY": "fixture-only",
                "GEMINI_API_KEY": "",
            }
        )
        with (
            patch("neo4j.GraphDatabase.driver", return_value=Mock()),
            patch("graphrag.GraphRAG", return_value=engine),
        ):
            view.run()
            view.text_input[0].set_value("fixture")
            next(
                button for button in view.button if button.label == "Search the graph"
            ).click().run()
        self.assertEqual(len(view.exception), 0)
        self.assertEqual(len(view.error), 0)
        captions = "\n".join(caption.value for caption in view.caption)
        self.assertIn("Ruler A, Ruler B", captions)
        self.assertEqual(
            sum("**Unique fixture card**" == mark.value for mark in view.markdown), 1
        )
        engine.read.assert_called_once()


if __name__ == "__main__":
    unittest.main()
