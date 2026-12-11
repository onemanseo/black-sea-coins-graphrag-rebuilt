"""Active GraphRAG Gemini-response QA using actual SDK response objects."""

import io
import json
import unittest
from unittest.mock import Mock, patch

from google.genai import types

from graphrag import GeminiResponseError, GraphRAG


def gemini_response(text=None, finish_reason="STOP"):
    parts = [] if text is None else [types.Part(text=text)]
    return types.GenerateContentResponse(
        candidates=[
            types.Candidate(
                content=types.Content(role="model", parts=parts),
                finish_reason=finish_reason,
            )
        ]
    )


def openrouter_response(text="Recovered grounded answer", model="served-openrouter"):
    return io.BytesIO(
        json.dumps(
            {
                "model": model,
                "choices": [{"message": {"content": text}, "finish_reason": "stop"}],
            }
        ).encode()
    )


class GeminiResponseTests(unittest.TestCase):
    def test_explicit_provider_blocks_are_terminal_not_fallback_triggers(self):
        prompt_block = types.GenerateContentResponse(
            prompt_feedback=types.GenerateContentResponsePromptFeedback(
                block_reason="SAFETY", block_reason_message="PRIVATE_BODY_SENTINEL"
            )
        )
        finish_block = gemini_response("PRIVATE_PARTIAL_SENTINEL", "SAFETY")
        rating_block = gemini_response("PRIVATE_PARTIAL_SENTINEL")
        rating_block.candidates[0].safety_ratings = [types.SafetyRating(blocked=True)]
        conflicting = gemini_response("PRIVATE_PARTIAL_SENTINEL", "MAX_TOKENS")
        conflicting.prompt_feedback = prompt_block.prompt_feedback
        cases = [
            ("prompt", prompt_block),
            ("finish", finish_block),
            ("rating", rating_block),
            ("conflict", conflicting),
        ]
        for name, response in cases:
            with self.subTest(case=name):
                client = Mock()
                client.models.generate_content.return_value = response
                engine = GraphRAG(
                    None, client, model="gemini-test", openrouter_key="fake-test-key"
                )
                with openrouter_response("must not be used") as unused_response:
                    with patch(
                        "urllib.request.urlopen", return_value=unused_response
                    ) as fallback:
                        with self.assertRaises(GeminiResponseError) as failure:
                            engine._generate("PRIVATE_QUESTION_SENTINEL")
                self.assertEqual(failure.exception.code, "a blocked response")
                self.assertFalse(failure.exception.retryable)
                self.assertNotIn("PRIVATE_", str(failure.exception))
                fallback.assert_not_called()
                client.models.list.assert_not_called()
                client.models.generate_content.assert_called_once()

    def test_incomplete_or_unknown_completion_is_not_success(self):
        for reason in (None, "FINISH_REASON_UNSPECIFIED", "OTHER", "LANGUAGE"):
            with self.subTest(reason=reason):
                client = Mock()
                client.models.generate_content.return_value = gemini_response(
                    "Partial text", reason
                )
                engine = GraphRAG(None, client, model="gemini-test")
                with self.assertRaises(GeminiResponseError) as failure:
                    engine._generate("test")
                self.assertEqual(
                    failure.exception.retryable,
                    reason in (None, "FINISH_REASON_UNSPECIFIED"),
                )

    def test_blocked_response_has_a_distinct_error_category(self):
        from graphrag import classify_error

        error = GeminiResponseError("a blocked response", retryable=False)
        self.assertEqual(classify_error(str(error)), "gemini_blocked")

    def render_fixture_ui(self, responses, rows=None):
        import streamlit as st
        from streamlit.testing.v1 import AppTest

        st.cache_resource.clear()
        st.cache_data.clear()
        self.addCleanup(st.cache_resource.clear)
        self.addCleanup(st.cache_data.clear)
        client = Mock()
        client.models.generate_content.side_effect = responses
        client.models.list.return_value = []
        engine = GraphRAG(None, client, model="gemini-test")
        engine._vocab = {}
        engine.stats = Mock(return_value=None)
        engine.read = Mock(return_value=[] if rows is None else rows)
        view = AppTest.from_file("app.py")
        view.secrets.update(
            {
                "NEO4J_URI": "bolt://unused",
                "NEO4J_PASSWORD": "fixture-only",
                "GEMINI_API_KEY": "fixture-only",
            }
        )
        with (
            patch("graphrag.GraphRAG", return_value=engine),
            patch("google.genai.Client", return_value=client),
            patch("neo4j.GraphDatabase.driver", return_value=Mock()),
        ):
            view.run()
            view.text_input[0].set_value("test")
            next(
                button for button in view.button if button.label == "Search the graph"
            ).click().run()
        return view, engine

    def test_ui_renders_an_unusable_gemini_error_without_false_done(self):
        view, engine = self.render_fixture_ui([gemini_response()])
        self.assertEqual(len(view.exception), 0)
        self.assertEqual(len(view.error), 1)
        self.assertIn("Gemini", view.error[0].value)
        self.assertTrue(all("Done" not in status.label for status in view.status))
        engine.read.assert_not_called()

    def test_ui_keeps_database_facts_when_gemini_summary_is_empty(self):
        rows = [{"coin": {"id": 42, "title": "Fixture coin"}}]
        view, engine = self.render_fixture_ui(
            [gemini_response("RETURN 1 AS n"), gemini_response()], rows
        )
        self.assertEqual(len(view.exception), 0)
        self.assertEqual(len(view.warning), 1)
        self.assertIn("AI summary could not be generated", view.warning[0].value)
        self.assertIn("Fixture coin", str(view.json[0].value))
        self.assertEqual(len(view.status), 1)
        self.assertNotIn("Done", view.status[0].label)
        engine.read.assert_called_once()

    def test_ui_renders_a_policy_block_without_provider_rotation(self):
        view, engine = self.render_fixture_ui(
            [gemini_response("PRIVATE_PARTIAL_SENTINEL", "SAFETY")]
        )
        self.assertEqual(len(view.exception), 0)
        self.assertEqual(len(view.error), 1)
        self.assertIn("blocked", view.error[0].value)
        self.assertEqual(len(view.status), 1)
        self.assertNotIn("Done", view.status[0].label)
        engine.client.models.list.assert_not_called()
        engine.read.assert_not_called()

    def test_empty_primary_can_use_another_gemini_model_without_openrouter(self):
        from types import SimpleNamespace

        client = Mock()
        client.models.list.return_value = [
            SimpleNamespace(
                name="models/gemini-3.5-flash", supported_actions=["generateContent"]
            )
        ]
        client.models.generate_content.side_effect = [
            gemini_response(),
            gemini_response("RETURN 1 AS n"),
            gemini_response("Grounded Gemini answer"),
        ]
        engine = GraphRAG(None, client, model="gemini-primary-flash")
        engine._vocab = {}
        engine.read = Mock(return_value=[{"n": 1}])
        result = engine.ask("test", max_attempts=3)
        self.assertIsNone(result.error)
        self.assertIsNone(result.answer_error)
        self.assertEqual(result.answer, "Grounded Gemini answer")
        self.assertEqual(result.provider, "Gemini")
        self.assertEqual(result.model, "gemini-3.5-flash")
        self.assertEqual(result.fallback_reason, "gemini_response")
        self.assertEqual(result.attempts, 1)
        self.assertEqual(engine.model, "gemini-primary-flash")
        self.assertEqual(engine.last_provider, "")
        self.assertEqual(client.models.generate_content.call_count, 3)
        client.models.list.assert_called_once()

    def test_block_from_alternate_gemini_is_not_hidden_by_primary_empty_error(self):
        from types import SimpleNamespace

        client = Mock()
        client.models.list.return_value = [
            SimpleNamespace(
                name="models/gemini-3.5-flash", supported_actions=["generateContent"]
            )
        ]
        client.models.generate_content.side_effect = [
            gemini_response(),
            gemini_response("PRIVATE_PARTIAL_SENTINEL", "SAFETY"),
        ]
        engine = GraphRAG(None, client, model="gemini-primary-flash")
        engine._vocab = {}
        engine.read = Mock()
        result = engine.ask("PRIVATE_QUESTION_SENTINEL", max_attempts=3)
        self.assertEqual(result.error, "Gemini returned a blocked response")
        self.assertEqual(result.attempts, 1)
        self.assertEqual(client.models.generate_content.call_count, 2)
        engine.read.assert_not_called()
        self.assertNotIn("PRIVATE_", result.error)

    def test_failed_gemini_attempt_reports_its_provider_and_model(self):
        from types import SimpleNamespace

        for alternate in (False, True):
            with self.subTest(alternate=alternate):
                client = Mock()
                client.models.list.return_value = (
                    [
                        SimpleNamespace(
                            name="models/gemini-3.5-flash",
                            supported_actions=["generateContent"],
                        )
                    ]
                    if alternate
                    else []
                )
                client.models.generate_content.side_effect = (
                    [gemini_response(), gemini_response(None, "SAFETY")]
                    if alternate
                    else [gemini_response()]
                )
                engine = GraphRAG(None, client, model="gemini-primary-flash")
                engine._vocab = {}
                engine.read = Mock()
                result = engine.ask("test", max_attempts=3)
                self.assertIsNotNone(result.error)
                self.assertEqual(result.provider, "Gemini")
                self.assertEqual(
                    result.model,
                    "gemini-3.5-flash" if alternate else "gemini-primary-flash",
                )
                self.assertEqual(result.attempts, 1)
                engine.read.assert_not_called()
                self.assertEqual(engine.last_attempted_provider, "")
                self.assertEqual(engine.model, "gemini-primary-flash")

    def test_truncated_visible_text_is_not_accepted_as_a_complete_response(self):
        client = Mock()
        client.models.generate_content.return_value = gemini_response(
            "Incomplete text", "MAX_TOKENS"
        )
        engine = GraphRAG(
            None, client, model="gemini-test", openrouter_key="fake-test-key"
        )
        response = openrouter_response("Complete fallback")
        with patch("urllib.request.urlopen", return_value=response) as fallback:
            text = engine._generate("test")
        self.assertEqual(text, "Complete fallback")
        self.assertEqual(engine.last_fallback_reason, "gemini_response")
        fallback.assert_called_once()
        self.assertTrue(response.closed)

    def test_empty_gemini_answer_uses_openrouter_and_preserves_rows(self):
        client = Mock()
        client.models.generate_content.side_effect = [
            gemini_response("RETURN 1 AS n"),
            gemini_response(),
        ]
        engine = GraphRAG(
            None, client, model="gemini-test", openrouter_key="fake-test-key"
        )
        engine._vocab = {}
        rows = [{"coin": {"id": 1, "title": "Fixture"}}]
        engine.read = Mock(return_value=rows)
        response = openrouter_response()
        with patch("urllib.request.urlopen", return_value=response) as fallback:
            with patch("graphrag.time.sleep") as sleep:
                result = engine.ask("test", max_attempts=3)
        self.assertIsNone(result.error)
        self.assertIsNone(result.answer_error)
        self.assertEqual(result.answer, "Recovered grounded answer")
        self.assertEqual(result.rows, rows)
        self.assertEqual(result.attempts, 1)
        self.assertEqual(result.provider, "OpenRouter")
        self.assertEqual(result.model, "served-openrouter")
        self.assertEqual(result.fallback_reason, "gemini_response")
        engine.read.assert_called_once()
        fallback.assert_called_once()
        sleep.assert_not_called()
        self.assertTrue(response.closed)

    def test_sdk_no_text_shapes_trigger_fallback_without_retries(self):
        empty_candidate = types.GenerateContentResponse(
            candidates=[types.Candidate(finish_reason="STOP")]
        )
        thought_only = gemini_response()
        thought_only.candidates[0].content.parts = [
            types.Part(text="PRIVATE_THOUGHT_SENTINEL", thought=True)
        ]
        tool_only = gemini_response()
        tool_only.candidates[0].content.parts = [
            types.Part(
                function_call=types.FunctionCall(
                    name="unused", args={"private": "PRIVATE_TOOL_SENTINEL"}
                )
            )
        ]
        multiple = gemini_response()
        multiple.candidates.append(
            gemini_response("Do not silently pick candidate two").candidates[0]
        )
        cases = [
            ("missing", types.GenerateContentResponse()),
            ("empty_list", types.GenerateContentResponse(candidates=[])),
            ("no_content", empty_candidate),
            ("empty_parts", gemini_response()),
            ("empty_string", gemini_response("")),
            ("whitespace", gemini_response(" \t\n\u00a0")),
            ("thought_only", thought_only),
            ("tool_only", tool_only),
            ("first_empty", multiple),
        ]
        for name, response in cases:
            with self.subTest(case=name):
                client = Mock()
                client.models.generate_content.return_value = response
                events = []
                engine = GraphRAG(
                    None, client, model="gemini-test", openrouter_key="fake-test-key"
                )
                engine.on_provider_step = events.append
                fallback_response = openrouter_response("Complete answer")
                with (
                    patch(
                        "urllib.request.urlopen", return_value=fallback_response
                    ) as fallback,
                    patch("graphrag.time.sleep") as sleep,
                ):
                    self.assertEqual(
                        engine._generate("PRIVATE_QUESTION_SENTINEL"), "Complete answer"
                    )
                fallback.assert_called_once()
                client.models.generate_content.assert_called_once()
                client.models.list.assert_not_called()
                sleep.assert_not_called()
                self.assertEqual(engine.last_provider, "OpenRouter")
                self.assertEqual(engine.last_fallback_reason, "gemini_response")
                self.assertNotIn("PRIVATE_", "\n".join(events))
                self.assertTrue(fallback_response.closed)

    def test_invalid_text_adapter_values_are_normalized_without_repr_leaks(self):
        for value in (None, "", " \t\n", False, 17, {}, [], object()):
            with self.subTest(type=type(value).__name__):
                engine = GraphRAG(None, object(), model="gemini-test")
                engine._call = Mock(return_value=value)
                with patch("graphrag.time.sleep") as sleep:
                    with self.assertRaises(GeminiResponseError) as failure:
                        engine._call_with_retry("PRIVATE_QUESTION_SENTINEL", None)
                self.assertEqual(
                    str(failure.exception), "Gemini returned no usable text"
                )
                self.assertTrue(failure.exception.retryable)
                engine._call.assert_called_once()
                sleep.assert_not_called()

    def test_usable_text_preserves_content_and_does_not_invoke_fallback(self):
        for text in ("0", " \n Complete answer \n", "Ответ с ελληνικά"):
            with self.subTest(text=text):
                client = Mock()
                response = gemini_response(text)
                response.candidates[0].content.parts.insert(
                    0, types.Part(text="PRIVATE_THOUGHT_SENTINEL", thought=True)
                )
                client.models.generate_content.return_value = response
                engine = GraphRAG(
                    None, client, model="gemini-test", openrouter_key="fake-test-key"
                )
                with patch("urllib.request.urlopen") as fallback:
                    self.assertEqual(engine._generate("test"), text)
                fallback.assert_not_called()
                client.models.list.assert_not_called()
                self.assertEqual(engine.last_provider, "Gemini")
                self.assertEqual(engine.last_model, "gemini-test")
                self.assertEqual(engine.last_fallback_reason, "")

    def test_all_fallbacks_failing_do_not_retry_query_or_lose_retrieved_facts(self):
        from graphrag import OPENROUTER_FREE_FALLBACKS

        rows = [{"coin": {"id": 42, "title": "Fixture coin", "min_year": 100}}]
        for stage in ("query", "answer"):
            with self.subTest(stage=stage):
                client = Mock()
                client.models.generate_content.side_effect = (
                    [gemini_response()]
                    if stage == "query"
                    else [gemini_response("RETURN 1 AS n"), gemini_response()]
                )
                engine = GraphRAG(
                    None, client, model="gemini-test", openrouter_key="fake-test-key"
                )
                engine._vocab = {}
                engine.read = Mock(return_value=rows)
                events, responses = [], []

                def no_text(*args, responses=responses, **kwargs):
                    response = openrouter_response("")
                    responses.append(response)
                    return response

                with patch("urllib.request.urlopen", side_effect=no_text) as fallback:
                    result = engine.ask(
                        "PRIVATE_QUESTION_SENTINEL",
                        max_attempts=4,
                        on_step=events.append,
                    )
                self.assertEqual(result.attempts, 1)
                self.assertEqual(
                    fallback.call_count,
                    len(
                        dict.fromkeys(
                            (engine.openrouter_model, *OPENROUTER_FREE_FALLBACKS)
                        )
                    ),
                )
                self.assertTrue(all(response.closed for response in responses))
                self.assertEqual(result.answer, "")
                self.assertNotIn("Answer ready", "\n".join(events))
                self.assertNotIn("self-correction", "\n".join(events))
                self.assertNotIn("PRIVATE_", "\n".join(events))
                if stage == "query":
                    self.assertEqual(result.error, "OpenRouter returned no text")
                    self.assertEqual(result.rows, [])
                    engine.read.assert_not_called()
                else:
                    self.assertIsNone(result.error)
                    self.assertEqual(result.answer_error, "OpenRouter returned no text")
                    self.assertEqual(result.rows, rows)
                    self.assertEqual(result.coins[0]["id"], 42)
                    engine.read.assert_called_once()

    def test_policy_finish_reasons_never_rotate_models(self):
        reasons = (
            "SAFETY",
            "RECITATION",
            "BLOCKLIST",
            "PROHIBITED_CONTENT",
            "SPII",
            "IMAGE_SAFETY",
            "IMAGE_PROHIBITED_CONTENT",
            "IMAGE_RECITATION",
            "MODEL_ARMOR",
        )
        for reason in reasons:
            with self.subTest(reason=reason):
                client = Mock()
                client.models.generate_content.return_value = gemini_response(
                    "PRIVATE_PARTIAL_SENTINEL", reason
                )
                engine = GraphRAG(None, client, openrouter_key="fake-test-key")
                engine._vocab = {}
                engine.read = Mock()
                with patch("urllib.request.urlopen") as fallback:
                    result = engine.ask("PRIVATE_QUESTION_SENTINEL", max_attempts=4)
                self.assertEqual(result.error, "Gemini returned a blocked response")
                self.assertEqual(result.attempts, 1)
                self.assertEqual(result.answer, "")
                engine.read.assert_not_called()
                fallback.assert_not_called()
                client.models.list.assert_not_called()

    def test_future_completion_flag_fails_closed_without_raw_reason_leak(self):
        client = Mock()
        response = gemini_response("PRIVATE_PARTIAL_SENTINEL")
        response.candidates[0].finish_reason = "PRIVATE_UNKNOWN_FLAG_SENTINEL"
        client.models.generate_content.return_value = response
        engine = GraphRAG(None, client, openrouter_key="fake-test-key")
        with patch("urllib.request.urlopen") as fallback:
            with self.assertRaises(GeminiResponseError) as failure:
                engine._generate("PRIVATE_QUESTION_SENTINEL")
        self.assertEqual(
            str(failure.exception), "Gemini returned an unsupported completion"
        )
        self.assertFalse(failure.exception.retryable)
        fallback.assert_not_called()
        client.models.list.assert_not_called()

    def test_real_sdk_loopback_wire_empty_response_uses_fallback(self):
        # Real SDK HTTP/JSON decoding; local fixture server, not live inference.
        import http.server
        import threading

        from google import genai

        wire = [
            {
                "candidates": [
                    {
                        "content": {
                            "role": "model",
                            "parts": [{"text": "RETURN 1 AS n"}],
                        },
                        "finishReason": "STOP",
                    }
                ]
            },
            {
                "candidates": [
                    {"content": {"role": "model", "parts": []}, "finishReason": "STOP"}
                ]
            },
        ]
        captured = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                captured.append((self.path, json.loads(body)))
                if len(captured) > len(wire):
                    self.send_error(400, "Unexpected fixture call")
                    return
                payload = json.dumps(wire[len(captured) - 1]).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *_):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def stop_server():
            server.shutdown()
            thread.join(timeout=3)
            self.assertFalse(thread.is_alive())

        self.addCleanup(stop_server)
        client = genai.Client(
            api_key="fixture-not-a-real-key",
            http_options=types.HttpOptions(
                base_url=f"http://127.0.0.1:{server.server_port}",
                api_version="v1beta",
                timeout=2000,
                retry_options=types.HttpRetryOptions(attempts=1),
            ),
        )
        self.addCleanup(client.close)
        engine = GraphRAG(
            None, client, model="gemini-test", openrouter_key="fake-test-key"
        )
        engine._vocab = {}
        engine.read = Mock(return_value=[{"n": 1}])
        response = openrouter_response("SDK wire fallback answer")
        with patch("urllib.request.urlopen", return_value=response):
            result = engine.ask("Loopback wire fixture")
        self.assertIsNone(result.error)
        self.assertIsNone(result.answer_error)
        self.assertEqual(result.answer, "SDK wire fallback answer")
        self.assertEqual(result.provider, "OpenRouter")
        self.assertEqual(result.fallback_reason, "gemini_response")
        self.assertEqual(len(captured), 2)
        self.assertTrue(all(path.endswith(":generateContent") for path, _ in captured))
        self.assertIn("systemInstruction", captured[1][1])
        self.assertTrue(response.closed)


if __name__ == "__main__":
    unittest.main()
