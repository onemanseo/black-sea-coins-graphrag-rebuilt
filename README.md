# Black Sea Numismatics Explorer

Independent implementation with a fresh Git history; not a fork. The Streamlit sidebar source link points to this repository. Gemini emits a constrained JSON filter plan; the app validates it and builds fixed, read-only, parameterized Cypher. Queries use the existing Aura graph schema: `Coin`, `Issuer`, `Mint`, `Ruler`, `Dynasty`, `CatalogRef`, and `Tag`, including `LISTED_IN` and `HAS_MOTIF` relationships. Imported catalogue metadata is upserted; there is no wipe/reset command.

## Data and rights boundary

The 189-record Numista-shaped export supplied by the user is available only in the local working copy at `data/coins.json`. `.gitignore` excludes it, and it is not present in the public Git history. It contains third-party catalogue descriptions and credited images. Do not copy it to GitHub or expose a database populated from it to an unauthenticated public app unless the applicable rights explicitly permit that. The local/private workflow below is intended for private personal use. A public deployment needs an approved data license or a compliant non-persistent/API-based design.

When showing records, the app retains the Numista N#, links to the source entry, and displays image-credit fields supplied in the export. The search question is sent to Gemini for planning; the question and up to 20 retrieved records are sent again for a short grounded summary. Requests set `store=false`, which avoids stored interaction state but does not replace the data-use terms of the selected Gemini API tier. Check those terms before sending restricted catalogue data; do not enter secrets or sensitive personal data into the search box.

## Configure credentials

Never put real values in Git or Telegram.

### Local run

1. Copy `.streamlit/secrets.toml.example` to `.streamlit/secrets.toml`.
2. Edit the new, ignored file and fill:
   - `NEO4J_URI`, `NEO4J_USERNAME`, `NEO4J_PASSWORD` from Aura.
   - `NEO4J_DATABASE` if Aura's credentials file specifies a database; otherwise leave it unset to use the driver's default.
   - `GEMINI_API_KEY` from Google AI Studio.
   - Keep `GEMINI_MODEL = "gemini-3.8-flash"` unless you deliberately choose another supported model.
3. Keep the attached export at `data/coins.json` on this private machine.

### Streamlit Community Cloud

After creating the Streamlit app from this repository, open its settings and paste the required TOML entries into **Secrets**. Do not upload `.streamlit/secrets.toml`. The ignored `data/coins.json` is intentionally absent from Cloud: the app's local-catalogue panel then shows clearly labelled synthetic examples, while GraphRAG searches the separately configured Aura database. For this deployment, that database must already contain the existing `Coin`/`CatalogRef`/`Tag` graph; no catalogue JSON needs to be committed to GitHub.

## Validate, import, and run locally

```sh
python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
python ingest.py data/coins.json --dry-run
python ingest.py data/coins.json --confirm-private-personal-use
streamlit run app.py
```

The dry run parses and summarizes the file without contacting Neo4j. The second command writes/upserts records and graph relationships; it requires working Neo4j settings and the explicit private-personal-use flag. It never prints credential values. Re-running is idempotent for unchanged records.

## Checks

```sh
python -m py_compile app.py settings.py gemini_service.py search_plan.py graph_store.py graphrag.py ingest.py
python -m unittest -v
```

Tests exercise settings precedence, data normalization/credits, parameterized read-only query construction, prompt planning and evidence summarization using fake clients. A live Neo4j/Gemini check requires your own credentials and is not run in CI.

## Known limits

- GraphRAG requires a successful import and working Neo4j and Gemini credentials.
- The user-provided catalogue remains local/ignored; CI and the public clone use synthetic fallback data.
- Public hosting with a persistent Numista-derived graph is not enabled by default and requires rights review.
- No production credentials were supplied to the agent; the app has not been tested against the user's live Aura instance or Gemini account.

## Provenance

Fresh project history and code; no fork, cherry-pick or copied source files. Commits are recorded under the authenticated GitHub account identity that publishes them.
