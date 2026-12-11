# Snapshot re-import — hard QA

Base: `ef35d07dea6cb91252dd99dd451fedb8b272d3cf` (PR #12 merged). Scope: the active `ingest.py` → `graph_store.import_coins()` write path. No production import/migration was run.

## Reproduction and correction

A real disposable Neo4j 5.26.0 reproduced the defect before implementation: after importing old then new data for one ID, all five old coin relationships remained in addition to the new ones. The failing assertion listed stale `ISSUED_BY`, `MINTED_AT`, `STRUCK_UNDER`, `HAS_MOTIF`, and `LISTED_IN` targets. A second RED/GREEN case reproduced stale dynasty links when a present shared ruler changed dynasty or supplied no dynasty. Offline RED/GREEN tests also established rejection of ambiguous duplicate coin snapshots and conflicting shared-ruler dynasty assignments before any schema/data writes.

The fixed parameterized batch query removes importer-owned outgoing coin relationships and rebuilds them from that coin's normalized snapshot. Pattern comprehensions inside updating `FOREACH` preserve the outer row for empty collections and avoid subquery-scope version/deprecation issues. Deletes and replacement writes use the same transaction.

## Ownership and operational boundaries

- Only supplied coin IDs are updated. The importer replaces their outgoing five schema relationship types, not incoming edges or unrelated relationship types.
- Target nodes are retained, even if they become orphaned. Other coins and their own edges remain. No automatic orphan pruning or full-catalogue deletion occurs.
- Managed edges are recreated, including unchanged targets: their internal relationship IDs and any custom properties on those managed edges are not preserved. Custom relationship types and unrelated node properties are not replaced wholesale.
- A present ruler's dynasty is global metadata for that ruler ID, shared by every linked coin. A changed dynasty replaces the prior edge; a present ruler with `dynasty=None` clears it. A ruler omitted from the snapshot is not globally altered merely because one coin stops linking to it.
- All normalized records in one import must agree on each present ruler's dynasty ID or absence. Ambiguous assignments, including present-vs-absent conflicts, are rejected before writes across all batches. Duplicate coin IDs are also rejected by the direct importer, matching the JSON loader's existing unique-ID requirement.
- Atomicity is **per batch**, not per catalogue. If a later batch fails, already committed earlier batches remain. Schema creation is separate. This patch does not add import concurrency scheduling, database memory limits, vocabulary-cache invalidation, or production data cleanup.
- Existing stale links are corrected only when the affected records are re-imported using the fixed code. Opening/merging this patch does not itself run an import.

## Executed author-run evidence

All project execution ran unprivileged with read-only code/dependencies, no production secrets, isolated networking, and resource/time limits. The live server used disposable state in its own network namespace, bound to private loopback, and was stopped/removed in finally.

- Immutable base suite: **152 discovered / 145 passed / 7 optional live skips**.
- Patched default suite: **167 discovered / 149 passed / 18 optional live skips** (the original 7 retrieval tests plus 11 new importer tests).
- The full opt-in live suite ran on real Neo4j **5.26.0**, with drivers **6.4.1 and 5.20.0**: **18 tests passed per driver, 36 executions, no skips**. These include the retained 7 retrieval tests and the 11 importer tests, not 36 distinct new tests.
- Importer coverage includes all managed coin links, changed/cleared shared dynasty, missing optional data, duplicate-edge cleanup, repeated idempotent imports, repeated shared rulers, multiple/empty collections and processed counts, Unicode/query-looking parameter values, preservation of peers/shared nodes/custom/incoming edges, real server batch failure, visible replacement followed by explicit rollback, and the actual CLI JSON-load/import/close path.
- Four offline input-contract tests cover conflicting global ruler snapshots across batch boundaries and within one coin, duplicate coin snapshots, consistent repeated metadata, empty input, and input immutability.
- Baseline-aware Ruff `--isolated --select E9,F,I,S,B,UP`: **3 pre-existing findings, 0 introduced findings** on the changed Python paths; compared by rule/message/source fingerprints with identical import-root discovery.

The CI live job now runs both integration modules with its existing two-driver matrix. Its remote outcome is a separate exact-head check, not inferred from these local results. No paid inference API or production database was used. This is correctness/rollback QA, not an import throughput benchmark or an all-server-version compatibility claim.

## Reproduce safely

```sh
python -m unittest -v
# Only against the dedicated disposable QA database, never production:
NEO4J_TEST_URI=bolt://127.0.0.1:17687 python -m unittest -v test_query_budgets_integration test_reimport_integration
```

The live tests reject other endpoints, create uniquely named fixtures, and remove only their own fixture data. The ordinary suite skips fixture-writing tests unless the opt-in endpoint is configured.
