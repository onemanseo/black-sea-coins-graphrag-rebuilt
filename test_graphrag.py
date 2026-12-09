import json
import unittest
from types import SimpleNamespace

from graphrag import run_graph_search


class FakeInteractions:
    def __init__(self):
        plan = {"browse_all": False, "groups": [{"logic": "all", "filters": [
            {"field": "issuer", "operator": "contains", "value": "Olbia"},
        ]}]}
        self.outputs = [json.dumps(plan), "Retrieved Numista N#99 from Olbia."]
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(output_text=self.outputs.pop(0))


class FakeTx:
    def run(self, query, **params):
        assert "MATCH (c:Coin)" in query
        assert params["p0"] == "Olbia"
        return SimpleNamespace(data=lambda: [{"id": 99, "title": "Bronze coin", "issuer": "Olbia", "url": "https://en.numista.com/99"}])


class FakeSession:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute_read(self, callback):
        return callback(FakeTx())


class FakeDriver:
    def session(self, database):
        self.database = database
        return FakeSession()


class GraphRAGFlowTests(unittest.TestCase):
    def test_end_to_end_plan_query_retrieval_and_grounded_answer(self):
        client = SimpleNamespace(interactions=FakeInteractions())
        steps = []
        result = run_graph_search(
            "coins of Olbia", client, FakeDriver(), "test-model", "neo4j", on_step=steps.append
        )
        self.assertEqual(len(result["results"]), 1)
        self.assertEqual(result["results"][0]["id"], 99)
        self.assertIn("N#99", result["answer"])
        self.assertIn("MATCH (c:Coin)", result["query"])
        self.assertEqual(result["parameters"]["p0"], "Olbia")
        self.assertEqual(len(client.interactions.calls), 2)
        self.assertTrue(all(call["store"] is False for call in client.interactions.calls))
        expected_steps = (
            "1/3 · Asking Gemini to translate the question into a structured search plan",
            "1/3 · Search plan validated (1 validated filter(s)); compiling read-only Cypher",
            "2/3 · Running the parameterized, read-only query in Neo4j",
            "2/3 · Neo4j returned 1 record(s)",
            "3/3 · Asking Gemini to answer from the retrieved graph records",
            "3/3 · Grounded answer ready",
        )
        self.assertEqual(len(steps), len(expected_steps))
        for step, expected in zip(steps, expected_steps):
            self.assertTrue(step.startswith(expected), step)
        self.assertGreaterEqual(result["duration_seconds"], 0)


if __name__ == "__main__":
    unittest.main()
