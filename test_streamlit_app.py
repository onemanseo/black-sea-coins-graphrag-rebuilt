import inspect
import unittest
from unittest.mock import patch

from streamlit.testing.v1 import AppTest


class StreamlitSmokeTests(unittest.TestCase):
    def test_app_starts_without_credentials_or_private_export(self):
        app = AppTest.from_file("app.py").run()
        self.assertEqual(len(app.exception), 0)
        self.assertEqual(len(app.title), 1)
        self.assertIn("Ancient Black Sea Coins", app.title[0].value)

    def test_original_graph_search_layout_has_no_local_catalogue_controls(self):
        app = AppTest.from_file("app.py").run()
        self.assertEqual([widget.label for widget in app.text_input], ["Your question"])
        self.assertEqual(len(app.selectbox), 0)
        self.assertIn("Search the graph", [widget.label for widget in app.button])

    def test_stale_graph_module_is_reloaded_for_progress_callback(self):
        import graphrag

        def stale_pipeline(question, client, driver, model, database, on_step=None):
            return {}

        with patch.object(graphrag, "run_graph_search", stale_pipeline):
            app = AppTest.from_file("app.py").run()

        self.assertEqual(len(app.exception), 0)
        self.assertIn("on_step", inspect.signature(graphrag.run_graph_search).parameters)
        self.assertIn("planner_providers", inspect.signature(graphrag.run_graph_search).parameters)

    def test_stale_gemini_module_is_reloaded_for_timeout(self):
        import gemini_service

        with patch.object(gemini_service, "CLIENT_HTTP_TIMEOUT_MS", 1):
            app = AppTest.from_file("app.py").run()

        self.assertEqual(len(app.exception), 0)
        self.assertEqual(gemini_service.CLIENT_HTTP_TIMEOUT_MS, 60_000)

    def test_sidebar_graph_screenshot_asset_is_present(self):
        from pathlib import Path

        self.assertTrue(Path("assets/severan_dynasty_query.png").is_file())


if __name__ == "__main__":
    unittest.main()
