"""Vocabulary failures must remain retryable without failing searches."""

import unittest
from unittest.mock import Mock

from graphrag import VOCAB_QUERIES, GraphRAG


class VocabularyCacheTests(unittest.TestCase):
    def test_failed_vocabulary_is_loaded_only_once_per_public_search(self):
        engine = GraphRAG(None, None, openrouter_key="fixture-only")
        first_query = next(iter(VOCAB_QUERIES.values()))
        calls = []
        prompts = []

        def read(query, **params):
            if "_row_limit" in params:
                calls.append(query)
                if query == first_query:
                    raise TimeoutError("fixture vocabulary interruption")
                return [{"v": "Fixture value"}]
            return [{"coin": {"id": 1, "title": "Fixture"}}]

        def provider(prompt, system, model=None):
            prompts.append(prompt)
            return (
                "RETURN 1 AS n" if system is None else "Fixture answer",
                "fixture-model",
            )

        engine.read = Mock(side_effect=read)
        engine._openrouter_call = provider
        result = engine.ask("fixture")
        self.assertIsNone(result.error)
        self.assertIsNone(result.answer_error)
        self.assertEqual(len(result.coins), 1)
        self.assertEqual(len(calls), len(VOCAB_QUERIES))
        self.assertIsNone(engine._vocab)
        self.assertIn("Fixture value", prompts[0])

    def test_total_failure_retries_later_but_successful_empty_graph_is_cached(self):
        engine = GraphRAG(None, None)
        engine.read = Mock(side_effect=TimeoutError("fixture unavailable"))
        self.assertEqual(engine.vocabulary(), {})
        self.assertIsNone(engine._vocab)
        engine.read = Mock(return_value=[])
        healthy = engine.vocabulary()
        self.assertEqual(healthy, {name: [] for name in VOCAB_QUERIES})
        self.assertIs(engine.vocabulary(), healthy)
        self.assertEqual(engine.read.call_count, len(VOCAB_QUERIES))

    def test_every_failed_category_and_error_class_remains_retryable(self):
        from graphrag import QueryBudgetExceeded

        for failed in VOCAB_QUERIES.values():
            for error in (TimeoutError, QueryBudgetExceeded, RuntimeError):
                with self.subTest(query=failed, error=error.__name__):
                    engine = GraphRAG(None, None)

                    def read(query, _failed=failed, _error=error, **params):
                        if query == _failed:
                            raise _error("fixture failure")
                        return [{"v": "Old value"}]

                    engine.read = Mock(side_effect=read)
                    self.assertEqual(len(engine.vocabulary()), len(VOCAB_QUERIES) - 1)
                    self.assertIsNone(engine._vocab)
                    engine.read = Mock(return_value=[{"v": "New value"}])
                    self.assertEqual(
                        engine.vocabulary(),
                        {name: ["New value"] for name in VOCAB_QUERIES},
                    )

    def test_malformed_and_partially_iterated_categories_are_not_published(self):
        def interrupted():
            yield {"v": "Uncommitted category value"}
            raise TimeoutError("fixture interrupted stream")

        for payload in ([{"missing": "v"}], interrupted()):
            with self.subTest(payload=type(payload).__name__):
                engine = GraphRAG(None, None)
                engine.read = Mock(
                    side_effect=[payload]
                    + [[{"v": "Healthy"}]] * (len(VOCAB_QUERIES) - 1)
                )
                snapshot = engine.vocabulary()
                self.assertNotIn(next(iter(VOCAB_QUERIES)), snapshot)
                self.assertIsNone(engine._vocab)

    def test_empty_values_do_not_turn_success_into_failure(self):
        engine = GraphRAG(None, None)
        engine.read = Mock(return_value=[{"v": None}, {"v": ""}, {"v": "Healthy"}])
        snapshot = engine.vocabulary()
        self.assertEqual(snapshot, {name: ["Healthy"] for name in VOCAB_QUERIES})
        self.assertIs(engine.vocabulary(), snapshot)
        self.assertEqual(engine.read.call_count, len(VOCAB_QUERIES))

    def test_late_failed_load_cannot_overwrite_concurrent_healthy_cache(self):
        import threading
        from concurrent.futures import ThreadPoolExecutor

        engine = GraphRAG(None, None)
        local = threading.local()
        paused = threading.Event()
        release = threading.Event()
        last_query = list(VOCAB_QUERIES.values())[-1]

        def read(query, **params):
            if local.owner == "partial" and query == last_query:
                paused.set()
                release.wait(10)
                raise TimeoutError("fixture late failure")
            return [{"v": local.owner}]

        def load(owner):
            local.owner = owner
            return engine.vocabulary()

        engine.read = Mock(side_effect=read)
        with ThreadPoolExecutor(max_workers=2) as pool:
            failing = pool.submit(load, "partial")
            try:
                self.assertTrue(paused.wait(5))
                complete = pool.submit(load, "healthy").result(timeout=5)
                self.assertFalse(failing.done())
                self.assertIs(engine._vocab, complete)
            finally:
                release.set()
            partial = failing.result(timeout=5)
        self.assertEqual(len(partial), len(VOCAB_QUERIES) - 1)
        self.assertIs(engine.vocabulary(), complete)
        self.assertTrue(all(values == ["healthy"] for values in complete.values()))

    def public_engine(self):
        engine = GraphRAG(None, None, openrouter_key="fixture-only")
        state = {
            "healthy": False,
            "vocab_calls": 0,
            "search_calls": 0,
            "correct": False,
        }
        prompts = []

        def read(query, **params):
            if "_row_limit" in params:
                state["vocab_calls"] += 1
                if not state["healthy"]:
                    raise TimeoutError("PRIVATE_FIXTURE_ERROR_CANARY")
                return [{"v": "Recovered vocabulary"}]
            state["search_calls"] += 1
            if state["correct"] and state["search_calls"] == 1:
                raise RuntimeError("fixture Cypher correction")
            return [{"coin": {"id": 1, "title": "Vocabulary fixture"}}]

        def provider(prompt, system, model=None):
            prompts.append((prompt, system))
            return (
                "RETURN 1 AS n" if system is None else "Fixture answer",
                "fixture-model",
            )

        engine.read = Mock(side_effect=read)
        engine._openrouter_call = provider
        return engine, state, prompts

    def test_public_search_recovers_and_then_reuses_warm_cache(self):
        engine, state, prompts = self.public_engine()
        events = []
        first = engine.ask("fixture", on_step=events.append)
        self.assertIsNone(first.error)
        self.assertEqual(first.answer, "Fixture answer")
        self.assertIsNone(engine._vocab)
        self.assertEqual(state["vocab_calls"], len(VOCAB_QUERIES))
        state["healthy"] = True
        second = engine.ask("fixture", on_step=events.append)
        self.assertIsNone(second.error)
        self.assertIn("Recovered vocabulary", prompts[2][0])
        self.assertEqual(state["vocab_calls"], 2 * len(VOCAB_QUERIES))
        third = engine.ask("fixture", on_step=events.append)
        self.assertIsNone(third.error)
        self.assertEqual(state["vocab_calls"], 2 * len(VOCAB_QUERIES))
        self.assertNotIn(
            "PRIVATE_FIXTURE_ERROR_CANARY", str(prompts) + str(events) + str(first)
        )

    def test_cypher_correction_does_not_repeat_failed_metadata_load(self):
        engine, state, _ = self.public_engine()
        state["correct"] = True
        result = engine.ask("fixture")
        self.assertIsNone(result.error)
        self.assertEqual(result.attempts, 2)
        self.assertEqual(state["vocab_calls"], len(VOCAB_QUERIES))
        self.assertIsNone(engine._vocab)

    def test_request_snapshot_survives_concurrent_cache_recovery_during_correction(
        self,
    ):
        import threading
        from concurrent.futures import ThreadPoolExecutor

        engine = GraphRAG(None, None, openrouter_key="fixture-only")
        local = threading.local()
        initial_generation = threading.Event()
        resume = threading.Event()
        prompts = {"A": [], "B": []}
        reads = {"A": 0, "B": 0}
        first_query = next(iter(VOCAB_QUERIES.values()))
        a_searches = 0

        def read(query, **params):
            nonlocal a_searches
            if "_row_limit" in params:
                reads[local.owner] += 1
                if local.owner == "A" and query == first_query:
                    raise TimeoutError("fixture partial metadata")
                return [{"v": "A partial" if local.owner == "A" else "B healthy"}]
            if local.owner == "A":
                a_searches += 1
                if a_searches == 1:
                    raise RuntimeError("fixture query correction")
            return [{"owner": local.owner}]

        def provider(prompt, system, model=None):
            if system is None:
                prompts[local.owner].append(prompt)
                if local.owner == "A" and len(prompts["A"]) == 1:
                    initial_generation.set()
                    if not resume.wait(10):
                        raise RuntimeError("fixture synchronization timeout")
            return (
                "RETURN 1 AS n" if system is None else "Fixture answer",
                "fixture-model",
            )

        def ask(owner):
            local.owner = owner
            return engine.ask(owner)

        engine.read = Mock(side_effect=read)
        engine._openrouter_call = provider
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(ask, "A")
            try:
                self.assertTrue(initial_generation.wait(5))
                healthy = pool.submit(ask, "B").result(timeout=5)
                self.assertIsNone(healthy.error)
                self.assertFalse(first.done())
                self.assertEqual(
                    engine._vocab, {name: ["B healthy"] for name in VOCAB_QUERIES}
                )
            finally:
                resume.set()
            result = first.result(timeout=5)
        self.assertIsNone(result.error)
        self.assertEqual(result.attempts, 2)
        self.assertEqual(len(prompts["A"]), 2)
        self.assertTrue(
            all(
                "A partial" in prompt and "B healthy" not in prompt
                for prompt in prompts["A"]
            )
        )
        self.assertEqual(reads, {"A": len(VOCAB_QUERIES), "B": len(VOCAB_QUERIES)})
        self.assertEqual(engine._vocab, {name: ["B healthy"] for name in VOCAB_QUERIES})

    def test_direct_cypher_generation_can_retry_failed_vocabulary(self):
        engine, state, prompts = self.public_engine()
        self.assertEqual(engine.text_to_cypher("fixture"), "RETURN 1 AS n")
        self.assertIsNone(engine._vocab)
        state["healthy"] = True
        self.assertEqual(engine.text_to_cypher("fixture"), "RETURN 1 AS n")
        self.assertIn("Recovered vocabulary", prompts[1][0])
        self.assertEqual(state["vocab_calls"], 2 * len(VOCAB_QUERIES))

    def test_cached_streamlit_engine_recovers_on_a_later_form_submission(self):
        import subprocess
        import sys

        # Legacy smoke tests import app.py in bare mode. Keep this AppTest's
        # Streamlit form context independent of discovery order.
        command = (
            "import sys,unittest; "
            "from test_vocabulary_cache import VocabularyCacheTests; "
            "suite=unittest.TestSuite([VocabularyCacheTests('_exercise_streamlit_recovery')]); "
            "result=unittest.TextTestRunner().run(suite); "
            "sys.exit(not result.wasSuccessful())"
        )
        result = subprocess.run(  # noqa: S603 - fixed code, no external input
            [sys.executable, "-c", command],
            capture_output=True,
            text=True,
            timeout=45,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def _exercise_streamlit_recovery(self):
        from pathlib import Path
        from unittest.mock import patch

        import streamlit as st
        from streamlit.testing.v1 import AppTest

        st.cache_resource.clear()
        st.cache_data.clear()
        self.addCleanup(st.cache_resource.clear)
        self.addCleanup(st.cache_data.clear)
        engine, state, prompts = self.public_engine()
        engine.stats = Mock(return_value=None)
        view = AppTest.from_file(str(Path(__file__).with_name("app.py")))
        view.secrets.update(
            {
                "NEO4J_URI": "bolt://unused",
                "NEO4J_PASSWORD": "fixture-only",
                "OPENROUTER_API_KEY": "fixture-only",
                "GEMINI_API_KEY": "",
            }
        )
        with (
            patch("neo4j.GraphDatabase.driver", return_value=Mock()),
            patch("graphrag.GraphRAG", return_value=engine) as factory,
        ):
            view.run()
            view.text_input[0].set_value("fixture")
            next(b for b in view.button if b.label == "Search the graph").click().run()
            self.assertEqual(len(view.exception), 0)
            self.assertEqual(len(view.error), 0)
            self.assertIsNone(engine._vocab)
            state["healthy"] = True
            next(b for b in view.button if b.label == "Search the graph").click().run()
            self.assertEqual(len(view.exception), 0)
            self.assertEqual(len(view.error), 0)
            self.assertEqual(set(engine._vocab), set(VOCAB_QUERIES))
            self.assertIn("Recovered vocabulary", prompts[2][0])
            factory.assert_called_once()
        self.assertEqual(state["vocab_calls"], 2 * len(VOCAB_QUERIES))

    def test_partial_failure_is_not_cached_and_next_load_recovers(self):
        engine = GraphRAG(None, None)
        failed_query = next(iter(VOCAB_QUERIES.values()))

        def partial(query, **params):
            if query == failed_query:
                raise TimeoutError("fixture database interruption")
            return [{"v": "Fixture value"}]

        engine.read = Mock(side_effect=partial)
        first = engine.vocabulary()
        self.assertEqual(len(first), len(VOCAB_QUERIES) - 1)
        self.assertIsNone(engine._vocab)
        engine.read = Mock(return_value=[{"v": "Recovered value"}])
        second = engine.vocabulary()
        self.assertEqual(set(second), set(VOCAB_QUERIES))
        self.assertTrue(
            all(values == ["Recovered value"] for values in second.values())
        )
        self.assertIs(engine._vocab, second)
        engine.read.assert_called()


if __name__ == "__main__":
    unittest.main()
