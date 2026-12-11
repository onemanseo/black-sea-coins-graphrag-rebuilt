"""Vocabulary recovery using real Neo4j failures and native read budgets."""

import os
import unittest
import uuid
from unittest.mock import Mock, patch

from neo4j import GraphDatabase

from graphrag import VOCAB_QUERIES, GraphRAG


@unittest.skipUnless(
    os.environ.get("NEO4J_TEST_URI"), "disposable Neo4j not configured"
)
class LiveVocabularyCacheTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        uri = os.environ["NEO4J_TEST_URI"]
        if uri != "bolt://127.0.0.1:17687":
            raise RuntimeError(
                "Vocabulary QA requires its fixed disposable loopback endpoint."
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

    def query(self, text, **params):
        records, _, _ = self.driver.execute_query(
            text, parameters_=params, database_="neo4j"
        )
        return [record.data() for record in records]

    def setUp(self):
        self.run_id = uuid.uuid4().hex
        self.identifier = int(self.run_id[:12], 16)
        self.addCleanup(
            self.query,
            "MATCH (n:VocabularyQA {run:$run}) DETACH DELETE n",
            run=self.run_id,
        )
        self.query(
            "CREATE (:Coin:VocabularyQA {id:$id,title:'Vocabulary fixture',name:'Initial',run:$run})",
            id=self.identifier,
            run=self.run_id,
        )
        # The interpolated fixture id is generated above, never user input.
        self.good_query = (
            f"MATCH (n:VocabularyQA {{id:{self.identifier}}}) RETURN n.name AS v"
        )
        self.queries = {name: self.good_query for name in VOCAB_QUERIES}
        self.engine = GraphRAG(self.driver, None, database="neo4j")

    def test_real_query_failure_remains_retryable_after_repair(self):
        bad = dict(self.queries)
        bad[next(iter(bad))] = "RETURN undefined_fixture_variable AS v"
        with patch("graphrag.VOCAB_QUERIES", bad):
            partial = self.engine.vocabulary()
        self.assertEqual(len(partial), len(self.queries) - 1)
        self.assertIsNone(self.engine._vocab)
        self.assertEqual(self.engine.read("RETURN 1 AS n"), [{"n": 1}])
        with patch("graphrag.VOCAB_QUERIES", self.queries):
            complete = self.engine.vocabulary()
            self.assertEqual(complete, {name: ["Initial"] for name in self.queries})
            self.assertIs(self.engine.vocabulary(), complete)

    def test_real_budget_failure_does_not_cache_empty_vocabulary(self):
        self.query(
            "MATCH (n:VocabularyQA {run:$run}) SET n.name=$value",
            run=self.run_id,
            value="x" * 270000,
        )
        with patch("graphrag.VOCAB_QUERIES", self.queries):
            self.assertEqual(self.engine.vocabulary(), {})
            self.assertIsNone(self.engine._vocab)
            self.query(
                "MATCH (n:VocabularyQA {run:$run}) SET n.name='Recovered'",
                run=self.run_id,
            )
            self.assertEqual(
                self.engine.vocabulary(), {name: ["Recovered"] for name in self.queries}
            )
        self.assertEqual(self.engine.read("RETURN 1 AS n"), [{"n": 1}])

    def test_complete_search_recovers_metadata_on_the_same_cached_engine(self):
        engine = GraphRAG(
            self.driver, None, database="neo4j", openrouter_key="fixture-only"
        )
        engine.read = Mock(wraps=engine.read)
        prompts = []

        def provider(prompt, system, model=None):
            prompts.append((prompt, system))
            if system is None:
                return (
                    f"MATCH (c:Coin {{id:{self.identifier}}}) RETURN c{{.id,.title}} AS coin",
                    "fixture-model",
                )
            return "Fixture grounded answer", "fixture-model"

        engine._openrouter_call = provider
        bad = dict(self.queries)
        bad[next(iter(bad))] = "RETURN undefined_fixture_variable AS v"
        with patch("graphrag.VOCAB_QUERIES", bad):
            first = engine.ask("fixture")
        self.assertIsNone(first.error)
        self.assertIsNone(first.answer_error)
        self.assertEqual(first.coins[0]["id"], self.identifier)
        self.assertIsNone(engine._vocab)
        self.query(
            "MATCH (n:VocabularyQA {run:$run}) SET n.name='Recovered'", run=self.run_id
        )
        with patch("graphrag.VOCAB_QUERIES", self.queries):
            second = engine.ask("fixture")
            third = engine.ask("fixture")
        self.assertIsNone(second.error)
        self.assertIsNone(third.error)
        self.assertIn("Recovered", prompts[2][0])
        metadata_calls = [
            call for call in engine.read.call_args_list if "_row_limit" in call.kwargs
        ]
        self.assertEqual(len(metadata_calls), 2 * len(self.queries))
        self.assertEqual(engine._vocab, {name: ["Recovered"] for name in self.queries})


if __name__ == "__main__":
    unittest.main()
