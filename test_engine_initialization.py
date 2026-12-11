"""Exercise engine creation failures through the actual Streamlit page."""

import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import streamlit as st
from streamlit.testing.v1 import AppTest


class EngineInitializationTests(unittest.TestCase):
    def setUp(self):
        st.cache_resource.clear()
        st.cache_data.clear()
        self.addCleanup(st.cache_resource.clear)
        self.addCleanup(st.cache_data.clear)

    def page(self, **overrides):
        view = AppTest.from_file(str(Path(__file__).with_name("app.py")))
        view.secrets.update(
            {
                "NEO4J_URI": "bolt://fixture.invalid",
                "NEO4J_PASSWORD": "fixture-only",
                "GEMINI_API_KEY": "fixture-only",
            }
        )
        view.secrets.update(overrides)
        return view

    def test_partial_initialization_closes_created_resources(self):
        for stage in ("client", "engine"):
            with self.subTest(stage=stage):
                st.cache_resource.clear()
                st.cache_data.clear()
                driver, client = Mock(), Mock()
                view = self.page(OPENROUTER_MODEL="paid-model-not-allowed")
                with (
                    patch("neo4j.GraphDatabase.driver", return_value=driver),
                    patch(
                        "google.genai.Client",
                        return_value=client,
                        side_effect=ValueError("PRIVATE_KEY_SENTINEL")
                        if stage == "client"
                        else None,
                    ),
                ):
                    view.run()
                self.assertEqual(len(view.exception), 0)
                self.assertEqual(len(view.error), 1)
                driver.close.assert_called_once()
                if stage == "engine":
                    client.close.assert_called_once()
                self.assertNotIn("PRIVATE_", view.error[0].value)

    def test_driver_creation_failure_keeps_the_page_usable(self):
        view = self.page()
        with patch(
            "neo4j.GraphDatabase.driver", side_effect=ValueError("PRIVATE_URI_SENTINEL")
        ) as factory:
            view.run()
        self.assertEqual(len(view.exception), 0)
        self.assertEqual(len(view.title), 1)
        self.assertIn("Ancient Black Sea Coins", view.title[0].value)
        self.assertEqual(len(view.error), 1)
        self.assertIn("initializ", view.error[0].value.lower())
        self.assertNotIn("PRIVATE_", view.error[0].value)
        self.assertEqual(len(view.text_input), 1)
        factory.assert_called_once()

    def healthy_engine(self):
        from graphrag import GraphRAGResult

        return Mock(
            stats=Mock(return_value={"Coin": 7}),
            ask=Mock(
                return_value=GraphRAGResult(
                    question="fixture",
                    answer="Recovered fixture answer",
                    provider="Gemini",
                    model="fixture",
                )
            ),
        )

    def submit(self, view):
        view.text_input[0].set_value("fixture")
        next(
            button for button in view.button if button.label == "Search the graph"
        ).click().run()

    def test_failed_initialization_retries_on_rerun_then_reuses_success(self):
        view = self.page()
        failed_driver, healthy_driver, client = Mock(), Mock(), Mock()
        engine = self.healthy_engine()
        with (
            patch(
                "neo4j.GraphDatabase.driver",
                side_effect=[failed_driver, healthy_driver],
            ) as drivers,
            patch(
                "google.genai.Client",
                side_effect=[ValueError("PRIVATE_KEY_SENTINEL"), client],
            ) as clients,
            patch("graphrag.GraphRAG", return_value=engine) as engines,
        ):
            view.run()
            self.assertEqual(len(view.error), 1)
            self.assertEqual(len(view.exception), 0)
            failed_driver.close.assert_called_once()
            view.run()
            self.assertEqual(len(view.exception), 0)
            self.assertEqual(len(view.error), 0)
            self.assertEqual(len(view.metric), 1)
            self.submit(view)
        self.assertEqual(len(view.exception), 0)
        self.assertEqual(len(view.error), 0)
        self.assertTrue(
            any("Recovered fixture answer" in mark.value for mark in view.markdown)
        )
        self.assertEqual(drivers.call_count, 2)
        self.assertEqual(clients.call_count, 2)
        engines.assert_called_once()
        engine.ask.assert_called_once()
        engine.stats.assert_called_once()
        healthy_driver.close.assert_not_called()
        client.close.assert_not_called()

    def test_failed_engine_never_runs_stats_or_search_on_submission(self):
        view = self.page()
        with (
            patch(
                "neo4j.GraphDatabase.driver",
                side_effect=ValueError("PRIVATE_URI_SENTINEL"),
            ) as drivers,
            patch("graphrag.GraphRAG.ask") as ask,
            patch("graphrag.GraphRAG.stats") as stats,
        ):
            view.run()
            self.submit(view)
            view.button[0].click().run()  # Example-button autorun also cannot search.
        self.assertEqual(len(view.exception), 0)
        self.assertEqual(len(view.error), 1)
        self.assertEqual(len(view.status), 0)
        self.assertEqual(
            drivers.call_count, 3
        )  # One bounded factory attempt per page run.
        ask.assert_not_called()
        stats.assert_not_called()
        displayed = "\n".join(
            element.value for group in (view.error, view.caption) for element in group
        )
        self.assertNotIn("PRIVATE_", displayed)

    def test_real_driver_rejects_malformed_uris_without_crashing_the_page(self):
        for uri in ("https://fixture.invalid", "not-a-driver-uri"):
            with self.subTest(uri=uri):
                st.cache_resource.clear()
                st.cache_data.clear()
                view = self.page(NEO4J_URI=uri)
                with patch("google.genai.Client") as client:
                    view.run()  # Actual Neo4j driver URI parser, no database/network fixture.
                self.assertEqual(len(view.exception), 0)
                self.assertEqual(len(view.error), 1)
                self.assertIn("initializ", view.error[0].value.lower())
                client.assert_not_called()

    def test_cleanup_failure_does_not_mask_original_or_skip_other_resource(self):
        source = (
            Path(__file__).with_name("app.py").read_text()
            + """
try:
    get_engine()
except ValueError:
    st.success('Original initialization error preserved')
"""
        )
        view = AppTest.from_string(source)
        view.secrets.update(
            {
                "NEO4J_URI": "bolt://fixture.invalid",
                "NEO4J_PASSWORD": "fixture-only",
                "GEMINI_API_KEY": "fixture-only",
                "OPENROUTER_MODEL": "paid-model-not-allowed",
            }
        )
        driver, client = Mock(), Mock()
        driver.close.side_effect = RuntimeError("PRIVATE_DRIVER_CLOSE_SENTINEL")
        client.close.side_effect = RuntimeError("PRIVATE_CLIENT_CLOSE_SENTINEL")
        with (
            patch("neo4j.GraphDatabase.driver", return_value=driver),
            patch("google.genai.Client", return_value=client),
        ):
            view.run()
        self.assertEqual(len(view.exception), 0)
        self.assertEqual(len(view.error), 1)
        self.assertEqual(len(view.success), 1)
        self.assertIn("Original initialization error preserved", view.success[0].value)
        self.assertEqual(driver.close.call_count, 2)
        self.assertEqual(client.close.call_count, 2)

    def test_real_sdk_client_is_closed_after_engine_configuration_failure(self):
        from google import genai

        real_client_factory = genai.Client
        if not hasattr(real_client_factory, "close"):
            self.skipTest("This SDK has no public client close method")
        created = []

        def create_client(*args, **kwargs):
            client = real_client_factory(*args, **kwargs)
            original_close = client.close
            self.addCleanup(original_close)
            client.close = Mock(wraps=original_close)
            created.append(client)
            return client

        driver = Mock()
        view = self.page(OPENROUTER_MODEL="paid-model-not-allowed")
        with (
            patch("neo4j.GraphDatabase.driver", return_value=driver),
            patch("google.genai.Client", side_effect=create_client),
        ):
            view.run()
        self.assertEqual(len(view.exception), 0)
        self.assertEqual(len(view.error), 1)
        self.assertEqual(len(created), 1)
        created[0].close.assert_called_once()
        driver.close.assert_called_once()

    def test_client_without_public_close_does_not_prevent_driver_cleanup(self):
        driver, client = Mock(), Mock(spec=[])
        view = self.page(OPENROUTER_MODEL="paid-model-not-allowed")
        with (
            patch("neo4j.GraphDatabase.driver", return_value=driver),
            patch("google.genai.Client", return_value=client),
        ):
            view.run()
        self.assertEqual(len(view.exception), 0)
        self.assertEqual(len(view.error), 1)
        driver.close.assert_called_once()

    def test_missing_configuration_still_warns_without_creating_resources(self):
        cases = [
            {"NEO4J_URI": ""},
            {"NEO4J_PASSWORD": ""},
            {"GEMINI_API_KEY": "", "OPENROUTER_API_KEY": ""},
        ]
        for config in cases:
            with self.subTest(config_fields=list(config)):
                st.cache_resource.clear()
                st.cache_data.clear()
                view = self.page(**config)
                with (
                    patch("neo4j.GraphDatabase.driver") as driver,
                    patch("google.genai.Client") as client,
                ):
                    view.run()
                self.assertEqual(len(view.exception), 0)
                self.assertEqual(len(view.error), 0)
                self.assertEqual(len(view.warning), 1)
                driver.assert_not_called()
                client.assert_not_called()

    def test_openrouter_only_configuration_does_not_create_gemini_client(self):
        view = self.page(GEMINI_API_KEY="", OPENROUTER_API_KEY="fixture-only")
        driver, engine = Mock(), self.healthy_engine()
        with (
            patch("neo4j.GraphDatabase.driver", return_value=driver) as drivers,
            patch("google.genai.Client") as client,
            patch("graphrag.GraphRAG", return_value=engine) as engines,
        ):
            view.run()
            view.run()
        self.assertEqual(len(view.exception), 0)
        self.assertEqual(len(view.error), 0)
        client.assert_not_called()
        drivers.assert_called_once()
        self.assertIsNone(engines.call_args.args[1])
        driver.close.assert_not_called()

    def test_stats_reacquisition_failure_remains_optional(self):
        source = (
            Path(__file__).with_name("app.py").read_text()
            + """
get_engine.clear()
graph_stats.clear()
if graph_stats() is None:
    st.success('Optional statistics unavailable')
"""
        )
        view = AppTest.from_string(source)
        view.secrets.update(
            {
                "NEO4J_URI": "bolt://fixture.invalid",
                "NEO4J_PASSWORD": "fixture-only",
                "GEMINI_API_KEY": "fixture-only",
            }
        )
        driver, client, engine = Mock(), Mock(), self.healthy_engine()
        with (
            patch(
                "neo4j.GraphDatabase.driver",
                side_effect=[driver, ValueError("PRIVATE_URI_SENTINEL")],
            ),
            patch("google.genai.Client", return_value=client),
            patch("graphrag.GraphRAG", return_value=engine),
        ):
            view.run()
        self.assertEqual(len(view.exception), 0)
        self.assertEqual(len(view.error), 0)
        self.assertEqual(len(view.success), 1)

    def test_optional_statistics_failure_does_not_disable_search(self):
        view = self.page()
        driver, client, engine = Mock(), Mock(), self.healthy_engine()
        engine.stats.side_effect = RuntimeError("PRIVATE_STATS_SENTINEL")
        with (
            patch("neo4j.GraphDatabase.driver", return_value=driver),
            patch("google.genai.Client", return_value=client),
            patch("graphrag.GraphRAG", return_value=engine),
        ):
            view.run()
            self.submit(view)
        self.assertEqual(len(view.exception), 0)
        self.assertEqual(len(view.error), 0)
        engine.ask.assert_called_once()
        self.assertTrue(
            any("Recovered fixture answer" in mark.value for mark in view.markdown)
        )
        driver.close.assert_not_called()
        client.close.assert_not_called()


if __name__ == "__main__":
    unittest.main()
