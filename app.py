"""Streamlit front-end: portfolio card + interactive GraphRAG search.

Run locally:   streamlit run app.py
Secrets:       .streamlit/secrets.toml (see secrets.toml.example) or env vars.
"""

from __future__ import annotations

import os
from contextlib import suppress

import streamlit as st

from graphrag import MODEL, OPENROUTER_MODEL, GraphRAG, classify_error, format_period, image_url

# Source link is pinned to this rebuilt repository even when old Streamlit
# secrets contain a GITHUB_URL copied from the original deployment.

# --------------------------------------------------------------------------- #
# Config
# --------------------------------------------------------------------------- #
DEFAULT_LINKS = {
    "GITHUB_URL": "https://github.com/onemanseo/black-sea-coins-graphrag-rebuilt",
    "LINKEDIN_URL": "https://www.linkedin.com/in/your-profile",   # TODO: your profile
    "VIDEO_URL": "https://www.loom.com/share/your-video-id",      # TODO: 90-sec demo
}


def secret(name: str, default: str | None = None) -> str | None:
    """st.secrets first (Streamlit Cloud), then environment variables."""
    try:
        if name in st.secrets:
            return str(st.secrets[name])
    except Exception:  # no secrets.toml at all
        pass
    return os.environ.get(name, default)


st.set_page_config(
    page_title="Black Sea Coins · GraphRAG",
    page_icon="🪙",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Wider sidebar so the schema and the Neo4j screenshot are readable.
# Keyed on aria-expanded so the collapse button keeps working; phones keep the default.
st.markdown(
    """
    <style>
    @media (min-width: 900px) {
      section[data-testid="stSidebar"][aria-expanded="true"] {
        width: 440px !important; min-width: 440px !important; max-width: 440px !important;
      }
    }
    </style>
    """,
    unsafe_allow_html=True,
)

# --------------------------------------------------------------------------- #
# UI strings
# --------------------------------------------------------------------------- #
T = {
    "title": "Ancient Black Sea Coins — Knowledge Graph & GraphRAG",
    "subtitle": (
        "Ask in plain language (English, Russian or any other). Gemini (or the OpenRouter free fallback) writes a Cypher query, "
        "Neo4j returns facts, and the answer is grounded **only** in those facts — every coin links to Numista "
        "for verification."
    ),
    "examples": "Try an example",
    "ask": "Your question",
    "placeholder": "e.g. Bronze coins of Tyra struck under Septimius Severus",
    "run": "Search the graph",
    "thinking": "Translating to Cypher and querying Neo4j…",
    "expander": "Show generated Cypher query and raw data from Neo4j",
    "answer": "Answer",
    "coins": "Coins found",
    "none": "The graph returned no records for this query.",
    "error": "Could not answer",
    "engine_init_failed": "Graph search could not be initialized. Check the Neo4j and "
                          "model settings, then rerun the page to retry.",
    "config_missing": "Set Neo4j credentials and GEMINI_API_KEY or OPENROUTER_API_KEY in Streamlit secrets.",
    "errors": {
        "neo4j": "The Neo4j database is unreachable. The free AuraDB instance pauses after "
                 "3 days of inactivity — watch the video walkthrough meanwhile.",
        "gemini_busy": "The Gemini model is overloaded right now (Google-side, temporary). "
                       "Please try again in a minute.",
        "gemini_quota": "The free Gemini API quota is used up for the moment. "
                        "Please try again in a minute.",
        "gemini_model": "The configured Gemini model is not available for this API key. "
                        "Set GEMINI_MODEL in the app secrets.",
        "gemini_response": "Gemini returned empty, incomplete or unsupported output. "
                           "The response could not be used; please try again or check the model configuration.",
        "gemini_blocked": "Gemini blocked this response. Rephrase the request; "
                          "the app does not switch providers to bypass this block.",
        "gemini_key": "Gemini is unavailable (invalid or inaccessible key). Check GEMINI_API_KEY and OPENROUTER_API_KEY in app secrets.",
        "timeout": "A request timed out (model provider or Neo4j). Please try again.",
        "openrouter": "OpenRouter could not answer. Check the error code below; the app tries other free models for temporary failures.",
        "other": "Something went wrong.",
    },
    "answer_failed": "The facts below come straight from Neo4j; the AI summary could not be generated",
    "open": "Open on Numista",
    "attempts": "attempts",
}

EXAMPLES = [
    "Show gold and silver coins of Olbia weighing more than 2 grams",
    "Find all coins of Tyra under Commodus depicting Herakles or Athena (RPC Online IV.1)",
    "Which Severan dynasty coins carry the 'Deer or cervid' motif tag?",
    "Find coins listed as Anokhin 222 and show their concordance in other catalogues",
]

SCHEMA_DOT = """
digraph G {
  rankdir=LR; bgcolor="transparent";
  node [shape=box, style="rounded,filled", fontname="Helvetica", fontsize=11, color="#9a6b1f", fillcolor="#fbf6ec"];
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

# --------------------------------------------------------------------------- #
# Resources
# --------------------------------------------------------------------------- #
@st.cache_resource(show_spinner=False)
def get_engine() -> GraphRAG | None:
    # Accept both the Aura credentials-file names (NEO4J_USERNAME) and NEO4J_USER
    uri = secret("NEO4J_URI")
    user = secret("NEO4J_USERNAME") or secret("NEO4J_USER", "neo4j")
    pwd, key = secret("NEO4J_PASSWORD"), secret("GEMINI_API_KEY")
    openrouter_key = secret("OPENROUTER_API_KEY")
    if not all([uri, pwd]) or not (key or openrouter_key):
        return None
    if key:
        from google import genai
        from google.genai import types
    from neo4j import GraphDatabase

    driver = client = None
    try:
        # Fail fast instead of hanging: bounded connection and retry times.
        driver = GraphDatabase.driver(
            uri,
            auth=(user, pwd),
            connection_timeout=15,
            connection_acquisition_timeout=30,
            max_transaction_retry_time=15,
        )
        if key:
            client = genai.Client(api_key=key, http_options=types.HttpOptions(timeout=60_000))
        return GraphRAG(
            driver,
            client,
            model=secret("GEMINI_MODEL", MODEL),
            database=secret("NEO4J_DATABASE"),
            openrouter_key=openrouter_key,
            openrouter_model=secret("OPENROUTER_MODEL", OPENROUTER_MODEL) or OPENROUTER_MODEL,
        )
    except Exception:
        # A failed factory is not cached; release any resources it created.
        # Older SDK clients may lack a public close method: cleanup is best effort.
        for resource in (client, driver):
            with suppress(Exception):  # Preserve the original error; still try both resources.
                close = getattr(resource, "close", None)
                if callable(close):
                    close()
        raise


@st.cache_data(ttl=3600, show_spinner=False)
def graph_stats() -> dict[str, int] | None:
    try:
        engine = get_engine()
        return engine.stats() if engine else None
    except Exception:
        return None


# Initialize once per page run, before either sidebar statistics or search.
# Let the cache see exceptions (not a cached None), but never expose their text.
engine_init_failed = False
try:
    engine = get_engine()
except Exception:
    engine = None
    engine_init_failed = True


# --------------------------------------------------------------------------- #
# Sidebar — author card & architecture
# --------------------------------------------------------------------------- #
with st.sidebar:
    t = T

    st.markdown("### 👤 Author")
    st.markdown(
        "**Senior SEO & AI Search Architect**  \n"
        "20 years in search, information architecture and structured data — "
        "now building Knowledge Graphs and GraphRAG for AI search (GEO)."
    )
    links = {k: secret(k, v) for k, v in DEFAULT_LINKS.items()}
    links["GITHUB_URL"] = DEFAULT_LINKS["GITHUB_URL"]
    st.link_button("💻 View Source Code on GitHub", links["GITHUB_URL"], width="stretch")
    st.link_button("🔗 LinkedIn", links["LINKEDIN_URL"], width="stretch")
    st.link_button("🎬 90-sec video walkthrough", links["VIDEO_URL"], width="stretch")

    st.markdown("### 🧭 Architecture")
    st.markdown(
        "1. Raw Numista JSON → entity normalisation  \n"
        "2. **Neo4j AuraDB** knowledge graph (7 labels · 6 relations)  \n"
        "3. **Gemini Flash → OpenRouter free fallback** Text-to-Cypher (read-only, self-correcting)  \n"
        "4. Grounded answer — zero outside knowledge"
    )
    st.graphviz_chart(SCHEMA_DOT, width="stretch")
    if os.path.exists("assets/severan_dynasty_query.png"):
        st.image("assets/severan_dynasty_query.png", width="stretch",
                 caption="Neo4j: Severan dynasty → rulers → coins → motifs "
                         "(hover → ⛶ to enlarge)")

    stats = graph_stats() if engine is not None else None
    if stats:
        st.markdown("### 📊 Graph")
        cols = st.columns(2)
        for i, (label, n) in enumerate(sorted(stats.items(), key=lambda x: -x[1])):
            cols[i % 2].metric(label, n)

# --------------------------------------------------------------------------- #
# Main — GraphRAG search
# --------------------------------------------------------------------------- #
st.title(f"🪙 {t['title']}")
st.markdown(t["subtitle"])

if engine_init_failed:
    st.error(t["engine_init_failed"])
elif engine is None:
    st.warning(t["config_missing"])
elif not secret("GEMINI_API_KEY"):
    st.info("Gemini not used (no usable API key configured). OpenRouter free model is ready.")

if "question" not in st.session_state:
    st.session_state.question = ""

st.caption(t["examples"])
ex_cols = st.columns(2)
for i, ex in enumerate(EXAMPLES):
    if ex_cols[i % 2].button(ex, key=f"ex-{i}", width="stretch"):
        st.session_state.question = ex
        st.session_state.autorun = True

with st.form("ask"):
    question = st.text_input(t["ask"], key="question", placeholder=t["placeholder"])
    submitted = st.form_submit_button(t["run"], type="primary")

run = (submitted or st.session_state.pop("autorun", False)) and question.strip()


def render_coin(coin: dict) -> None:
    with st.container(border=True):
        img_cols = st.columns(2)
        for col, key in zip(img_cols, ("obverse_img", "reverse_img")):
            url = image_url(coin.get(key))
            if url:
                col.image(url, width="stretch")
        st.markdown(f"**{coin.get('title', 'Untitled')}**")
        facts = [format_period(coin.get("min_year"), coin.get("max_year"))]
        if coin.get("composition"):
            facts.append(coin["composition"])
        if coin.get("weight"):
            facts.append(f"{coin['weight']} g")
        if coin.get("size"):
            facts.append(f"⌀ {coin['size']} mm")
        st.caption(" · ".join(facts))
        for k, v in coin.get("context", {}).items():
            v = ", ".join(map(str, v)) if isinstance(v, list) else v
            st.caption(f"**{k.replace('_', ' ')}:** {v}")
        if coin.get("url"):
            st.link_button(f"↗ {t['open']} #{coin.get('id')}", coin["url"], width="stretch")


if run and engine is not None:
    import time as _time

    t0 = _time.monotonic()
    with st.status(t["thinking"], expanded=True) as status:
        try:
            result = engine.ask(question.strip(), on_step=status.write)
        except Exception as exc:  # e.g. Aura paused, network, quota
            result = None
            status.update(label=t["error"], state="error", expanded=True)
            st.error(t["errors"][classify_error(str(exc))])
            st.caption(f"`{exc}`")
        else:
            ok = not result.error and not result.answer_error
            status.update(
                label=f"{'Done' if ok else t['error']} in {_time.monotonic() - t0:.1f}s",
                state="complete" if ok else "error",
                expanded=not ok,
            )

    if result is not None:
        if result.provider == "OpenRouter" and not result.error:
            reason = result.fallback_reason.replace("gemini_", "").replace("_", " ") if result.fallback_reason else "no usable API key"
            st.info(f"Gemini not used ({reason}). OpenRouter free model is handling this search.")
        with st.expander(t["expander"]):
            st.code(result.cypher or "—", language="cypher")
            st.caption(f"{len(result.rows)} rows · {result.attempts} {t['attempts']} · provider: {result.provider or '—'} · model: {result.model}")
            st.json(result.rows[:50], expanded=False)

        if result.error:
            kind = classify_error(result.error)
            st.error(f"{t['error']}: {t['errors'][kind]}")
            st.caption(f"`{result.error[:500]}`")
        else:
            st.subheader(t["answer"])
            if result.answer_error:
                st.warning(f"{t['answer_failed']}: {t['errors'][classify_error(result.answer_error)]}")
            else:
                st.markdown(result.answer)
            if result.coins:
                st.subheader(f"{t['coins']} ({len(result.coins)})")
                grid = st.columns(3)
                for i, coin in enumerate(result.coins):
                    with grid[i % 3]:
                        render_coin(coin)
            elif not result.rows:
                st.info(t["none"])
