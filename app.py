"""Black Sea numismatics explorer with private local mode and Neo4j/Gemini search."""
from __future__ import annotations

import streamlit as st

from demo_data import DEMO, load_catalog
from gemini_service import create_client
from graph_store import create_driver, get_graph_stats
from graphrag import run_graph_search
from settings import load_settings


def _render_coin(row: dict) -> None:
    with st.container(border=True):
        issuer = row.get("issuer") or row.get("city") or "Unknown issuer"
        start, end = row.get("min_year"), row.get("max_year")
        if start is None:
            start, end = row.get("period", "Date unknown"), ""
        elif end is not None and end != start:
            start, end = f"{start} to {end}", ""
        st.markdown(f"**{row.get('title') or 'Untitled coin'}** · {issuer} · {start}{end}")
        details = [f"Numista N#{row.get('id')}"]
        for label, key in (("Composition", "composition"), ("Weight", "weight"), ("Size", "size")):
            if row.get(key) not in (None, ""):
                details.append(f"{label}: {row[key]}")
        for label, key in (("Motifs", "tags"), ("References", "references")):
            value = row.get(key) or row.get("motif" if key == "tags" else "reference")
            if value:
                details.append(f"{label}: {', '.join(map(str, value)) if isinstance(value, list) else value}")
        st.write(" | ".join(details))
        images = [row.get("obverse_image"), row.get("reverse_image")]
        images = [u for u in images if isinstance(u, str) and u.startswith("https://")]
        if images:
            cols = st.columns(len(images))
            for col, image in zip(cols, images):
                col.image(image, width="stretch")
        descriptions = [x for x in (row.get("obverse_description"), row.get("reverse_description")) if x]
        if descriptions:
            st.caption(" · ".join(descriptions))
        credits = row.get("image_credits") or [row.get("obverse_copyright"), row.get("reverse_copyright")]
        credits = [str(x) for x in credits if x]
        if credits:
            st.caption("Image credit: " + ", ".join(sorted(set(credits))))
        url = row.get("url")
        if isinstance(url, str) and url.startswith("https://en.numista.com/"):
            st.link_button("Open Numista record", url)


st.set_page_config(page_title="Black Sea Numismatics Explorer", page_icon="🪙", layout="wide")
st.title("🪙 Black Sea Numismatics Explorer")
GITHUB_URL = "https://github.com/onemanseo/black-sea-coins-graphrag-rebuilt"

try:
    cloud_secrets = dict(st.secrets)
except Exception:
    cloud_secrets = {}
settings = load_settings(streamlit_secrets=cloud_secrets)

@st.cache_resource(show_spinner=False)
def cached_driver(uri: str, username: str, password: str):
    return create_driver(uri, username, password)

@st.cache_resource(show_spinner=False)
def cached_gemini(api_key: str):
    return create_client(api_key)


driver = None
graph_error = None
if settings.graph_ready:
    try:
        driver = cached_driver(settings.neo4j_uri, settings.neo4j_username, settings.neo4j_password)
    except Exception as exc:
        graph_error = type(exc).__name__

client = cached_gemini(settings.gemini_api_key) if settings.gemini_ready else None
local_records = load_catalog()
if not local_records:
    local_records = DEMO
    using_demo = True
else:
    using_demo = False

with st.sidebar:
    st.link_button("View source code on GitHub", GITHUB_URL)
    st.divider()
    st.header("Connections")
    st.write("Neo4j:", "connected" if driver else ("configured, connection failed" if graph_error else "not configured"))
    st.write("Gemini:", "configured" if client else "not configured")
    if graph_error:
        st.caption(f"Neo4j returned {graph_error}; credentials were not printed.")
    if driver:
        try:
            stats = get_graph_stats(driver, settings.neo4j_database)
            st.caption(f"Graph: {stats['coins']} coins · {stats['issuers']} issuers · {stats['rulers']} rulers")
        except Exception as exc:
            st.caption(f"Connected, but graph stats failed ({type(exc).__name__}).")
    st.divider()
    st.header("Local catalogue")
    if using_demo:
        st.caption("No local export found; showing synthetic examples.")
    else:
        st.caption(f"Private local export loaded: {len(local_records)} records.")
    issuer_options = sorted({r["city"] for r in local_records})
    composition_options = sorted({r["metal"] for r in local_records})
    issuer_filter = st.selectbox("Issuer", ["All"] + issuer_options)
    composition_filter = st.selectbox("Composition", ["All"] + composition_options)

st.subheader("GraphRAG search")
if driver and client:
    st.info("Your question and up to 20 retrieved records are sent to Gemini for a validated search plan and grounded summary. Check the data-use terms for your Gemini API tier before sending restricted catalogue content; store=False controls interaction persistence, not all service data-use terms.")
    st.warning("If this Neo4j database contains Numista export data, keep the app private unless you have permission to expose the stored catalogue to third parties.")
    with st.form("graphrag-search"):
        question = st.text_input("Ask about the coins", placeholder="For example: show silver coins from Olbia before 300 BC")
        submitted = st.form_submit_button("Search graph")
    if submitted:
        try:
            result = run_graph_search(question, client, driver, settings.gemini_model, settings.neo4j_database)
            rows = result["results"]
            st.markdown(result["answer"])
            st.caption("The model summary is based on retrieved records. Verify details in the linked source records below.")
            st.subheader(f"{len(rows)} matching graph record(s)")
            for row in rows:
                _render_coin(row)
        except Exception as exc:
            st.error(f"Search failed ({type(exc).__name__}). Check the configured model/API and Neo4j connection; secret values were not shown.")
elif settings.graph_ready and not driver:
    st.warning("Neo4j settings are present but the database connection could not be verified. Check URI, user, password, database status, and network access.")
elif driver and not client:
    st.warning("Neo4j is connected. Add GEMINI_API_KEY to enable natural-language graph search.")
else:
    st.info("Add Neo4j and Gemini secrets to enable GraphRAG. The local catalogue search below works independently.")

st.divider()
st.subheader("Local catalogue search")
local_query = st.text_input("Search local records", placeholder="Try a ruler, motif, catalogue reference, or description")
needle = local_query.casefold().strip()
local_results = [
    row for row in local_records
    if (issuer_filter == "All" or row["city"] == issuer_filter)
    and (composition_filter == "All" or row["metal"] == composition_filter)
    and (not needle or needle in " ".join(str(v) for v in row.values()).casefold())
]
st.caption(f"{len(local_results)} {'synthetic demonstration' if using_demo else 'local catalogue'} record(s)")
for row in local_results[:50]:
    _render_coin(row)
if not using_demo:
    st.caption("This local export is excluded from Git. Do not deploy a service that exposes stored catalogue data unless you have confirmed the applicable rights.")
