# Ancient Black Sea Coins — Knowledge Graph & GraphRAG

Independent implementation with a fresh Git history. The Streamlit UI follows the original portfolio layout: author and project links, architecture diagram and Neo4j screenshot in the sidebar; natural-language graph search in the main panel. There is no local-catalogue or demo-search panel.

Search flow: Gemini converts the question to a constrained JSON filter plan; the app validates it and builds fixed, read-only, parameterized Cypher; Neo4j returns matching coin records; Gemini summarizes only the retrieved evidence. The status box streams each phase with elapsed time; Gemini calls have a 60-second deadline and automatic retries are disabled so a long 429 `Retry-After` cannot leave the search spinning. The model never emits executable Cypher. Queries use the existing Aura labels `Coin`, `Issuer`, `Mint`, `Ruler`, `Dynasty`, `CatalogRef`, and `Tag`, including `LISTED_IN` and `HAS_MOTIF` relationships.

## Data and access

The supplied Numista-shaped export is kept locally at `data/coins.json`, ignored by Git, and absent from the public repository. The Streamlit app does not search local files: it queries the already populated Aura graph. Do not commit the export or credentials.

The app returns graph records to visitors and sends the question to Gemini for planning; up to 20 retrieved records are also sent for a grounded summary. Requests set `store=false`, which does not replace the data-use terms of the selected Gemini API tier. The app has no user login. Keep it private unless you have permission to expose the graph and its catalogue data to the public.

Coin results retain their Numista N#, source link, and available image credits. Images are displayed only from HTTPS `en.numista.com` URLs.

## Configure Streamlit Secrets

In Streamlit Community Cloud, open the app's settings and add the TOML entries from `.streamlit/secrets.toml.example`:

- Required: `NEO4J_URI`, `NEO4J_USERNAME`, `NEO4J_PASSWORD`, `GEMINI_API_KEY`.
- Optional: `NEO4J_DATABASE`, `GEMINI_MODEL`, `LINKEDIN_URL`, `VIDEO_URL`.
- The GitHub button is intentionally fixed to this rebuilt repository.

For local development, copy the example to `.streamlit/secrets.toml`; that real-values file is ignored by Git. Never paste credentials into chat or commit them.

The original app currently uses placeholder LinkedIn and Loom destinations (`your-profile` and `your-video-id`). Replace them with real URLs in Streamlit Secrets when available.

## Run and import

```sh
python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
streamlit run app.py
```

The existing Aura database is used directly; no re-import is needed to run the app. If you intentionally need to import the local export into a private personal graph, validate first and then use the explicit confirmation flag:

```sh
python ingest.py data/coins.json --dry-run
python ingest.py data/coins.json --confirm-private-personal-use
```

Do not import or publicly expose Numista-derived data without confirming the applicable rights. The import is batched and idempotent for unchanged records; there is no wipe/reset command.

## Checks

```sh
python -m py_compile app.py settings.py gemini_service.py search_plan.py graph_store.py graphrag.py ingest.py
python -m unittest -v
```

Tests cover the original-style Streamlit layout, graph labels and counts, settings, data normalization, parameterized read-only Cypher, planning, and evidence-grounded answers. CI uses fake clients; live requests use the credentials configured in Streamlit.

## Provenance

Fresh project history and code; no fork or cherry-pick. The sidebar source link points to this repository.
