# QA evidence: bounded Neo4j retrieval

## Scope

This verification covers the bounded-result fix only. It is not a full application penetration test, production load benchmark, or guarantee that arbitrary Cypher is safe.

## Local verification performed

- Default discovery: 94 tests discovered, 88 passed, 6 optional live tests skipped because no integration endpoint was configured.
- The 6 live tests were then run against a real disposable Neo4j 5.26.0 with each of Python drivers 5.20.0 and 6.4.1: all 12 executions passed.
- The same cypher-shell connectivity command used by CI passed against the disposable server.
- Changed Python files passed isolated Ruff E4,E7,E9,F checks. git diff --check passed.
- Seeded randomized QA covered 200 nested-data cases, testing acceptance at the exact UTF-8 JSON byte boundary and rejection one byte below it.

## Verified behaviors

- A real UNION query returns 76 records without the application budget; the bounded reader returns 50.
- A small LIMIT and parameter values are preserved.
- A real collect() larger than the collection budget is rejected; repeated failures do not strand transactions or prevent the next read.
- Oversized UTF-8 payloads are rejected on the actual driver.
- Node, relationship-endpoint, and path exports match Record.data(); properties that the driver does not export are not incorrectly charged to the output budget.
- The server enforces the requested transaction timeout. This test overrides the timeout to 0.1 seconds to exercise the real failure quickly; the unit suite separately asserts that the production default passed to begin_transaction is 20 seconds.
- Cursor failure after the first row is tested offline: no partial result is sent to the answer model, neither Cypher nor answer generation is retried, and both contexts are closed.
- Oversized strings/maps/collections, nesting depth, aggregate visited-value count, JSON escaping, array separators, empty results, and trusted vocabulary reads are covered.

## Isolation and cleanup

Local tests ran as a non-root dynamic user, without production credentials. The real database was reachable only on loopback inside a private network namespace with no external network access. Source files were read-only; disposable state stayed in the QA scratch directory. The process group was stopped and its database directory removed after the run. No host Neo4j listener or system service was left running.

The local runtime used Python 3.14.9 and a standalone Java 21 runtime. CI uses the repository's Python 3.12 environment. The dedicated neo4j-integration job starts its own Neo4j service and repeats the live suite for both pinned driver versions. Remote CI must be checked after publication; this document alone does not establish a GitHub run's status.

## Remaining limits

The output checks happen after driver hydration of a record/batch and do not impose a hard wire-size, process-RSS, or database transaction-memory limit. Database memory settings and least-privilege read-only access remain necessary. The server transaction timeout is not a global LLM/provider/network deadline. Production Aura, real LLM calls, and public UI load tests were not performed for this fix.
