"""Opt-in lettering persistence/search QA on disposable loopback Neo4j."""

import os
import unittest
import uuid

from neo4j import GraphDatabase

from graph_store import import_coins, normalise_coin


@unittest.skipUnless(
    os.environ.get("NEO4J_TEST_URI"), "disposable Neo4j not configured"
)
class LiveLetteringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        uri = os.environ["NEO4J_TEST_URI"]
        if uri != "bolt://127.0.0.1:17687":
            raise RuntimeError(
                "Lettering QA requires its fixed disposable loopback endpoint."
            )
        cls.driver = GraphDatabase.driver(
            uri,
            auth=None,
            connection_timeout=5,
            connection_acquisition_timeout=5,
            max_transaction_retry_time=0,
        )
        try:
            cls.driver.verify_connectivity()
        except Exception:
            cls.driver.close()
            raise

    @classmethod
    def tearDownClass(cls):
        cls.driver.close()

    def setUp(self):
        self.identifier = int(uuid.uuid4().hex[:12], 16)

    def tearDown(self):
        self.query("MATCH (c:Coin {id: $id}) DETACH DELETE c", id=self.identifier)

    def query(self, text, **params):
        records, _, _ = self.driver.execute_query(
            text, parameters_=params, database_="neo4j"
        )
        return [r.data() for r in records]

    def coin(self, obverse="ΙΟΥΛΙΑ\nΔΟΜΝΑ", reverse="ΤΥΡΑΝΩΝ"):
        return normalise_coin(
            {
                "id": self.identifier,
                "title": "Lettering fixture",
                "obverse": {"description": "Head", "lettering": obverse},
                "reverse": {"description": "Deer", "lettering": reverse},
            }
        )

    def stored(self):
        return self.query(
            "MATCH (c:Coin {id: $id}) RETURN c.obverse_lettering AS obverse, "
            "c.reverse_lettering AS reverse,c.search_text AS search",
            id=self.identifier,
        )[0]

    def test_import_persists_both_lettering_properties(self):
        coin = self.coin()
        self.assertEqual(import_coins(self.driver, [coin], "neo4j"), 1)
        actual = self.stored()
        self.assertEqual(actual["obverse"], "ΙΟΥΛΙΑ\nΔΟΜΝΑ")
        self.assertEqual(actual["reverse"], "ΤΥΡΑΝΩΝ")
        self.assertIn("ΤΥΡΑΝΩΝ", actual["search"])

    def test_reimport_replaces_then_clears_lettering_and_search_terms(self):
        for obverse, reverse in [("ΑΡΧΑΙΑ", "ΠΑΛΑΙΑ"), ("ΝΕΑ", "ΛΕΞΗ"), (None, None)]:
            coin = self.coin(obverse, reverse)
            self.assertEqual(import_coins(self.driver, [coin], "neo4j"), 1)
            actual = self.stored()
            self.assertEqual(actual["obverse"], coin["obverse_lettering"])
            self.assertEqual(actual["reverse"], coin["reverse_lettering"])
            self.assertEqual(actual["search"], coin["search_text"])
        final = self.stored()
        for removed in ("ΑΡΧΑΙΑ", "ΠΑΛΑΙΑ", "ΝΕΑ", "ΛΕΞΗ"):
            self.assertNotIn(removed, final["search"])

    def test_lettering_only_terms_are_searchable_through_the_real_read_path(self):
        from graphrag import GraphRAG

        import_coins(self.driver, [self.coin("ΝΙΚΗ", "SPQR")], "neo4j")
        engine = GraphRAG(self.driver, None, database="neo4j")
        for field in ("obverse_lettering", "search_text"):
            # Field names are this fixed test tuple; values remain parameters.
            query = (
                "MATCH (c:Coin {id: $id}) WHERE toLower(c."
                + field
                + ") CONTAINS toLower($needle) "
                "RETURN c.id AS id"
            )
            self.assertEqual(
                engine.read(query, id=self.identifier, needle="νικη"),
                [{"id": self.identifier}],
            )
        self.assertEqual(
            engine.read(
                "MATCH (c:Coin {id: $id}) WHERE c.reverse_lettering CONTAINS $needle "
                "RETURN c.id AS id",
                id=self.identifier,
                needle="SPQR",
            ),
            [{"id": self.identifier}],
        )

    def test_complete_ask_passes_lettering_to_the_grounded_answer(self):
        from graphrag import GraphRAG

        coin = self.coin()
        import_coins(self.driver, [coin], "neo4j")
        engine = GraphRAG(
            self.driver, None, database="neo4j", openrouter_key="fake-test-key"
        )
        engine._vocab = {}
        prompts = []

        def provider(prompt, system, model=None):
            prompts.append((prompt, system))
            if system is None:
                return (
                    f"MATCH (c:Coin {{id: {self.identifier}}}) "
                    "RETURN c{.id,.title,.obverse_lettering,.reverse_lettering} AS coin",
                    "fixture-model",
                )
            return "Grounded fixture answer", "fixture-model"

        engine._openrouter_call = provider
        result = engine.ask("Read the inscription")
        self.assertIsNone(result.error)
        self.assertIsNone(result.answer_error)
        self.assertEqual(result.answer, "Grounded fixture answer")
        self.assertEqual(
            result.coins[0]["obverse_lettering"], coin["obverse_lettering"]
        )
        self.assertEqual(
            result.coins[0]["reverse_lettering"], coin["reverse_lettering"]
        )
        self.assertEqual(len(prompts), 2)
        self.assertIn("ΙΟΥΛΙΑ\\nΔΟΜΝΑ", prompts[1][0])
        self.assertIn("ΤΥΡΑΝΩΝ", prompts[1][0])

    def test_literal_unicode_and_query_looking_inscriptions_are_safe_parameters(self):
        value = "Α\u0301Ω 🪙 ' ` \\u0391 // DELETE n\nSPQR"
        import_coins(self.driver, [self.coin(value, value)], "neo4j")
        actual = self.stored()
        self.assertEqual(actual["obverse"], value)
        self.assertEqual(actual["reverse"], value)
        self.assertEqual(
            self.query(
                "MATCH (c:Coin {id: $id}) WHERE c.obverse_lettering=$value "
                "RETURN count(c) AS n",
                id=self.identifier,
                value=value,
            ),
            [{"n": 1}],
        )

    def test_failure_after_writing_lettering_rolls_back_old_properties(self):
        from graph_store import _write_batch

        import_coins(self.driver, [self.coin()], "neo4j")
        before = self.stored()
        with self.driver.session(database="neo4j") as session:
            with self.assertRaisesRegex(RuntimeError, "abort lettering fixture"):
                with session.begin_transaction() as tx:
                    self.assertEqual(_write_batch(tx, [self.coin("ΝΕΑ", "NEW")]), 1)
                    changed = tx.run(
                        "MATCH (c:Coin {id: $id}) RETURN c.obverse_lettering AS value",
                        id=self.identifier,
                    ).single()["value"]
                    self.assertEqual(changed, "ΝΕΑ")
                    raise RuntimeError("abort lettering fixture")
        self.assertEqual(self.stored(), before)

    def test_large_lettering_still_obeys_retrieval_result_budgets(self):
        from graphrag import GraphRAG, QueryBudgetExceeded

        import_coins(self.driver, [self.coin("🪙" * 70000, "")], "neo4j")
        engine = GraphRAG(self.driver, None, database="neo4j")
        with self.assertRaises(QueryBudgetExceeded):
            engine.read(
                "MATCH (c:Coin {id: $id}) RETURN c{.id,.obverse_lettering} AS coin",
                id=self.identifier,
            )
        self.assertEqual(engine.read("RETURN 1 AS n"), [{"n": 1}])

    def test_json_cli_import_replaces_and_clears_lettering(self):
        import contextlib
        import io
        import json
        import tempfile
        from pathlib import Path
        from types import SimpleNamespace
        from unittest.mock import Mock, patch

        import ingest

        settings = SimpleNamespace(
            graph_ready=True,
            neo4j_uri="bolt://127.0.0.1:17687",
            neo4j_username="fixture",
            neo4j_password=str(self.identifier),
            neo4j_database="neo4j",
        )
        created = []

        def driver_factory(*_):
            driver = GraphDatabase.driver(settings.neo4j_uri, auth=None)
            close = driver.close
            self.addCleanup(close)
            driver.close = Mock(wraps=close)
            created.append(driver)
            return driver

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "lettering.json"
            with (
                patch("ingest.load_settings", return_value=settings),
                patch("ingest.create_driver", side_effect=driver_factory),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                for obverse, reverse in [
                    ("OLD", "ΠΑΛΑΙΟ"),
                    ("NEW", "ΝΕΟ"),
                    (None, None),
                ]:
                    raw = {
                        "id": self.identifier,
                        "title": "CLI fixture",
                        "obverse": {"lettering": obverse},
                        "reverse": {"lettering": reverse},
                    }
                    path.write_text(
                        json.dumps([raw], ensure_ascii=False), encoding="utf-8"
                    )
                    self.assertEqual(
                        ingest.main([str(path), "--confirm-private-personal-use"]), 0
                    )
                    expected = normalise_coin(raw)
                    actual = self.stored()
                    self.assertEqual(actual["obverse"], expected["obverse_lettering"])
                    self.assertEqual(actual["reverse"], expected["reverse_lettering"])
                    self.assertEqual(actual["search"], expected["search_text"])
        self.assertEqual(len(created), 3)
        for driver in created:
            driver.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
