# Lettering import/search — hard QA

Base: `77e1a42f7e1c4b09139419f20c51f96508922d11` (PR #13 merged). Scope: the active catalogue normalization/import contract and the active GraphRAG prompt/projection. No production import, migration, or deployed-UI verification was performed for this patch.

## RED/GREEN evidence and correction

- The first normalization regression failed with `None != 'ΙΟΥΛΙΑ\nΔΟΜΝΑ'`: the two side inscriptions were absent from the normalized payload and `search_text`.
- A real disposable Neo4j test then failed because both `Coin.obverse_lettering` and `Coin.reverse_lettering` remained absent even after importing the newly normalized payload. The fixed batch query explicitly assigns both properties.
- Separate RED/GREEN prompt tests exposed the default coin projection omitting both fields and the previous blanket English-only rule. The prompt now includes both returned fields and tells generation to retain inscriptions in their original script instead of translating them. Separate-context review also identified three few-shot examples with the old projection; a follow-up RED/GREEN assertion now covers all example projections and the examples were aligned.

`normalise_coin()` reads `obverse.lettering` / `reverse.lettering` through the existing text-conversion helper, returns `obverse_lettering` / `reverse_lettering`, and includes both in `search_text`. It does not conflate inscriptions with side descriptions. Internal Unicode characters, case, combining marks, punctuation, and line breaks are retained; outer whitespace follows the existing `.strip()` convention. Missing/null text becomes an empty string. A subsequent full import updates or clears old inscription values and rebuilds the search text without retaining removed terms.

## Executed author-run results

All repository execution used an unprivileged resource-bounded sandbox, read-only source/dependencies, no production secrets, and isolated networking. Live Neo4j state was disposable/private-loopback only and was stopped/removed in finally.

- Baseline full suite: **167 discovered / 149 passed / 18 optional live skips**.
- Patched full suite: **184 discovered / 158 passed / 26 optional live skips**.
- **9 new offline tests** cover normalization, default/example projections, original-script instruction, optional/malformed sides, existing dictionary conversion, the string `0`, input immutability, file/wrapper/batch payloads, and 100 deterministic Unicode fixture samples.
- **8 new live tests** cover persistence, update/clear/search-text cleanup, case-insensitive inscription-only searches through the real read helper, complete `ask()` retrieval and grounded-prompt transfer, literal/query-looking Unicode data, explicit transaction rollback, retained retrieval budgets and connection recovery, and actual CLI file/import/client-close paths.
- Full opt-in CI-equivalent suite on Neo4j **5.26.0**, with drivers **6.4.1 and 5.20.0**: **26 passed per driver / 52 executions / no skips**. This includes the retained 18 live cases, not 52 distinct new tests.
- A supplementary private-catalogue suite ran **3 cases per driver / 6 executions / no skips**: repeated complete imports, changed-then-empty relationships, and direct raw-source-to-stored lettering checks for every record. It ran only on a private empty database. Neither the catalogue nor credentials are part of the repository/PR.
- Baseline-aware Ruff `--isolated --select E9,F,I,S,B,UP`: **8 pre-existing findings before/after, 0 introduced findings** on the changed Python paths. The deterministic nonsecurity fuzz generator has a local, explained S311 suppression; it is not used for credentials or cryptography.

The full `ask()` integration uses a deterministic local provider fake, not live inference. It proves stored inscriptions reach returned coin maps and the grounded-answer prompt; it does not prove a live model will always generate the intended query or answer. Existing framework warnings are distinct from test failures.

## Boundaries

- No change to graph edge ownership, per-batch atomicity, orphan retention, provider routing, card/context merging, vocabulary-cache recovery, or result budgets.
- The new fields remain subject to existing query-result/context limits. Very large inscriptions can be rejected by those limits rather than silently bypassing them.
- The working database was not rewritten. Existing records need a separately authorized re-import with the merged implementation to guarantee current values for these fields.
- Remote CI must be checked for the exact published head separately from the local evidence above; separate-context AI static review is not human review or an independent test rerun.

## Reproduce safely

```sh
python -m unittest -v test_lettering
python -m unittest -v
# Dedicated disposable QA endpoint only, never production:
NEO4J_TEST_URI=bolt://127.0.0.1:17687 python -m unittest -v test_query_budgets_integration test_reimport_integration test_lettering_integration
```
