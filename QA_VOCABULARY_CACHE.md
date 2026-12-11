# Vocabulary-cache failure recovery QA

## Defect and scope

Base: `7b806109fac7ecdac2e414e7115989ace41a4c94`.
Previously `vocabulary()` swallowed category-read exceptions and unconditionally stored the remaining mapping, including an empty mapping. The cached engine therefore never retried categories missing after a temporary failure.

The original regression was RED: a failed first category left a six-category mapping in `engine._vocab` instead of leaving it unset. The same regression also fails against an immutable export of the base. The correction publishes the cache only when every configured category read succeeds; successful empty categories are valid. Failed loads return whatever optional data succeeded to their caller without publishing it, so a later search reloads all categories. A late failed attempt cannot replace a concurrent healthy cache.

A request keeps its one optional snapshot for initial Cypher generation and correction. A second RED/GREEN regression caught redundant metadata reads in an intermediate fix (14 instead of 7): `text_to_cypher()` now uses the worker's already-loaded snapshot when present. Direct standalone generation still obtains vocabulary when it has no snapshot. Failure does not prevent an otherwise healthy facts/answer search.

This changes failure recovery, not cache expiry. Successful snapshots retain the existing lifetime. It does not refresh after imports, add TTL/backoff/background retries, coalesce concurrent cold loads, provide a single database transaction across categories, or guarantee an uncapped complete database dictionary. Existing 1,000-row per-category and result budgets remain. Persistent failures can still require one bounded metadata-loading pass per later search. Publication is all-or-nothing for the shared mapping, not for successful optional data used inside the affected request.

## Author-run verification

- Baseline offline suite: 202 discovered, 172 passed, 30 optional live skips.
- Patched offline suite: 217 discovered, 184 passed, 33 optional live skips; no failures/errors.
- Twelve added offline definitions cover partial/total failure, successful empty graphs and null values, every category with timeout/budget/runtime errors, malformed/interrupted categories, a late failing concurrent load, search recovery and warm reuse, direct Cypher generation, and no repeated metadata loading during correction.
- A synchronized public-search regression additionally pauses request A after its initial partial-vocabulary prompt, lets request B publish a healthy cache, then forces A through Cypher correction: both A prompts retain the same partial snapshot without additional metadata reads, and the healthy shared cache survives. This addresses the separate-context reviewer's non-blocking QA suggestion.
- The actual Streamlit form submits twice against the same cached engine: first metadata loading fails without a page/search failure, then a later submission recovers and caches the dictionary. A fresh bounded child process isolates AppTest from a pre-existing smoke test's bare app import; full discovery exposed that framework-context pollution, and the final full-suite run passes without relying on filename ordering.
- Real Neo4j 5.26.0: all 33 live integration definitions passed with driver 5.20.0 and all 33 with 6.4.1. Three new cases cover real query failure followed by repair, a real retrieval-budget failure followed by smaller valid data, and complete searches recovering metadata on the same coordinator while preserving facts.
- New tests pass Ruff `E9,F,I,S,B,UP`. Baseline-aware repository lint has 31 existing findings and zero introduced fingerprints. The fixed-code UI child subprocess has an explicit local S603 suppression; no user input or shell enters its command.
- Added-line static scan covers credential literals, shell injection, eval/exec, unsafe deserialization, and SQL formatting. Fake keys/configuration and uniquely tagged QA records are the only test credentials/data.

Tests run unprivileged with read-only mounts, clean environment, resource limits, and no production credentials. Offline tests have no external network; live tests use a private loopback namespace, a disposable server, and temporary state removed afterward. Provider responses are deterministic fixture replacements, not live inference. Minimum-driver deprecation and pre-existing Streamlit bare-mode warnings are not application-test failures. Real database exceptions/budget rejection are exercised; the server itself is not stopped to simulate an availability outage.

## Reproduction

```sh
python -m unittest -v test_vocabulary_cache
python -m unittest -v
# Disposable unauthenticated QA database only, at the guarded endpoint:
NEO4J_TEST_URI=bolt://127.0.0.1:17687 python -m unittest -v \
  test_query_budgets_integration test_reimport_integration \
  test_lettering_integration test_coin_context_integration \
  test_vocabulary_cache_integration
```

The live CI driver matrix includes the new module. Separate-context AI review and exact-head remote CI are reported in the PR, independently of author-run evidence. No production import, deployment, or merge is part of this fix. An already-running engine with a cache poisoned by the old code must be recreated/restarted to adopt the changed implementation; this is not a migration of old cached objects.
