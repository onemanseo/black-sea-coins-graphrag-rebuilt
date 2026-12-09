"""Independent Black Sea numismatics explorer with deterministic offline demo mode."""
from __future__ import annotations

import os
import streamlit as st

from demo_data import DEMO

st.set_page_config(page_title="Black Sea Numismatics Explorer", page_icon="🪙", layout="wide")
st.title("🪙 Black Sea Numismatics Explorer")
st.caption("Independent from-scratch implementation · offline demonstration mode")
st.warning("Demo records below are synthetic placeholders, not research data. Connect an approved catalogue dataset and graph/API credentials before scholarly use.")

with st.sidebar:
    st.header("Explore")
    city = st.selectbox("Minting city", ["All"] + sorted({r["city"] for r in DEMO}))
    metal = st.selectbox("Metal", ["All"] + sorted({r["metal"] for r in DEMO}))
    st.divider()
    st.markdown("**Integration status**")
    st.write("Graph database:", "configured" if os.getenv("NEO4J_URI") else "not configured")
    st.write("Language model:", "configured" if os.getenv("GEMINI_API_KEY") else "not configured")

question = st.text_input("Search the demonstration catalogue", placeholder="Try: silver coins of Chersonesus")
needle = question.casefold().strip()
results = [r for r in DEMO if (city == "All" or r["city"] == city) and (metal == "All" or r["metal"] == metal) and (not needle or needle in " ".join(map(str, r.values())).casefold())]
st.subheader(f"{len(results)} demonstration record(s)")
for item in results:
    with st.container(border=True):
        st.markdown(f"**{item['title']}** · {item['city']} · {item['period']}")
        st.write(f"ID: {item['id']}  |  Metal: {item['metal']}  |  Motif: {item['motif']}  |  Reference: {item['reference']}")
        st.link_button("Open catalogue source", item["url"])

st.divider()
st.caption("This build intentionally makes no claim of parity with the original live GraphRAG system. Real catalogue coverage, Neo4j queries, model grounding, and deployment require the source dataset and authorized service configuration.")
