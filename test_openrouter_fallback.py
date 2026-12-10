"""Fallback integration tests, with no live graph or model dependency."""
import json
import unittest
import urllib.error
from email.message import Message
from unittest.mock import Mock, patch

from graphrag import GraphRAG, OPENROUTER_MODEL, OpenRouterError, classify_error


class FallbackTests(unittest.TestCase):
    def engine(self, gemini=None, key: str | None = "test-key", model="recursive/flint-v1.1:free"):
        return GraphRAG(Mock(), gemini, openrouter_key=key, openrouter_model=model)

    def test_openrouter_only_generates_cypher_and_grounded_answer(self):
        engine = self.engine()
        replies = [b'{"model":"recursive/flint-v1.1:free","choices":[{"message":{"content":"MATCH (c:Coin) RETURN c LIMIT 1"}}]}',
                   b'{"model":"recursive/flint-v1.1:free","choices":[{"message":{"content":"One coin in the graph."}}]}']
        class Response:
            def __init__(self, data): self.data = data
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self, *args): return self.data
        with patch("urllib.request.urlopen", side_effect=[Response(value) for value in replies]) as request:
            self.assertEqual(engine._generate("Cypher"), "MATCH (c:Coin) RETURN c LIMIT 1")
            self.assertEqual(engine._generate("Answer", "Only graph rows"), "One coin in the graph.")
        self.assertEqual(engine.last_provider, "OpenRouter")
        self.assertEqual(engine.last_model, "recursive/flint-v1.1:free")
        payload = json.loads(request.call_args_list[1].args[0].data)
        self.assertEqual(payload["messages"][0], {"role": "system", "content": "Only graph rows"})
        self.assertEqual(payload["model"], "recursive/flint-v1.1:free")

    def test_supported_nvidia_model_disables_reasoning_in_request(self):
        engine = self.engine(model="nvidia/nemotron-3-ultra-550b-a55b:free")
        self.assertEqual(OPENROUTER_MODEL, "recursive/flint-v1.1:free")
        class Response:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self, *args):
                return b'{"model":"nvidia/nemotron-3-ultra-550b-a55b:free","choices":[{"message":{"content":"MATCH (c:Coin) RETURN c"},"finish_reason":"stop"}]}'
        with patch("urllib.request.urlopen", return_value=Response()) as urlopen:
            self.assertIn("MATCH", engine._generate("coins"))
        payload = json.loads(urlopen.call_args.args[0].data)
        self.assertEqual(payload["model"], "nvidia/nemotron-3-ultra-550b-a55b:free")
        self.assertEqual(payload["reasoning"], {"effort": "none"})

    def test_custom_reasoning_model_does_not_get_unsupported_override(self):
        engine = self.engine(model="recursive/flint-v1.1:free")
        class Response:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self, *args):
                return b'{"model":"recursive/flint-v1.1:free","choices":[{"message":{"content":"MATCH (c:Coin) RETURN c"},"finish_reason":"stop"}]}'
        with patch("urllib.request.urlopen", return_value=Response()) as urlopen:
            engine._generate("coins")
        payload = json.loads(urlopen.call_args.args[0].data)
        self.assertNotIn("reasoning", payload)

    def test_gemini_quota_falls_back_to_free_openrouter(self):
        engine = self.engine(gemini=Mock())
        with patch.object(engine, "_call_with_retry", side_effect=RuntimeError("429 RESOURCE_EXHAUSTED")):
            with patch.object(engine, "_openrouter_call", return_value=("MATCH (c:Coin) RETURN c", "recursive/flint-v1.1:free")) as fallback:
                self.assertIn("MATCH", engine._generate("question"))
        fallback.assert_called_once()
        self.assertEqual(engine.last_provider, "OpenRouter")

    def test_busy_or_timeout_falls_back(self):
        for reason in ("503 UNAVAILABLE", "request timed out", "404 NOT_FOUND model unavailable"):
            with self.subTest(reason=reason):
                engine = self.engine(gemini=Mock())
                with patch.object(engine, "_call_with_retry", side_effect=RuntimeError(reason)):
                    with patch.object(engine, "_openrouter_call", return_value=("ok", "recursive/flint-v1.1:free")):
                        self.assertEqual(engine._generate("question"), "ok")

    def test_bad_key_falls_back_to_free_model(self):
        engine = self.engine(gemini=Mock())
        for reason in ("API_KEY_INVALID", "401 UNAUTHENTICATED. API key not valid.", "PERMISSION_DENIED"):
            with self.subTest(reason=reason):
                with patch.object(engine, "_call_with_retry", side_effect=RuntimeError(reason)):
                    with patch.object(engine, "_openrouter_call", return_value=("MATCH (c:Coin) RETURN c", "recursive/flint-v1.1:free")) as fallback:
                        self.assertIn("MATCH", engine._generate("question"))
                fallback.assert_called_once()
                self.assertEqual(engine.last_provider, "OpenRouter")
                self.assertEqual(engine.last_fallback_reason, "gemini_key")

    def test_bad_key_without_openrouter_is_reported(self):
        engine = self.engine(gemini=Mock(), key=None)
        with patch.object(engine, "_call_with_retry", side_effect=RuntimeError("401 UNAUTHENTICATED")):
            with self.assertRaisesRegex(RuntimeError, "401 UNAUTHENTICATED"):
                engine._generate("question")

    def test_openrouter_only_skips_gemini_and_emits_status(self):
        engine = self.engine(gemini=None)
        messages = []
        engine.on_provider_step = messages.append
        with patch.object(engine, "_openrouter_call", return_value=("ok", "recursive/flint-v1.1:free")):
            self.assertEqual(engine._generate("question"), "ok")
        self.assertIn("Gemini not used", messages[0])
        self.assertTrue(any("OpenRouter free model responding" in message for message in messages))

    def test_paid_fallback_rejected(self):
        with self.assertRaisesRegex(ValueError, "free model"):
            self.engine(model="some/paid-model")

    def test_rotates_after_rate_limit_and_tracks_actual_model(self):
        engine = self.engine()
        messages = []
        engine.on_provider_step = messages.append
        with patch.object(engine, "_openrouter_call", side_effect=[
            OpenRouterError(429, retryable=True), ("MATCH (c:Coin) RETURN c", "nvidia/nemotron-3-ultra-550b-a55b:free")
        ]) as call:
            self.assertIn("MATCH", engine._generate("coins"))
        self.assertEqual(call.call_args_list[0].kwargs["model"], "recursive/flint-v1.1:free")
        self.assertEqual(call.call_args_list[1].kwargs["model"], "nvidia/nemotron-3-ultra-550b-a55b:free")
        self.assertEqual(engine.last_model, "nvidia/nemotron-3-ultra-550b-a55b:free")
        self.assertTrue(any("HTTP 429" in message for message in messages))

    def test_model_404_rotates_and_preserves_provider_diagnostics(self):
        engine = self.engine(model="recursive/flint-v1.1:free")
        engine._vocab = {}
        statuses = []
        with patch.object(engine, "_openrouter_call", side_effect=[
            OpenRouterError(404, retryable=True),
            ("MATCH (c:Coin) RETURN c", "nvidia/nemotron-3-ultra-550b-a55b:free"),
        ]) as call:
            engine.on_provider_step = statuses.append
            self.assertIn("MATCH", engine._generate("coins"))
        self.assertEqual(call.call_args_list[1].kwargs["model"], "nvidia/nemotron-3-ultra-550b-a55b:free")
        self.assertEqual(engine.last_provider, "OpenRouter")
        self.assertTrue(any("HTTP 404" in message for message in statuses))

    def test_http_404_response_rotates_in_real_call_path(self):
        engine = self.engine(model="recursive/flint-v1.1:free")
        class Response:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self, *args):
                return b'{"model":"nvidia/nemotron-3-ultra-550b-a55b:free","choices":[{"message":{"content":"MATCH (c:Coin) RETURN c"},"finish_reason":"stop"}]}'
        error = urllib.error.HTTPError("url", 404, "model not available", Message(), None)
        with patch("urllib.request.urlopen", side_effect=[error, Response()]) as urlopen:
            self.assertIn("MATCH", engine._generate("coins"))
        requested = [json.loads(call.args[0].data)["model"] for call in urlopen.call_args_list]
        self.assertEqual(requested, ["recursive/flint-v1.1:free", "nvidia/nemotron-3-ultra-550b-a55b:free"])

    def test_all_model_404s_report_last_openrouter_model_not_gemini(self):
        engine = self.engine(model="nvidia/nemotron-3-ultra-550b-a55b:free")
        engine._vocab = {}
        with patch.object(engine, "_openrouter_call", side_effect=OpenRouterError(404, retryable=True)) as call:
            result = engine.ask("coins", max_attempts=1)
        self.assertEqual(call.call_count, 2)
        self.assertEqual(result.error, "OpenRouter HTTP 404")
        self.assertEqual(result.provider, "OpenRouter")
        self.assertEqual(result.model, "nvidia/nemotron-3.5-lightning:free")
        self.assertEqual(result.rows, [])

    def test_auth_error_does_not_rotate_and_exposes_status(self):
        engine = self.engine()
        with patch.object(engine, "_openrouter_call", side_effect=OpenRouterError(401)) as call:
            with self.assertRaisesRegex(OpenRouterError, "OpenRouter HTTP 401"):
                engine._generate("coins")
        call.assert_called_once()

    def test_second_stage_reuses_success_and_skips_failed_models(self):
        engine = self.engine(model="recursive/flint-v1.1:free")
        engine._vocab = {}
        engine.read = Mock(return_value=[{"title": "Olbia Bronze"}])
        with patch.object(engine, "_openrouter_call", side_effect=[
            OpenRouterError(404, retryable=True),
            ("MATCH (c:Coin) RETURN c", "nvidia/nemotron-3-ultra-550b-a55b:free"),
            ("Olbia Bronze.", "nvidia/nemotron-3-ultra-550b-a55b:free"),
        ]) as call:
            result = engine.ask("What coins?", max_attempts=1)
        self.assertIsNone(result.error)
        self.assertEqual(result.answer, "Olbia Bronze.")
        requested = [x.kwargs["model"] for x in call.call_args_list]
        self.assertEqual(requested, [
            "recursive/flint-v1.1:free",
            "nvidia/nemotron-3-ultra-550b-a55b:free",
            "nvidia/nemotron-3-ultra-550b-a55b:free",
        ])

    def test_router_only_used_on_explicit_override(self):
        engine = self.engine(model="openrouter/free")
        with patch.object(engine, "_openrouter_call", return_value=("ok", "recursive/flint-v1.1:free")) as call:
            self.assertEqual(engine._generate("coins"), "ok")
        self.assertEqual(call.call_args.kwargs["model"], "openrouter/free")

    def test_request_timeout_is_bounded(self):
        engine = self.engine()
        class Response:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self, *args):
                return b'{"choices":[{"message":{"content":"ok"},"finish_reason":"stop"}]}'
        with patch("urllib.request.urlopen", return_value=Response()) as urlopen:
            engine._openrouter_call("coins", None)
        self.assertEqual(urlopen.call_args.kwargs["timeout"], 30)

    def test_second_stage_rotates_without_losing_rows(self):
        engine = self.engine()
        engine._vocab = {}
        engine.read = Mock(return_value=[{"title": "Olbia Bronze"}])
        with patch.object(engine, "_openrouter_call", side_effect=[
            ("MATCH (c:Coin) RETURN c", "recursive/flint-v1.1:free"),
            OpenRouterError(503, retryable=True),
            ("One Olbia Bronze coin.", "nvidia/nemotron-3.5-lightning:free"),
        ]):
            result = engine.ask("What coins?", max_attempts=1)
        self.assertEqual(result.rows, [{"title": "Olbia Bronze"}])
        self.assertEqual(result.answer, "One Olbia Bronze coin.")
        self.assertEqual(result.model, "nvidia/nemotron-3.5-lightning:free")
        self.assertIsNone(result.answer_error)

    def test_missing_text_rotates_and_truncated_answer_is_rejected(self):
        engine = self.engine()
        class Response:
            def __init__(self, data): self.data = data
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self, *args): return self.data
        replies = [Response(b'{"choices":[{"message":{"content":"","reasoning":"thinking"},"finish_reason":"length"}]}'),
                   Response(b'{"model":"nvidia/nemotron-3.5-lightning:free","choices":[{"message":{"content":"Answer"},"finish_reason":"stop"}]}')]
        with patch("urllib.request.urlopen", side_effect=replies):
            self.assertEqual(engine._generate("question"), "Answer")
        self.assertEqual(engine.last_model, "nvidia/nemotron-3.5-lightning:free")

    def test_http_error_codes_without_response_body(self):
        engine = self.engine()
        for code, retryable in ((401, False), (404, True), (429, True), (503, True)):
            with self.subTest(code=code):
                with patch("urllib.request.urlopen", side_effect=urllib.error.HTTPError("url", code, "", Message(), None)):
                    with self.assertRaises(OpenRouterError) as error:
                        engine._openrouter_call("question", None)
                self.assertEqual(error.exception.code, code)
                self.assertEqual(error.exception.retryable, retryable)

    def test_openrouter_failure_not_retried_as_cypher(self):
        self.assertEqual(classify_error("OpenRouter HTTP 429"), "openrouter")
        self.assertEqual(classify_error("OpenRouter HTTP 401"), "openrouter")
        self.assertEqual(classify_error("401 UNAUTHENTICATED. API key not valid."), "gemini_key")


if __name__ == "__main__":
    unittest.main()
