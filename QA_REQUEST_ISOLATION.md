# QA evidence: request-local GraphRAG state

## Scope and implementation

This fixes the shared cached-engine callback/diagnostic/fallback-model race. Public ask() allocates a shallow private worker snapshot, shares only existing client/resource references and the coordinator vocabulary loader, and executes the pipeline on that worker. The pipeline only reads the shared vocabulary contents. Each returned GraphRAGResult carries its own diagnostics; callers must not use a cached engine's last_* fields as a user's request state.

No global pipeline lock serializes independent searches. Configuration mutation and direct concurrent calls to internal generation helpers are not supported. Other audit findings, including vocabulary cache recovery policy and provider response parsing, are separate work.

## Reproduction and regression proof

- Before implementation, a deterministic A/B event schedule reproduced provider events arriving in the wrong request's callback.
- Seven targeted tests were also run against the immutable pre-fix source at commit 79f4b8611d06d71dd8b52f1b5a4feacac2df5696. All seven failed with assertion failures, not harness errors. They cover callback crossover, failed-request model attribution, fallback reason, Gemini fallback-model mutation, retained callbacks, reentrant calls, and callback-failure cleanup.
- The same contracts pass with the worker-isolated implementation.

## Local verification performed

- Default discovery: 107 tests, 100 pass and 7 optional live tests skipped when no disposable endpoint is configured.
- Twelve dedicated isolation tests pass, including 50 batches of 12 overlapping requests (600 requests) synchronized with barriers. Both rows/answers and callback/provider/model ownership are checked.
- Overlapping cold-cache requests and a progress-listener exception after the provider has responded are also tested; the coordinator remains free of request diagnostics and a later request succeeds.
- Weak-reference/GC tests show that success and provider failure do not leave a request's listener reachable from the cached coordinator.
- A callback failure does not alter the coordinator callback or poison a later healthy request.
- A nested ask does not overwrite the outer request's callback/result.
- The vocabulary cache is populated on the coordinator and reused by later workers instead of being lost or reloaded per completed request.
- All 7 live integration tests passed on a real disposable Neo4j 5.26.0 with each driver version, 5.20.0 and 6.4.1 (14 executions).
- The new live case overlaps eight full ask calls through a shared real Neo4j driver with a two-connection pool. Provider responses are deterministic local fakes. Each request keeps its own real database rows, answer, model attribution, and progress events; the coordinator remains free of request diagnostics/callbacks afterward.
- Changed Python files pass isolated Ruff E4,E7,E9,F; git diff --check passes.

## Isolation and limitations

Tests run as a non-root dynamic user without production credentials. Live Neo4j runs on private loopback inside a network namespace with no external network access; binaries/source are read-only, state is disposable scratch data, and the server/process group and state are removed after the run. CI repeats the live suite with Python 3.12 and both pinned driver versions. Local runs used Python 3.14.9.

No paid/external LLM calls, production Aura queries, browser-session load test, or production performance benchmark was performed. The tests guard row/answer ownership but do not claim that the original bug had already leaked database results; the original demonstrated defect concerned callbacks and diagnostics. Remote CI must be checked separately after publication.
