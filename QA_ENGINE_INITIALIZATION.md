# Engine initialization — hard QA

Base: `e1330e0328c400c5ac7d2b7589b76c18252642bf` (PR #11 merged). Scope: the active Streamlit resource factory and its page/sidebar callers. No ingestion, vocabulary, card-merging, provider-response, or deployment changes.

## Root cause and RED/GREEN evidence

`graph_stats()` obtained the engine before its `try`, and the main page also called `get_engine()` outside the search exception handler. A driver/client/configuration-constructor error could therefore stop page execution before the title/search form. Failed partial construction also left previously created resources open.

The initial AppTest regression failed on the original code with an uncaught fixture `ValueError` and `1 != 0` page exceptions. Two cleanup subcases then failed because the driver had zero close calls after client or engine-constructor failure. A separate cache-clear/reacquisition test demonstrated the statistics helper's unprotected factory call before that call was moved inside its `try`.

## Resulting contract

- Initialize through one guarded page-level acquisition before sidebar/search. If it fails, keep the page/form visible and display a fixed initialization message, not raw exception text. Skip sidebar stats and search when there is no engine.
- Keep exceptions visible to `st.cache_resource`: do not convert failed factory calls into cached `None`. A subsequent rerun can retry; a successfully created engine remains cached and is not prematurely closed.
- On failed construction, attempt public `close()` methods for both assigned resources. Cleanup errors do not prevent the other close attempt or replace the original initialization error. Cleanup is best effort: older Google SDK clients have no public close method, and an object whose constructor never returned cannot be closed by this caller.
- Keep optional-statistics failures nonfatal, including resource reacquisition after cache invalidation.
- Missing-configuration warnings and OpenRouter-only initialization retain their existing behavior. This patch does not change the pre-existing missing-configuration `None` cache behavior, optional-stats TTL, successful-resource shutdown ownership, or connectivity checks performed later during search.

## Executed author-run checks

Project code ran unprivileged in a resource-bounded systemd sandbox with read-only mounts, no production secrets, and isolated networking.

- Baseline: **140 discovered, 133 passed, 7 optional live Neo4j skips**.
- Patched full suite: **152 discovered, 145 passed, the same 7 optional skips**.
- Focused initialization suite: **12 passed**. It covers driver/client/engine failures, partial cleanup, failing close methods, original-error preservation, clients without public close, retry followed by successful cache reuse/search, missing configuration, OpenRouter-only mode, optional statistics, and disabled search/autorun after failed initialization.
- Actual Neo4j URI parsing was exercised with malformed schemes; no database was contacted. The current real Google SDK client was constructed with a dummy key and its actual public close method executed after engine-configuration rejection; no inference API was used.
- The full focused suite also ran with `google-genai==1.0.0` and `neo4j==5.20.0`: **11 passed, 1 skipped**, because the old SDK has no public client close method. The no-close compatibility behavior remains covered. Streamlit was the installed current version; this is not a full minimum-version matrix for all dependencies.
- Baseline-aware Ruff `--isolated --select E9,F,I,S,B,UP` on the changed Python paths: **3 pre-existing findings before/after, 0 introduced findings**, compared by rule/message/source fingerprints with identical source-root discovery.

Framework bare-mode/cache warnings are existing test-harness noise. The application does not render initialization-exception details; this is not a comprehensive third-party logging redaction change. Separate-context AI review and remote CI are additional gates, not independent test reruns or merge/deployment authorization.

## Reproduce

```sh
python -m unittest -v test_engine_initialization
python -m unittest -v
```

The retained CI Neo4j integration matrix must be verified for the exact published head separately from the local skipped optional tests above.
