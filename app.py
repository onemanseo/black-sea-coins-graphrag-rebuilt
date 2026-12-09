"""Black Sea coins GraphRAG interface, styled after the original portfolio app."""
from __future__ import annotations

import importlib
import inspect
import os
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import streamlit as st

import gemini_service as gemini_service_module
import graphrag as graphrag_module
import settings as settings_module
from graph_store import create_driver, get_graph_stats

_required_setting_fields = {
    "gemini_fallback_models", "openrouter_api_key", "openrouter_model", "llm_ready",
}
if not _required_setting_fields.issubset(getattr(settings_module.Settings, "__dataclass_fields__", {})):
    settings_module = importlib.reload(settings_module)

# Streamlit can retain imported helper modules across a script rerun/deploy.
# Reload only when an older module lacks the current timeout/progress APIs.
gemini_module_reloaded = False
if (
    getattr(gemini_service_module, "CLIENT_HTTP_TIMEOUT_MS", None) != 60_000
    or getattr(gemini_service_module, "CLIENT_CALL_TIMEOUT_SECONDS", None) != 60
    or getattr(gemini_service_module, "CLIENT_CACHE_VERSION", None) != "quota-fallback-one-planner-call-v1"
    or not hasattr(gemini_service_module, "PlannerProvider")
    or not hasattr(gemini_service_module, "plan_question_with_fallback")
):
    gemini_service_module = importlib.reload(gemini_service_module)
    gemini_module_reloaded = True
if (
    gemini_module_reloaded
    or "on_step" not in inspect.signature(graphrag_module.run_graph_search).parameters
    or "planner_providers" not in inspect.signature(graphrag_module.run_graph_search).parameters
):
    graphrag_module = importlib.reload(graphrag_module)
create_client = gemini_service_module.create_client
run_graph_search = graphrag_module.run_graph_search

st.set_page_config(
    page_title="Black Sea Coins · GraphRAG",
    page_icon="🪙",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Keep the original desktop sidebar proportions; Streamlit retains its normal
# collapsed sidebar behavior on smaller screens.
st.markdown(
    """
    <style>
    @media (min-width: 900px) {
      section[data-testid="stSidebar"][aria-expanded="true"] {
        width: 440px !important;
        min-width: 440px !important;
        max-width: 440px !important;
      }
    }
    </style>
    """,
    unsafe_allow_html=True,
)

GITHUB_URL = "https://github.com/onemanseo/black-sea-coins-graphrag-rebuilt"
DEFAULT_LINKS = {
    # These are the same destinations currently configured by the original app.
    # Replace the placeholders in Streamlit Secrets when real profile URLs are ready.
    "LINKEDIN_URL": "https://www.linkedin.com/in/your-profile",
    "VIDEO_URL": "https://www.loom.com/share/your-video-id",
}

try:
    cloud_secrets = dict(st.secrets)
except Exception:
    cloud_secrets = {}

settings = settings_module.load_settings(streamlit_secrets=cloud_secrets)


def optional_url(name: str) -> str:
    value = cloud_secrets.get(name) or os.environ.get(name) or DEFAULT_LINKS[name]
    return str(value).strip()


@st.cache_resource(show_spinner=False)
def cached_driver(uri: str, username: str, password: str) -> Any:
    return create_driver(uri, username, password)


@st.cache_resource(show_spinner=False)
def cached_gemini(api_key: str, client_version: str) -> Any:
    return create_client(api_key)


STATS_CACHE_VERSION = "seven-node-labels"

@st.cache_data(ttl=3600, show_spinner=False)
def cached_graph_stats(_driver: Any, database: str, cache_version: str) -> dict[str, int]:
    return get_graph_stats(_driver, database)


driver = None
graph_error: str | None = None
if settings.graph_ready:
    try:
        driver = cached_driver(settings.neo4j_uri, settings.neo4j_username, settings.neo4j_password)
    except Exception as exc:
        graph_error = type(exc).__name__

client = None
gemini_error: str | None = None
if settings.gemini_ready:
    try:
        client = cached_gemini(settings.gemini_api_key, gemini_service_module.CLIENT_CACHE_VERSION)
    except Exception as exc:
        gemini_error = type(exc).__name__

planner_providers = []
if client is not None:
    for model_name in dict.fromkeys((settings.gemini_model, *settings.gemini_fallback_models)):
        planner_providers.append(
            gemini_service_module.PlannerProvider(
                "Gemini",
                model_name,
                lambda question_text, selected_model=model_name: gemini_service_module.plan_question(
                    client, selected_model, question_text
                ),
            )
        )
if settings.openrouter_api_key:
    planner_providers.append(
        gemini_service_module.PlannerProvider(
            "OpenRouter",
            settings.openrouter_model,
            lambda question_text: gemini_service_module.plan_question_openrouter(
                settings.openrouter_api_key, settings.openrouter_model, question_text
            ),
        )
    )

SCHEMA_DOT = """
digraph G {
  rankdir=LR; bgcolor="transparent";
  node [shape=box, style="rounded,filled", fontname="Helvetica", fontsize=11,
        color="#9a6b1f", fillcolor="#fbf6ec"];
  edge [fontname="Helvetica", fontsize=9, color="#7a7a7a"];
  Coin [fillcolor="#f1dfb8"];
  Coin -> Issuer [label="ISSUED_BY"];
  Coin -> Mint [label="MINTED_AT"];
  Coin -> Ruler [label="STRUCK_UNDER"];
  Ruler -> Dynasty [label="BELONGS_TO_DYNASTY"];
  Coin -> CatalogRef [label="LISTED_IN"];
  Coin -> Tag [label="HAS_MOTIF"];
}
"""

TITLE = "Ancient Black Sea Coins — Knowledge Graph & GraphRAG"
SUBTITLE = (
    "Ask in plain language (English, Russian or any other). A configured model creates a validated search plan, "
    "Neo4j returns the matching records, and the app builds the result summary without a second model call. "
    "Every coin links to Numista for verification."
)
EXAMPLES = [
    "Show gold and silver coins of Olbia weighing more than 2 grams",
    "Find all coins of Tyra under Commodus depicting Herakles or Athena (RPC Online IV.1)",
    "Which Severan dynasty coins carry the 'Deer or cervid' motif tag?",
    "Find coins listed as Anokhin 222 and show their concordance in other catalogues",
]

with st.sidebar:
    st.markdown("### 👤 Author")
    st.markdown(
        "**Senior SEO & AI Search Architect**  \n"
        "20 years in search, information architecture and structured data — "
        "now building Knowledge Graphs and GraphRAG for AI search (GEO)."
    )
    st.link_button("💻 View Source Code on GitHub", GITHUB_URL, width="stretch")
    st.link_button("🔗 LinkedIn", optional_url("LINKEDIN_URL"), width="stretch")
    st.link_button("🎬 90-sec video walkthrough", optional_url("VIDEO_URL"), width="stretch")

    st.markdown("### 🧭 Architecture")
    st.markdown(
        "1. Raw Numista JSON → entity normalisation  \n"
        "2. **Neo4j AuraDB** knowledge graph (7 labels · 6 relations)  \n"
        "3. Configured LLM chain → validated plan → fixed, read-only Cypher  \n"
        "4. Neo4j facts and a local result summary — no second LLM request"
    )
    st.graphviz_chart(SCHEMA_DOT, width="stretch")

    graph_image = Path(__file__).parent / "assets" / "severan_dynasty_query.png"
    if graph_image.is_file():
        st.image(
            str(graph_image),
            width="stretch",
            caption="Neo4j: Severan dynasty → rulers → coins → motifs (hover → ⛶ to enlarge)",
        )

    if driver:
        try:
            stats = cached_graph_stats(driver, settings.neo4j_database, STATS_CACHE_VERSION)
        except Exception as exc:
            stats = {}
            st.caption(f"Graph statistics unavailable ({type(exc).__name__}).")
        if stats:
            st.markdown("### 📊 Graph")
            columns = st.columns(2)
            for index, (label, count) in enumerate(sorted(stats.items(), key=lambda item: -item[1])):
                columns[index % 2].metric(label, count)

st.title(f"🪙 {TITLE}")
st.markdown(SUBTITLE)

if graph_error:
    st.warning(f"Neo4j connection failed ({graph_error}). Check the Aura instance and configured secrets.")
elif not settings.graph_ready:
    st.warning("Set NEO4J_URI, NEO4J_USERNAME and NEO4J_PASSWORD in Streamlit Secrets to enable graph search.")

if gemini_error:
    st.warning(f"Gemini client initialization failed ({gemini_error}); another configured provider may still be used.")
if not settings.llm_ready:
    st.warning("Set GEMINI_API_KEY or OPENROUTER_API_KEY in Streamlit Secrets to enable natural-language search.")

if "question" not in st.session_state:
    st.session_state.question = ""

st.caption("Try an example")
example_columns = st.columns(2)
for index, example in enumerate(EXAMPLES):
    if example_columns[index % 2].button(example, key=f"example-{index}", width="stretch"):
        st.session_state.question = example
        st.session_state.autorun = True
        st.rerun()

with st.form("graph-search"):
    question = st.text_input(
        "Your question",
        key="question",
        placeholder="e.g. Bronze coins of Tyra struck under Septimius Severus",
    )
    submitted = st.form_submit_button("Search the graph", type="primary")

should_search = (submitted or st.session_state.pop("autorun", False)) and bool(question.strip())


def _safe_coin_image(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    parsed = urlparse(value)
    if parsed.scheme == "https" and parsed.hostname == "en.numista.com":
        return value
    return None


def _year(value: Any) -> str:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return ""
    return f"{abs(number)} BC" if number < 0 else f"{number} AD"


def _period(row: dict[str, Any]) -> str:
    start, end = _year(row.get("min_year")), _year(row.get("max_year"))
    if start and end and start != end:
        return f"{start} – {end}"
    return start or end or "Date unknown"


def _as_display_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return [str(item) for item in value if item not in (None, "")]
    return [str(value)] if str(value).strip() else []


def render_coin(row: dict[str, Any]) -> None:
    with st.container(border=True):
        images = [
            _safe_coin_image(row.get("obverse_image")),
            _safe_coin_image(row.get("reverse_image")),
        ]
        images = [url for url in images if url]
        if images:
            image_columns = st.columns(len(images))
            for column, url in zip(image_columns, images):
                column.image(url, width="stretch")

        title = row.get("title") or "Untitled coin"
        st.markdown(f"**{title}**")
        facts = [_period(row)]
        if row.get("issuer"):
            facts.append(str(row["issuer"]))
        if row.get("composition"):
            facts.append(str(row["composition"]))
        if row.get("weight") not in (None, ""):
            facts.append(f"{row['weight']} g")
        if row.get("size") not in (None, ""):
            facts.append(f"⌀ {row['size']} mm")
        st.caption(" · ".join(facts))

        for label, key in (
            ("Motifs", "tags"),
            ("References", "references"),
            ("Mints", "mints"),
            ("Rulers", "rulers"),
            ("Dynasties", "dynasties"),
        ):
            values = _as_display_list(row.get(key))
            if values:
                st.caption(f"**{label}:** {', '.join(values)}")

        descriptions = [
            str(value)
            for value in (row.get("obverse_description"), row.get("reverse_description"))
            if value
        ]
        if descriptions:
            st.caption(" · ".join(descriptions))
        credits = [
            str(value)
            for value in (row.get("obverse_copyright"), row.get("reverse_copyright"))
            if value
        ]
        if credits:
            st.caption("Image credit: " + ", ".join(sorted(set(credits))))

        url = row.get("url")
        if isinstance(url, str) and url.startswith("https://en.numista.com/"):
            st.link_button(f"↗ Open on Numista #{row.get('id')}", url, width="stretch")


if should_search:
    if not driver or not planner_providers:
        st.warning("Graph search is unavailable until Neo4j and at least one LLM provider are configured.")
    else:
        result: dict[str, Any] | None = None
        current_stage = {"label": "Starting the GraphRAG pipeline"}
        with st.status("GraphRAG search in progress…", expanded=True) as status:
            def report_step(message: str) -> None:
                parts = message.split(" · ")
                current_stage["label"] = " · ".join(parts[1:-1]) if len(parts) > 2 else message
                status.write(message)

            try:
                run_result = run_graph_search(
                    question.strip(),
                    client,
                    driver,
                    settings.gemini_model,
                    settings.neo4j_database,
                    on_step=report_step,
                    planner_providers=planner_providers,
                )
                result = run_result
                status.update(
                    label=f"Search complete in {run_result['duration_seconds']:.1f}s",
                    state="complete",
                    expanded=False,
                )
            except Exception as exc:
                status.write(f"Pipeline stopped during: {current_stage['label']}")
                status.update(
                    label=f"Could not answer — {current_stage['label']}",
                    state="error",
                    expanded=True,
                )
                st.error(
                    f"Search failed ({type(exc).__name__}). Check Neo4j and configured model providers."
                )
                detail = str(exc)
                for sensitive_value in (
                    settings.neo4j_password,
                    settings.gemini_api_key,
                    settings.openrouter_api_key,
                    settings.neo4j_uri,
                    question.strip(),
                ):
                    if sensitive_value:
                        detail = detail.replace(sensitive_value, "[redacted]")
                if detail:
                    st.caption(f"Diagnostic: {type(exc).__name__}: {detail[:240]}")

        if result is not None:
            rows = result["results"]
            with st.expander("Show search plan, generated Cypher and raw Neo4j data"):
                st.markdown("**Validated structured search plan**")
                st.json(result["plan"], expanded=False)
                st.markdown("**Read-only, parameterized Cypher**")
                st.code(result["query"], language="cypher")
                st.json(result["parameters"], expanded=False)
                st.caption(
                    f"{len(rows)} rows · planner: {result['provider_used']} / {result['model_used']}"
                    + (f" · fallback used: {result['fallback_count']}" if result["fallback_count"] else "")
                )
                st.json(rows[:50], expanded=False)

            if rows:
                st.subheader("Search summary")
                st.markdown(result["answer"])
                st.caption("The summary uses retrieved graph records only. Verify each coin through its linked Numista record.")
                st.subheader(f"Coins found ({len(rows)})")
                result_columns = st.columns(3)
                for index, row in enumerate(rows[:50]):
                    with result_columns[index % 3]:
                        render_coin(row)
            else:
                st.info("The graph returned no records for this query.")
