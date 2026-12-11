# Coin-card context aggregation QA

## Scope and reproduction

Base: `4af8882e79c9ab3b6bd1d0d10469bcbcd1a0cdf5`.
The selected audit defect is loss of distinct sibling context when multiple result rows contain the same coin. The original implementation overwrote the context field on each row. A regression with rulers A, B, A reproduced the loss: actual `["Ruler A"]`, expected `["Ruler A", "Ruler B"]`.

`collect_coins()` now keeps first-seen unique context values per coin and column. An existing list or multiple distinct scalar values produce a list; a single scalar stays scalar. Lists are flattened only one level; nested records/lists remain whole values. Dictionary key order is not identity. Structural keys retain type distinctions, including `False`, `0`, and `0.0`; bytes and bytearrays remain their original display types. NaN values deduplicate as one numeric missing-value representation. Original values are not stringified to build display context.

The first coin projection and coin ordering remain unchanged (the existing generated `context` field remains reserved). Existing empty-column filtering and top-level coin-map recognition are unchanged. This does not add recursive coin discovery or merge differing coin properties. The aggregation does not mutate raw rows; it does not promise deeply detached copies of every nested value. Sibling columns are independent display summaries, not a reconstruction of row-to-row relationships. Grounded answer generation continues to consume original rows, preserving ruler/reference pairings there.

Indexes and output are local to the call. Union size is bounded by the values already retrieved, with no new lossy card cap; an aggregate may exceed a single input collection's size. Retrieval budgets remain enforced at the database read boundary. No vocabulary-cache behavior, import logic, production data, or model policy is changed.

## Author-run verification

- Baseline offline suite: 184 discovered, 158 passed, 26 optional integration skips.
- Patched offline suite: 202 discovered, 172 passed, 30 optional integration skips; no failures/errors.
- New offline module: 14 tests, including the actual Streamlit form and public `GraphRAG.ask()` success/failed-summary paths. Raw rows and grounded-prompt associations remain intact.
- Additional cases: overlapping/scalar lists, duplicate values, nested metadata, dictionary ordering, empty fields, false/zero distinctions, binary values, NaN, multiple coins/aliases, first-projection compatibility, input immutability during aggregation, repeated calls, 5,000 retained values, and 100 deterministic nested-value cases checked against a separate equality oracle.
- Real Neo4j 5.26.0: all 30 integration tests passed with each driver, 5.20.0 and 6.4.1. Four new test definitions cover relationship-backed context, the complete ask boundary, real SDK temporal/spatial/binary/nested hydration, and a 2,000-value union from two budget-compliant collections. Matrix repetitions are not additional test definitions.
- Same baseline-aware Ruff rules (`E9,F,I,S,B,UP`): 31 pre-existing findings, 31 current, zero introduced fingerprints. New test files pass these rules.
- Added-line static scan: no credential-literal, shell-injection, eval/exec, unsafe-deserialization, or SQL-formatting matches. Test keys/passwords are fake fixtures.

The original regression was RED before the correction. Hard QA also reproduced bool/number conflation in the first merge attempt, an unhashable-bytearray failure in an intermediate structural index, and duplicate NaN display entries; each has a passing regression after correction. The live minimum-driver run emits a dependency deprecation warning on Python 3.14, not an application test failure.

Tests ran without production secrets, as a dynamic unprivileged user with read-only source mounts and filesystem/resource restrictions. Offline tests had no external network. Live QA used a disposable Neo4j in the same private loopback network namespace, then removed its temporary state. LLM inference was replaced by deterministic fixture responses; no real inference quality or deployed UI is claimed.

## Reproduce

```sh
python -m unittest -v test_coin_context
python -m unittest -v
# Only against a disposable, unauthenticated QA database at this fixed endpoint:
NEO4J_TEST_URI=bolt://127.0.0.1:17687 python -m unittest -v \
  test_query_budgets_integration test_reimport_integration \
  test_lettering_integration test_coin_context_integration
```

The CI integration job runs the same live modules for both driver versions. Separate-context AI review and exact-head remote CI are reported in the PR; author-run results above are not an independent reviewer rerun. Publishing, merging, and deployment remain separate operations. No production re-import is needed for this read-path correction.
