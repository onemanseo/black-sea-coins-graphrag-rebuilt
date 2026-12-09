# Black Sea Numismatics Explorer

An independent implementation authored from scratch for this repository. It is not a fork and does not import code from the earlier repository.

## Current scope

The app runs locally in an explicitly labeled offline demonstration mode. Its three records are synthetic UI fixtures; they are not historical coin data. Search and city/metal filters work without API keys or a database.

## Run

```sh
python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
streamlit run app.py
```

## Not yet implemented

This prototype is not a parity replacement for the separate GraphRAG application. The original catalogue export is not present in the source repository, and no Neo4j, Gemini, or hosting credentials were provided. Real catalogue coverage, grounded natural-language querying, ETL, and public deployment remain blocked until the data source/license and service configuration are supplied and verified.

## Provenance

Fresh project history and code; no fork, cherry-pick, or copied source files. Commits are recorded under the authenticated GitHub account identity that publishes them. Synthetic records are clearly identified as such.
