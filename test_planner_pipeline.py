import json
import unittest
from types import SimpleNamespace

from planner_pipeline import run_graph_search
from gemini_service import PlannerProvider, ProviderRateLimitError


class FakeInteractions:
    def __init__(self):
        plan = {"browse_all": False, "groups": [{"logic": "all", "filters": [
            {"field": "issuer", "operator": "contains", "value": "Olbia"},
        ]}]}
        self.outputs = [json.dumps(plan)]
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
    def test_end_to_end_uses_one_model_call_then_queries_graph(self):
        client = SimpleNamespace(interactions=FakeInteractions())
        steps = []
        result = run_graph_search(
            "coins of Olbia", client, FakeDriver(), "test-model", "neo4j", on_step=steps.append
        )
        self.assertEqual(len(result["results"]), 1)
        self.assertEqual(result["results"][0]["id"], 99)
        self.assertIn("1 matching coin record", result["answer"])
        self.assertIn("MATCH (c:Coin)", result["query"])
        self.assertEqual(result["parameters"]["p0"], "Olbia")
        self.assertEqual(len(client.interactions.calls), 1)
        self.assertTrue(all(call["store"] is False for call in client.interactions.calls))
        expected_steps = (
            "1/3 · Translating the question into a structured search plan",
            "1/3 · Trying Gemini/test-model for the structured search plan",
            "1/3 · Search plan validated by Gemini/test-model (1 validated filter(s)); compiling read-only Cypher",
            "2/3 · Running the parameterized, read-only query in Neo4j",
            "2/3 · Neo4j returned 1 record(s)",
            "3/3 · Preparing the result summary without another model call",
            "3/3 · Result summary ready",
        )
        self.assertEqual(len(steps), len(expected_steps))
        for step, expected in zip(steps, expected_steps):
            self.assertTrue(step.startswith(expected), step)
        self.assertGreaterEqual(result["duration_seconds"], 0)
        self.assertEqual(result["provider_used"], "Gemini")
        self.assertEqual(result["model_used"], "test-model")

    def test_rate_limit_fallback_provider_is_reported_in_result(self):
        plan = {"browse_all": False, "groups": [{"logic": "all", "filters": [
            {"field": "issuer", "operator": "contains", "value": "Olbia"},
        ]}]}

        def limited(question):
            raise ProviderRateLimitError("Gemini", "primary", retry_after_seconds=1)

        providers = [
            PlannerProvider("Gemini", "primary", limited),
            PlannerProvider("OpenRouter", "openrouter/free", lambda question: plan),
        ]
        result = run_graph_search(
            "coins of Olbia", None, FakeDriver(), "primary", "neo4j", planner_providers=providers
        )
        self.assertEqual(result["provider_used"], "OpenRouter")
        self.assertEqual(result["model_used"], "openrouter/free")
        self.assertEqual(result["fallback_count"], 1)


if __name__ == "__main__":
    unittest.main()
