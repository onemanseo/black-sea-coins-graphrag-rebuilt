# Black Sea Numismatics Explorer

An independent implementation authored from scratch for this repository. It is not a fork and does not import code from the earlier repository.

## Current scope

The app runs locally with either a private Numista-shaped export at `data/coins.json` or an explicitly labeled three-record synthetic fallback. Search and issuer/composition filters work without API keys or a database. The user-provided 189-record export is kept locally and excluded from Git by `.gitignore`; it is not redistributed in this public repository.

For local personal use, place your authorized export at `data/coins.json`. Records link back to Numista and retain image-credit text where supplied. Numista API/licensing terms must be reviewed before operating this data as a public service or persisting it in a hosted graph.

## Run

```sh
python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
streamlit run app.py
```

## Not yet implemented

This prototype is not a parity replacement for the separate GraphRAG application. A 189-record catalogue file is available in this local checkout but is intentionally git-ignored; it was not present in the original repository. Neo4j, Gemini, and hosting credentials remain unavailable. Graph ETL, grounded natural-language querying, and public deployment are still unimplemented.

## Provenance

Fresh project history and code; no fork, cherry-pick, or copied source files. Commits are recorded under the authenticated GitHub account identity that publishes them. Synthetic records are clearly identified as such.
