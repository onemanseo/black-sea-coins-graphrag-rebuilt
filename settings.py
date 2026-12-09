"""Load app credentials from env, Streamlit Cloud secrets, or local TOML."""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping


@dataclass(frozen=True)
class Settings:
    neo4j_uri: str = ""
    neo4j_username: str = ""
    neo4j_password: str = field(default="", repr=False)
    neo4j_database: str = ""
    gemini_api_key: str = field(default="", repr=False)
    gemini_model: str = "gemini-3.8-flash"
    gemini_fallback_models: tuple[str, ...] = ("gemini-3.5-flash-lite",)
    openrouter_api_key: str = field(default="", repr=False)
    openrouter_model: str = "openrouter/free"

    @property
    def missing_graph(self) -> list[str]:
        required = {
            "NEO4J_URI": self.neo4j_uri,
            "NEO4J_USERNAME": self.neo4j_username,
            "NEO4J_PASSWORD": self.neo4j_password,
        }
        return [key for key, value in required.items() if not value.strip()]

    @property
    def missing_gemini(self) -> list[str]:
        return [] if self.gemini_api_key.strip() else ["GEMINI_API_KEY"]

    @property
    def graph_ready(self) -> bool:
        return not self.missing_graph

    @property
    def gemini_ready(self) -> bool:
        return not self.missing_gemini

    @property
    def llm_ready(self) -> bool:
        return self.gemini_ready or bool(self.openrouter_api_key.strip())


def _model_list(value: object) -> tuple[str, ...]:
    if isinstance(value, str):
        items = value.split(",")
    elif isinstance(value, (list, tuple)):
        items = [str(item) for item in value]
    else:
        items = []
    return tuple(dict.fromkeys(item.strip() for item in items if item.strip()))


def load_settings(
    *,
    env: Mapping[str, str] | None = None,
    secrets_path: str | Path = ".streamlit/secrets.toml",
    streamlit_secrets: Mapping[str, object] | None = None,
) -> Settings:
    """Merge local TOML, injected Streamlit secrets, then process environment."""
    values: dict[str, object] = {}
    path = Path(secrets_path)
    if path.is_file():
        with path.open("rb") as handle:
            parsed = tomllib.load(handle)
        values.update(parsed)
    if streamlit_secrets:
        values.update(dict(streamlit_secrets))
    current_env = os.environ if env is None else env
    for key in (
        "NEO4J_URI", "NEO4J_USERNAME", "NEO4J_PASSWORD", "NEO4J_DATABASE",
        "GEMINI_API_KEY", "GEMINI_MODEL", "GEMINI_FALLBACK_MODELS",
        "OPENROUTER_API_KEY", "OPENROUTER_MODEL",
    ):
        if key in current_env:
            values[key] = current_env[key]

    def read(key: str, default: str = "") -> str:
        value = values.get(key, default)
        return str(value).strip() if value is not None else default

    return Settings(
        neo4j_uri=read("NEO4J_URI"),
        neo4j_username=read("NEO4J_USERNAME"),
        neo4j_password=read("NEO4J_PASSWORD"),
        neo4j_database=read("NEO4J_DATABASE"),
        gemini_api_key=read("GEMINI_API_KEY"),
        gemini_model=read("GEMINI_MODEL", "gemini-3.8-flash"),
        gemini_fallback_models=_model_list(
            values.get("GEMINI_FALLBACK_MODELS", ("gemini-3.5-flash-lite",))
        ),
        openrouter_api_key=read("OPENROUTER_API_KEY"),
        openrouter_model=read("OPENROUTER_MODEL", "openrouter/free"),
    )
