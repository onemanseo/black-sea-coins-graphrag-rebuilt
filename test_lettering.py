"""Lettering must survive normalization and the import/search contract."""

import unittest

from graph_store import normalise_coin


class LetteringTests(unittest.TestCase):
    def test_prompt_preserves_the_original_script_of_inscriptions(self):
        from graphrag import CYPHER_RULES

        self.assertIn("Lettering is stored in its original script", CYPHER_RULES)
        self.assertIn("do not translate inscriptions", CYPHER_RULES)

    def test_few_shot_coin_projections_include_lettering(self):
        from graphrag import FEW_SHOTS

        for question, query in FEW_SHOTS:
            with self.subTest(question=question):
                projection = query.split("c {", 1)[1].split("} AS coin", 1)[0]
                self.assertIn(".obverse_lettering", projection)
                self.assertIn(".reverse_lettering", projection)

    def test_default_coin_projection_includes_lettering(self):
        from graphrag import CYPHER_RULES

        projection = CYPHER_RULES.split("c {", 1)[1].split("} AS coin", 1)[0]
        self.assertIn(".obverse_lettering", projection)
        self.assertIn(".reverse_lettering", projection)

    def test_lettering_is_retained_and_included_in_search_text(self):
        coin = normalise_coin(
            {
                "id": 42,
                "title": "Fixture",
                "obverse": {"description": "Head", "lettering": "ΙΟΥΛΙΑ\nΔΟΜΝΑ"},
                "reverse": {"description": "Deer", "lettering": "ΤΥΡΑΝΩΝ"},
            }
        )
        self.assertEqual(coin.get("obverse_lettering"), "ΙΟΥΛΙΑ\nΔΟΜΝΑ")
        self.assertEqual(coin.get("reverse_lettering"), "ΤΥΡΑΝΩΝ")
        self.assertIn("ΙΟΥΛΙΑ\nΔΟΜΝΑ", coin["search_text"])
        self.assertIn("ΤΥΡΑΝΩΝ", coin["search_text"])
        self.assertEqual(coin["obverse_description"], "Head")
        self.assertEqual(coin["reverse_description"], "Deer")

    def test_optional_or_malformed_sides_normalize_to_empty_lettering(self):
        for value in (
            None,
            "",
            [],
            17,
            {},
            {"description": "Head"},
            {"lettering": None},
            {"lettering": " \n\t "},
        ):
            with self.subTest(value_type=type(value).__name__):
                coin = normalise_coin({"id": 42, "obverse": value, "reverse": value})
                self.assertEqual(coin["obverse_lettering"], "")
                self.assertEqual(coin["reverse_lettering"], "")

    def test_existing_text_conversion_handles_dictionary_lettering_and_zero_string(
        self,
    ):
        coin = normalise_coin(
            {
                "id": 42,
                "obverse": {"lettering": {"text": "  ΑΒΓ\nΔ  "}},
                "reverse": {"lettering": "0"},
            }
        )
        self.assertEqual(coin["obverse_lettering"], "ΑΒΓ\nΔ")
        self.assertEqual(coin["reverse_lettering"], "0")
        self.assertIn("0", coin["search_text"])

    def test_multiscript_literal_content_and_input_are_preserved(self):
        import copy

        text = "Α\u0301Ω\nSPQR · Кириллица · ' ` \\u0391 // DELETE n 🪙"
        raw = {"id": 42, "obverse": {"lettering": text}, "reverse": {"lettering": text}}
        snapshot = copy.deepcopy(raw)
        coin = normalise_coin(raw)
        self.assertEqual(raw, snapshot)
        self.assertEqual(coin["obverse_lettering"], text)
        self.assertEqual(coin["reverse_lettering"], text)
        self.assertIn(text, coin["search_text"])

    def test_json_loader_and_batched_import_keep_lettering_payloads(self):
        import json
        import tempfile
        from pathlib import Path

        from graph_store import import_coins, load_numista_json
        from test_graph_store import FakeDriver

        rows = [
            {
                "id": i,
                "obverse": {"lettering": f"ΑΒΓ {i}"},
                "reverse": {"lettering": f"SPQR {i}"},
            }
            for i in range(3)
        ]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "fixture.json"
            for wrapper in (rows, {"types": rows}, {"coins": rows}, {"items": rows}):
                path.write_text(
                    json.dumps(wrapper, ensure_ascii=False), encoding="utf-8"
                )
                normalized = load_numista_json(path)
                driver = FakeDriver()
                self.assertEqual(
                    import_coins(driver, normalized, "neo4j", batch_size=2), 3
                )
                delivered = [coin for _, batch in driver.batches for coin in batch]
                self.assertEqual(
                    [coin["obverse_lettering"] for coin in delivered],
                    ["ΑΒΓ 0", "ΑΒΓ 1", "ΑΒΓ 2"],
                )
                self.assertEqual(
                    [coin["reverse_lettering"] for coin in delivered],
                    ["SPQR 0", "SPQR 1", "SPQR 2"],
                )

    def test_seeded_unicode_samples_preserve_internal_characters(self):
        import random

        rng = random.Random(384)  # noqa: S311 - deterministic nonsecurity fixtures
        alphabet = "ΑΒΓΔΩαβγé\u0301SPQR0123·🪙'`\\\n\t "
        for _ in range(100):
            text = "".join(rng.choice(alphabet) for _ in range(rng.randrange(1, 150)))
            coin = normalise_coin(
                {
                    "id": 42,
                    "obverse": {"lettering": text},
                    "reverse": {"lettering": text},
                }
            )
            self.assertEqual(coin["obverse_lettering"], text.strip())
            self.assertEqual(coin["reverse_lettering"], text.strip())
            self.assertIn(text.strip(), coin["search_text"])


if __name__ == "__main__":
    unittest.main()
