"""Opt-in context aggregation QA on disposable loopback Neo4j only."""

import json
import os
import unittest
import uuid

from neo4j import GraphDatabase

from graphrag import GraphRAG, collect_coins


@unittest.skipUnless(
    os.environ.get("NEO4J_TEST_URI"), "disposable Neo4j not configured"
)
class LiveCoinContextTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        uri = os.environ["NEO4J_TEST_URI"]
        if uri != "bolt://127.0.0.1:17687":
            raise RuntimeError(
                "Context QA requires its fixed disposable loopback endpoint."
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
            "MATCH (n:CoinContextQA {run: $run}) DETACH DELETE n",
            run=self.run_id,
        )
        self.query(
            "CREATE (c:Coin:CoinContextQA {id:$id,title:'Context fixture',run:$run}) "
            "FOREACH (entry IN [{name:'A',ref:'X'},{name:'B',ref:'Y'}] | "
            "CREATE (c)-[:CONTEXT_QA]->(:CoinContextQA "
            "{name:entry.name,ref:entry.ref,run:$run}))",
            id=self.identifier,
            run=self.run_id,
        )
        self.engine = GraphRAG(self.driver, None, database="neo4j")

    def rows_query(self):
        return (
            "MATCH (c:Coin {id:$id})-[:CONTEXT_QA]->(r) "
            "RETURN c{.id,.title} AS coin,r.name AS ruler,r.ref AS reference "
            "ORDER BY ruler"
        )

    def test_real_relationship_rows_retain_both_rulers_and_references(self):
        rows = self.engine.read(self.rows_query(), id=self.identifier)
        before = json.dumps(rows)
        cards = collect_coins(rows)
        self.assertEqual(len(cards), 1)
        self.assertEqual(
            cards[0]["context"], {"ruler": ["A", "B"], "reference": ["X", "Y"]}
        )
        self.assertEqual(json.dumps(rows), before)

    def test_complete_ask_passes_original_associations_to_grounded_answer(self):
        engine = GraphRAG(
            self.driver, None, database="neo4j", openrouter_key="fixture-only"
        )
        engine._vocab = {}
        prompts = []

        def provider(prompt, system, model=None):
            prompts.append(prompt)
            if system is None:
                return self.rows_query().replace(
                    "$id", str(self.identifier)
                ), "fixture-model"
            return "Grounded fixture answer", "fixture-model"

        engine._openrouter_call = provider
        result = engine.ask("fixture")
        self.assertIsNone(result.error)
        self.assertIsNone(result.answer_error)
        self.assertEqual(result.coins[0]["context"]["ruler"], ["A", "B"])
        self.assertEqual(
            [(row["ruler"], row["reference"]) for row in result.rows],
            [("A", "X"), ("B", "Y")],
        )
        self.assertIn(json.dumps(result.rows, ensure_ascii=False), prompts[1])

    def test_sdk_hydrated_nested_temporal_spatial_and_binary_context(self):
        rows = self.engine.read(
            "MATCH (c:Coin {id:$id}) UNWIND [0,1,0] AS n "
            "RETURN c{.id,.title} AS coin, "
            "datetime('2026-01-01T10:00:00Z')+duration({hours:n}) AS event, "
            "duration({days:n+1}) AS duration,point({x:n,y:2}) AS location, "
            "CASE WHEN n=0 THEN $first ELSE $second END AS binary, "
            "{name:toString(n),references:[toString(n)]} AS metadata",
            id=self.identifier,
            first=bytearray(b"one"),
            second=bytearray(b"two"),
        )
        context = collect_coins(rows)[0]["context"]
        for field in ("event", "duration", "location", "binary", "metadata"):
            with self.subTest(field=field):
                self.assertEqual(context[field], [rows[0][field], rows[1][field]])
                self.assertEqual(
                    [type(v) for v in context[field]],
                    [type(rows[0][field]), type(rows[1][field])],
                )

    def test_union_is_bounded_by_retrieved_values_not_a_new_lossy_card_cap(self):
        rows = self.engine.read(
            "MATCH (c:Coin {id:$id}) UNWIND [0,1] AS batch "
            "RETURN c{.id,.title} AS coin, "
            "[n IN range(batch*1000,batch*1000+999) | toString(n)] AS references "
            "ORDER BY batch",
            id=self.identifier,
        )
        self.assertEqual(
            collect_coins(rows)[0]["context"]["references"],
            [str(n) for n in range(2000)],
        )
        self.assertEqual([len(row["references"]) for row in rows], [1000, 1000])


if __name__ == "__main__":
    unittest.main()
