import os
import tempfile
import unittest
from pathlib import Path

from settings import load_settings


class SettingsTests(unittest.TestCase):
    def test_environment_overrides_toml_without_exposing_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "secrets.toml"
            path.write_text(
                'NEO4J_URI = "neo4j+s://from-file.databases.neo4j.io"\n'
                'GEMINI_API_KEY = "file-key"\n'
                'GEMINI_FALLBACK_MODELS = ["gemini-3.5-flash-lite"]\n'
                'OPENROUTER_API_KEY = "router-file-key"\n',
                encoding="utf-8",
            )
            env = {"NEO4J_URI": "neo4j+s://from-env.databases.neo4j.io", "OPENROUTER_MODEL": "openrouter/free"}
            config = load_settings(env=env, secrets_path=path, streamlit_secrets={"GEMINI_API_KEY": "cloud-key"})
        self.assertEqual(config.neo4j_uri, "neo4j+s://from-env.databases.neo4j.io")
        self.assertEqual(config.gemini_api_key, "cloud-key")
        self.assertEqual(config.gemini_model, "gemini-3.8-flash")
        self.assertEqual(config.gemini_fallback_models, ("gemini-3.5-flash-lite",))
        self.assertEqual(config.openrouter_model, "openrouter/free")
        self.assertTrue(config.llm_ready)
        self.assertNotIn("cloud-key", repr(config))
        self.assertNotIn("router-file-key", repr(config))

    def test_missing_values_are_reported_by_name_only(self):
        config = load_settings(env={}, secrets_path="/missing/secrets.toml", streamlit_secrets={})
        self.assertEqual(set(config.missing_graph), {"NEO4J_URI", "NEO4J_USERNAME", "NEO4J_PASSWORD"})
        self.assertEqual(config.neo4j_database, "")
        self.assertEqual(config.missing_gemini, ["GEMINI_API_KEY"])
        self.assertFalse(config.llm_ready)
        self.assertNotIn("password", repr(config).lower())

    def test_openrouter_alone_enables_natural_language_search_without_leaking_key(self):
        config = load_settings(
            env={},
            secrets_path="/missing/secrets.toml",
            streamlit_secrets={"OPENROUTER_API_KEY": "private-router-token"},
        )
        self.assertTrue(config.llm_ready)
        self.assertFalse(config.gemini_ready)
        self.assertNotIn("private-router-token", repr(config))


if __name__ == "__main__":
    unittest.main()
