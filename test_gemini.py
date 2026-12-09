import json
import unittest
from io import BytesIO
from types import SimpleNamespace
from urllib.error import HTTPError
from email.message import Message
from unittest.mock import patch

from gemini_service import (
    AllModelsRateLimited,
    CLIENT_CALL_TIMEOUT_SECONDS,
    CLIENT_HTTP_TIMEOUT_MS,
    PlannerProvider,
    ProviderRateLimitError,
    answer_from_evidence,
    clear_rate_limit_state,
    create_client,
    plan_question,
    plan_question_openrouter,
    plan_question_with_fallback,
)


class FakeInteractions:
    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(output_text=self.outputs.pop(0))


class GeminiServiceTests(unittest.TestCase):
    def setUp(self):
        clear_rate_limit_state()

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

    def test_gemini_429_is_normalized_and_uses_provider_retry_window(self):
        class GeminiRateLimitError(Exception):
            status_code = 429

        class LimitedInteractions:
            def create(self, **kwargs):
                raise GeminiRateLimitError("Rate limit exceeded; retry in 14h59m9s")

        with self.assertRaises(ProviderRateLimitError) as caught:
            plan_question(SimpleNamespace(interactions=LimitedInteractions()), "gemini-3.8-flash", "coins")
        self.assertEqual(caught.exception.provider, "Gemini")
        self.assertGreater(caught.exception.retry_after_seconds, 14 * 3600)
        self.assertLessEqual(caught.exception.retry_after_seconds, 24 * 3600)

    def test_answer_is_grounded_in_supplied_rows_and_no_result_is_local(self):
        api = FakeInteractions([])
        rows = [{"id": 99, "title": "Bronze coin", "url": "https://en.numista.com/99"}]
        answer = answer_from_evidence(SimpleNamespace(interactions=api), "gemini-3.8-flash", "show the coin", rows)
        self.assertIn("1 matching coin record", answer)
        self.assertEqual(api.calls, [])
        self.assertEqual(answer_from_evidence(None, "model", "q", []), "No matching catalogue records were found.")

    def test_rate_limit_falls_through_to_next_configured_model(self):
        plan = {"browse_all": False, "groups": [{"logic": "all", "filters": [
            {"field": "issuer", "operator": "contains", "value": "Olbia"},
        ]}]}
        calls = []

        def exhausted(question):
            calls.append("primary")
            raise ProviderRateLimitError("Gemini", "gemini-3.8-flash", retry_after_seconds=600)

        def available(question):
            calls.append("fallback")
            return plan

        providers = [
            PlannerProvider("Gemini", "gemini-3.8-flash", exhausted),
            PlannerProvider("Gemini", "gemini-3.5-flash-lite", available),
        ]
        attempts = []
        result, selected = plan_question_with_fallback("coins from Olbia", providers, on_attempt=attempts.append)
        self.assertEqual(result["groups"][0]["filters"][0]["value"], "Olbia")
        self.assertEqual(selected, ("Gemini", "gemini-3.5-flash-lite"))
        self.assertEqual(calls, ["primary", "fallback"])
        self.assertEqual(len(attempts), 3)  # initial status plus two model attempts

    def test_rate_limited_model_is_skipped_during_cooldown(self):
        calls = []
        provider = PlannerProvider(
            "Gemini", "gemini-3.8-flash",
            lambda question: calls.append(question) or (_ for _ in ()).throw(
                ProviderRateLimitError("Gemini", "gemini-3.8-flash", retry_after_seconds=600)
            ),
        )
        backup = PlannerProvider("OpenRouter", "openrouter/free", lambda question: {"browse_all": True, "groups": []})
        first, selected = plan_question_with_fallback("all", [provider, backup])
        second, second_selected = plan_question_with_fallback("all", [provider, backup])
        self.assertTrue(first["browse_all"] and second["browse_all"])
        self.assertEqual(selected, ("OpenRouter", "openrouter/free"))
        self.assertEqual(second_selected, selected)
        self.assertEqual(len(calls), 1)

    def test_all_rate_limited_providers_return_clear_failure(self):
        providers = [PlannerProvider(
            "Gemini", "gemini-3.8-flash",
            lambda question: (_ for _ in ()).throw(ProviderRateLimitError("Gemini", "gemini-3.8-flash")),
        )]
        with self.assertRaises(AllModelsRateLimited):
            plan_question_with_fallback("coins", providers)

    def test_openrouter_request_uses_json_mode_and_validates_plan(self):
        payload = {"choices": [{"message": {"content": json.dumps({"browse_all": True, "groups": []})}}]}
        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return json.dumps(payload).encode()

        captured = {}

        def fake_urlopen(request, timeout):
            captured["request"] = request
            captured["timeout"] = timeout
            return FakeResponse()

        with patch("gemini_service.urlopen", side_effect=fake_urlopen):
            result = plan_question_openrouter("secret-test-key", "openrouter/free", "show coins")
        self.assertTrue(result["browse_all"])
        self.assertEqual(captured["timeout"], CLIENT_CALL_TIMEOUT_SECONDS)
        self.assertIn("/chat/completions", captured["request"].full_url)
        self.assertEqual(captured["request"].get_header("Authorization"), "Bearer secret-test-key")
        self.assertNotIn("secret-test-key", repr(result))

    def test_openrouter_429_becomes_a_provider_rate_limit_with_retry_after(self):
        headers = Message()
        headers["Retry-After"] = "120"
        error = HTTPError(
            "https://openrouter.ai/api/v1/chat/completions",
            429,
            "Too Many Requests",
            headers,
            BytesIO(b"quota exhausted"),
        )
        with patch("gemini_service.urlopen", side_effect=error):
            with self.assertRaises(ProviderRateLimitError) as caught:
                plan_question_openrouter("never-display-this", "openrouter/free", "coins")
        self.assertEqual(caught.exception.provider, "OpenRouter")
        self.assertEqual(caught.exception.retry_after_seconds, 120)
        self.assertNotIn("never-display-this", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
