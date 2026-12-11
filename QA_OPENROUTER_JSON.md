# QA evidence: malformed OpenRouter JSON fallback

## Scope

Fix 4 from the original audit. The change only normalizes exceptions from json.load(response) into a static, retryable OpenRouterError. This includes JSON syntax and Unicode decoding errors (ValueError subclasses), the integer-digit guard's ValueError, and parser RecursionError. The URL opener and other configuration logic are outside that guard. No provider list, auth-status policy, Cypher logic, database settings, or deployment behavior is changed.

## RED/GREEN evidence

The initial test reproduced the original bug: JSONDecodeError escaped the model-rotation handler instead of trying the next free model. Separate failing tests then demonstrated raw UnicodeDecodeError, integer-parser ValueError, and native JSON-stack RecursionError escaping a syntax-only guard. Each behavior passed after its narrowly scoped correction. The deep-input test uses a sufficiently deep payload rather than assuming Python's recursion-limit setting equals the native JSON decoder's stack threshold.

## Executed verification

- Default discovery: 122 tests; 115 passed and 7 optional live-Neo4j tests were skipped without a configured disposable endpoint.
- 12 new response-adapter tests cover malformed/empty/truncated syntax, invalid Unicode bytes, parser limits, invalid schema, accepted UTF encodings, both ask() stages, finite model exhaustion, retained facts, terminal HTTP status codes, unrelated ValueError propagation, and response closure.
- 3 new loopback HTTP tests exercise actual urllib request/response I/O, not a mocked urlopen: malformed Cypher response recovery, malformed answer-encoding recovery, and a terminal 403 with a malformed body.
- Model request order, successful served-model attribution, no Cypher self-correction after provider exhaustion, and no DB read when Cypher generation fails are asserted.
- Canary response/question strings and the dummy API key are absent from normalized errors/progress. Context chaining is suppressed for decoder failures.
- Existing live regressions also passed against disposable Neo4j 5.26.0 with drivers 5.20.0 and 6.4.1: 7 definitions on each driver, 14 executions. These are database/concurrency regression checks, not external OpenRouter validation.
- Changed Python files passed isolated Ruff E4,E7,E9,F and git diff --check.

## Isolation and limits

Local tests ran non-root, with read-only source and no production credentials. HTTP fixtures bind only to ephemeral private-loopback ports; no external or paid LLM call was made. Neo4j state was disposable and the server was stopped/removed after QA. Local Python was 3.14.9; remote CI uses Python 3.12 and must be checked separately after publication.

The full suite still emits existing Streamlit bare-mode warnings and HTTPError/temporary-file ResourceWarning categories. The new wire-level auth test also exercises that unchanged HTTPError path; this PR does not claim to repair HTTP-error resource handling or prove a permanent descriptor leak. Successful and decoder-rejected response contexts are explicitly verified closed.

This fix is not a response-size/memory cap, a strict JSON-schema implementation, a whole-pipeline deadline, or a verification of current external model availability. Other audit findings remain separate fixes.
