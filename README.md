# Ancient Black Sea Coins — Knowledge Graph & GraphRAG

This rebuilt repository runs the same Streamlit UI and GraphRAG search flow as the original Black Sea Coins project. It has its own Git history and its source-code button points to this repository.

## Search and interface

The sidebar shows the author card, architecture graph, Neo4j screenshot, and live graph counts. The main panel shows four example questions, a question form, progress, the generated Cypher and raw Neo4j rows, a grounded answer, and linked coin cards. The layout and visible copy follow the original `black-sea-coins-graphrag` app.

Search uses Gemini to translate a natural-language question into Cypher using the graph schema and live vocabulary. If Gemini has an invalid key, is overloaded, out of quota, times out, or its model is unavailable, the app falls back to OpenRouter. The default free model is `nvidia/nemotron-3-ultra-550b-a55b:free`, tested with a full-size Cypher prompt and a grounded-answer prompt; reasoning is disabled for this model to minimize latency. It then tries other free text models and `openrouter/free` when a model is temporarily rate-limited, down, or returns no usable text. The app also rotates on a model-specific OpenRouter `404` (the provider may not expose that model to a particular key), while `401`/`403` still stop immediately. If no model can answer, diagnostics identify the attempted OpenRouter model rather than falsely showing Gemini. The same rotation covers the grounded-answer call and works without a Gemini key. OpenRouter is used only when `OPENROUTER_API_KEY` is configured; `OPENROUTER_MODEL` may select another `:free` model or the `openrouter/free` router, but paid model IDs are rejected. **If `OPENROUTER_MODEL` is explicitly set in Streamlit Secrets, that override takes precedence over the new fast default; remove the override or change it to the new model to get the speed improvement.** Authentication and non-retryable request failures show their error code instead of falsely claiming that every free model is down. Free models can be rate-limited or unavailable; their exact availability changes. The query is checked for write clauses and capped at 50 rows, then executed with Neo4j read routing. Neo4j syntax errors may be passed back for one correction attempt. A second model call writes an answer from the retrieved rows only. The generated query and raw rows are visible for verification. This reproduces the original workflow; it does not guarantee that any model answer is infallible. Use a read-only Neo4j account for defense in depth.

The `planner_pipeline.py`, `search_plan.py`, `gemini_service.py`, and `graph_store.py` files retain the rebuilt project's earlier parameterized search implementation for reference and existing tests; the public `app.py` uses `graphrag.py`. `graph_store.py` also backs the active `ingest.py` catalogue importer.

## Provider response failures

On an HTTP-success OpenRouter response, JSON syntax/Unicode decoding errors and interpreter JSON-parser limit failures are converted to a retryable `OpenRouterError` with a static message. The normal finite free-model rotation then applies to both Cypher generation and grounded answers. If every model fails during Cypher generation, the search stops without asking the LLM to correct Cypher; if answer generation exhausts its models, retrieved facts remain available through `rows`/`coins` with `answer_error` set.

The decoding guard is scoped to `json.load()` only: HTTP 400/401/403 remain terminal, and unrelated configuration errors are not mislabeled as malformed JSON. Malformed response bodies, question text, and credentials are not included in the normalized error or progress message. This does not add a response-size cap or a whole-pipeline deadline.

## Query safety

The query guard scans strings and backtick-quoted identifiers separately so quotes inside an identifier cannot conceal a write clause. It accepts only read-query prefixes, rejects write clauses (including `INSERT`), and fails closed on unclosed delimiters, comments outside literals/identifiers, statement separators, Unicode escape sequences, and backslash escapes inside identifiers. Literal Unicode text is supported. These restrictions are intentional: unsupported syntax should trigger query correction rather than uncertain interpretation.

This is a conservative application check, **not a full Cypher parser or an authorization boundary**. Use a database-enforced read-only Neo4j account restricted to the catalogue data. Read routing alone is not write authorization.

### Retrieval budgets

Generated queries are read through a streaming cursor in one explicit read transaction, rather than eagerly materializing every record. Consumption stops after **50 rows across the entire result**, including `UNION` branches. The final textual `LIMIT` remains an optimization, not the enforcement boundary. Unconsumed work is discarded when the read transaction is rolled back on context exit; there is no automatic managed-transaction retry loop.

Every read requests a **20-second server-side transaction timeout** and uses a fetch size of 50. Returned data is limited to **256 KiB of UTF-8 JSON** (`json.dumps(..., ensure_ascii=False, default=str)`, including array separators). Before recursive `Record.data()` conversion, source values are checked for oversized strings/maps/collections, at most **1,000 items per collection**, **16 levels of nesting**, and **10,000 visited values per read**. Nodes, relationship endpoints, and paths are checked according to the driver's export shape. A byte/value-budget failure or transaction-timeout error stops the search without Cypher self-correction or sending partial results to the answer model. Trusted vocabulary queries have a separate 1,000-row cap per category, with the same byte/value/time budgets.

These are application retention/conversion budgets, **not a hard database-memory or process-RSS limit**. Neo4j may compute an aggregation, and the driver may hydrate a record or fetched batch, before the application can inspect it. Configure database transaction-memory limits and least-privilege access as well. The server transaction timeout is not a wall-clock deadline for the whole LLM/provider pipeline or network operations.

## Concurrent searches

The Streamlit-cached `GraphRAG` is a coordinator, not a mutable request session. Every public `ask()` call creates a lightweight private worker. Progress callbacks, provider/model diagnostics, fallback reasons, and Gemini fallback-model selection are assigned only on that worker. The completed or failed request does not leave its UI callback on the coordinator; read diagnostics from the returned `GraphRAGResult`, not the cached engine's `last_*` fields.

Workers reuse the database driver, the LLM client transport, and the coordinator's vocabulary loader/cache. The pipeline treats cached vocabulary as read-only; it is not rebuilt for each completed request. Do not mutate engine configuration or call internal generation helpers concurrently with `ask()`. No global pipeline lock serializes independent searches: overlapping calls and nested calls have separate workers.

Request-isolation QA uses deterministic events/barriers rather than scheduling sleeps, covers provider and database failures, nested calls, callback cleanup, and model fallback, and runs 50 batches of 12 overlapping requests. The live integration suite also overlaps eight full `ask()` calls through one real Neo4j driver with a two-connection pool; LLM responses remain deterministic local fakes, not paid API calls.

## Re-importing catalogue snapshots

The importer replaces the five outgoing schema relationship types for each supplied coin ID, including clearing links when optional lists become empty. Shared nodes, other coins, incoming links, and unrelated relationship types remain; orphan nodes are not pruned. Managed edges are recreated, so their internal relationship IDs/custom properties are not retained. A present ruler's dynasty is shared global metadata: changing or clearing it updates that ruler, while rulers absent from the snapshot remain untouched. Conflicting dynasty assignments across the input and duplicate coin IDs are rejected before writes. Replacement is atomic per batch, not across the whole catalogue. No import is automatically run by merging this code. See [re-import QA](QA_REIMPORT.md) for precise ownership, rollback behavior, and live evidence.

## Lettering fields

The active importer stores `obverse.lettering` / `reverse.lettering` as `Coin.obverse_lettering` / `Coin.reverse_lettering` and includes them in `search_text`. Inscriptions remain in their original script, independently of side descriptions; internal line breaks and Unicode spelling are preserved while outer whitespace follows the existing text-normalization convention. Missing/null text becomes an empty string, so a later full re-import clears old values. The default coin projection includes both properties for grounded answers, and the generation instructions do not translate inscriptions into English. Existing database records require a separately authorized re-import after the fix is merged. See [lettering QA](QA_LETTERING.md) for reproduction and limits.

## Repeated coin-card context

Rows for the same coin retain all distinct sibling context values in first-seen order. Overlapping lists are deduplicated without mutating raw rows; scalar context remains scalar until multiple values or a list are encountered. Structured metadata remains structured, and booleans, integers, and floats are not conflated. The first coin projection and coin order are unchanged; raw rows, not merged card columns, supply the grounded answer. See [context aggregation QA](QA_COIN_CONTEXT.md) for reproduction and boundaries.

## Vocabulary-cache recovery

Optional vocabulary failures do not abort a search. A failed/partial load is used only for that request and is not published to the shared cache; a later search retries all vocabulary categories. A fully successful bounded load is reused, including valid empty categories. Cypher correction does not repeat a failed metadata load inside the same search. This is failure recovery, not periodic refresh: successful snapshots retain the existing cache lifetime and per-query row/result caps. See [vocabulary-cache QA](QA_VOCABULARY_CACHE.md) for concurrency, UI, and live recovery checks.

## Run

```sh
python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
cp .streamlit/secrets.toml.example .streamlit/secrets.toml
# Fill in NEO4J_URI, NEO4J_USERNAME, NEO4J_PASSWORD, and
# GEMINI_API_KEY and/or OPENROUTER_API_KEY.
streamlit run app.py
```

Configure the same values in Streamlit Community Cloud's app Secrets for a cloud deployment. `GEMINI_MODEL` and `NEO4J_DATABASE` are optional. The graph must already be populated. Local secrets and the Numista-shaped `data/coins.json` export are Git-ignored; do not commit them. The app does not search local files. The sidebar source button always targets this rebuilt repository, even if an old `GITHUB_URL` secret remains.

The original app's LinkedIn and video links are placeholders until real `LINKEDIN_URL` and `VIDEO_URL` values are set in Secrets. The original deployed URL may require Streamlit authentication; the public appearance cannot be verified through an unauthenticated browser when it redirects to login.

## Checks

```sh
python -m py_compile app.py graphrag.py planner_pipeline.py
python -m unittest -v
```

Default test discovery runs without live Neo4j or Gemini access; the 33 optional integration tests (7 retrieval, 11 re-import, 8 lettering, 4 context aggregation, and 3 vocabulary-cache tests) are skipped unless `NEO4J_TEST_URI=bolt://127.0.0.1:17687` is set. Only use that fixed endpoint for a disposable QA database: the integration suite writes and removes uniquely tagged fixtures. The `neo4j-integration` CI job starts Neo4j 5.26.0 and runs the live suite with drivers 5.20.0 and 6.4.1. It checks real UNION behavior, transaction timeout, rejected-output cleanup, Unicode payloads, and graph exports. The ordinary suite additionally checks partial cursor failures and 200 deterministic nested-data boundary cases.

Gemini output is validated before it is treated as successful: empty/whitespace-only text and incomplete completions can use the configured OpenRouter fallback, or one eligible alternate Gemini model when OpenRouter is absent. Explicit provider blocks are not bypassed by switching models, and unknown completion flags fail closed. If no usable answer is obtained after retrieval, the UI retains the Neo4j facts and reports a summary error rather than success. `test_gemini_response.py` exercises SDK response objects, a real SDK against a local HTTP fixture server, and actual Streamlit form rendering; it makes no live inference calls. See [Gemini response QA](QA_GEMINI_RESPONSE.md) for evidence and limits.

Resource-initialization failures now leave the page/search form visible with a generic configuration/retry message; raw initialization exception text is not rendered. Failed partial construction attempts resource cleanup, failed factory exceptions are not cached as unavailable engines, and optional sidebar statistics cannot abort the page. See [engine initialization QA](QA_ENGINE_INITIALIZATION.md) for reproduction, cache/cleanup boundaries, and executed checks.

A full application search still requires configured credentials and a reachable Aura database. Coin images and data originate from Numista; verify usage rights before public deployment.
