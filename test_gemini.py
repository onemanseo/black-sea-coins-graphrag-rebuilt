import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from gemini_service import (
    CLIENT_CALL_TIMEOUT_SECONDS,
    CLIENT_HTTP_TIMEOUT_MS,
    answer_from_evidence,
    create_client,
    plan_question,
)


class FakeInteractions:
    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(output_text=self.outputs.pop(0))


class GeminiServiceTests(unittest.TestCase):
    def test_client_configures_a_bounded_http_timeout(self):
        with patch("google.genai.Client") as client_constructor:
            create_client("unit-test-key")
        options = client_constructor.call_args.kwargs["http_options"]
        self.assertEqual(options.timeout, CLIENT_HTTP_TIMEOUT_MS)
        self.assertEqual(options.retry_options.attempts, 1)
        self.assertEqual(CLIENT_HTTP_TIMEOUT_MS, 60_000)
        self.assertEqual(CLIENT_CALL_TIMEOUT_SECONDS, 60)

    def test_planner_requests_structured_json_and_returns_validated_plan(self):
        payload = {"browse_all": False, "groups": [{"logic": "all", "filters": [
            {"field": "issuer", "operator": "contains", "value": "Olbia"},
        ]}]}
        api = FakeInteractions([json.dumps(payload)])
        result = plan_question(SimpleNamespace(interactions=api), "gemini-3.8-flash", "coins from Olbia")
        self.assertEqual(result["groups"][0]["filters"][0]["value"], "Olbia")
        self.assertFalse(api.calls[0]["store"])
        self.assertEqual(api.calls[0]["response_format"]["mime_type"], "application/json")
        self.assertEqual(api.calls[0]["timeout"], CLIENT_CALL_TIMEOUT_SECONDS)

    def test_answer_is_grounded_in_supplied_rows_and_no_result_is_local(self):
        api = FakeInteractions(["One record matches: N#99."])
        rows = [{"id": 99, "title": "Bronze coin", "url": "https://en.numista.com/99"}]
        answer = answer_from_evidence(SimpleNamespace(interactions=api), "gemini-3.8-flash", "show the coin", rows)
        self.assertIn("N#99", answer)
        self.assertIn('"id": 99', api.calls[0]["input"])
        self.assertEqual(api.calls[0]["timeout"], CLIENT_CALL_TIMEOUT_SECONDS)
        self.assertEqual(answer_from_evidence(None, "model", "q", []), "No matching catalogue records were found.")


if __name__ == "__main__":
    unittest.main()
