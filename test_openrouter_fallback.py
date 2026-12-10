"""Fallback integration tests, with no live graph or model dependency."""
import json
import unittest
from unittest.mock import Mock, patch

from graphrag import GraphRAG, classify_error


class FallbackTests(unittest.TestCase):
    def engine(self, gemini=None, key="test-key", model="recursive/flint-v1.1:free"):
        return GraphRAG(Mock(), gemini, openrouter_key=key, openrouter_model=model)

    def test_openrouter_only_generates_cypher_and_grounded_answer(self):
        engine = self.engine()
        replies = [b'{"choices":[{"message":{"content":"MATCH (c:Coin) RETURN c LIMIT 1"}}]}',
                   b'{"choices":[{"message":{"content":"One coin in the graph."}}]}']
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

    def test_gemini_quota_falls_back_to_free_openrouter(self):
        engine = self.engine(gemini=Mock())
        with patch.object(engine, "_call_with_retry", side_effect=RuntimeError("429 RESOURCE_EXHAUSTED")):
            with patch.object(engine, "_openrouter_call", return_value="MATCH (c:Coin) RETURN c") as fallback:
                self.assertIn("MATCH", engine._generate("question"))
        fallback.assert_called_once()
        self.assertEqual(engine.last_provider, "OpenRouter")

    def test_busy_or_timeout_falls_back(self):
        for reason in ("503 UNAVAILABLE", "request timed out", "404 NOT_FOUND model unavailable"):
            with self.subTest(reason=reason):
                engine = self.engine(gemini=Mock())
                with patch.object(engine, "_call_with_retry", side_effect=RuntimeError(reason)):
                    with patch.object(engine, "_openrouter_call", return_value="ok"):
                        self.assertEqual(engine._generate("question"), "ok")

    def test_bad_key_is_not_hidden(self):
        engine = self.engine(gemini=Mock())
        with patch.object(engine, "_call_with_retry", side_effect=RuntimeError("API_KEY_INVALID")):
            with patch.object(engine, "_openrouter_call") as fallback:
                with self.assertRaisesRegex(RuntimeError, "API_KEY_INVALID"):
                    engine._generate("question")
        fallback.assert_not_called()

    def test_paid_fallback_rejected(self):
        with self.assertRaisesRegex(ValueError, "free model"):
            self.engine(model="some/paid-model")

    def test_openrouter_failure_not_retried_as_cypher(self):
        self.assertEqual(classify_error("OpenRouter HTTP 429"), "gemini_quota")
        self.assertEqual(classify_error("OpenRouter HTTP 401"), "openrouter")


if __name__ == "__main__":
    unittest.main()
