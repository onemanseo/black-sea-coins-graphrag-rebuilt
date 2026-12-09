"""Independent Black Sea numismatics explorer with local data mode."""
from __future__ import annotations

import os
import streamlit as st

from demo_data import DEMO, load_catalog

st.set_page_config(page_title="Black Sea Numismatics Explorer", page_icon="🪙", layout="wide")
st.title("🪙 Black Sea Numismatics Explorer")
records = load_catalog()
using_catalogue = bool(records)
if not using_catalogue:
    records = DEMO
    st.caption("Offline demonstration mode · synthetic records")
    st.warning("These fallback examples are synthetic, not historical coin data.")
else:
    st.caption(f"Local catalogue mode · {len(records)} records from a private file")
    st.info("Numista data is loaded from a local ignored file and is not included in this public repository.")

with st.sidebar:
    st.header("Explore")
    city = st.selectbox("Issuer", ["All"] + sorted({r["city"] for r in records}))
    metal = st.selectbox("Composition", ["All"] + sorted({r["metal"] for r in records}))
    st.divider()
    st.markdown("**Integration status**")
    st.write("Graph database:", "configured" if os.getenv("NEO4J_URI") else "not configured")
    st.write("Language model:", "configured" if os.getenv("GEMINI_API_KEY") else "not configured")

question = st.text_input("Search catalogue records", placeholder="Try: silver coins of Chersonesus")
needle = question.casefold().strip()
results = [
    row for row in records
    if (city == "All" or row["city"] == city)
    and (metal == "All" or row["metal"] == metal)
    and (not needle or needle in " ".join(str(v) for v in row.values()).casefold())
]
st.subheader(f"{len(results)} {'catalogue' if using_catalogue else 'demonstration'} record(s)")
for item in results:
    with st.container(border=True):
        st.markdown(f"**{item['title']}** · {item['city']} · {item['period']}")
        st.write(f"N# {item['id']}  |  Composition: {item['metal']}  |  Motifs: {item['motif']}  |  References: {item['reference']}")
        images = [item.get("obverse_image"), item.get("reverse_image")]
        images = [u for u in images if isinstance(u, str) and u.startswith("https://")]
        if images:
            cols = st.columns(len(images))
            for col, image in zip(cols, images):
                col.image(image, width="stretch")
        descriptions = [x for x in (item.get("obverse_description"), item.get("reverse_description")) if x]
        if descriptions:
            st.caption(" · ".join(descriptions))
        if item.get("image_credits"):
            st.caption("Image credit: " + ", ".join(item["image_credits"]))
        st.link_button("Open Numista record", item["url"])

st.divider()
st.caption("Search and filters run locally on the provided JSON. Neo4j-backed GraphRAG and Gemini answers are not implemented in this prototype; service configuration alone does not enable them.")
