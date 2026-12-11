# Gemini completion validation — hard QA

Scope: the active `GraphRAG` provider path, not the retained legacy service. Base: `1a05735b670384284e338b49511cc3bf9df5f969` (PR #10 merged). This patch addresses unusable Gemini completions; it does not fix engine initialization, ingestion, card merging, vocabulary-cache recovery, dependency pinning, or application-wide deadlines.

## Reproduction and behavior

An immutable base export, using actual Google SDK response objects and a mocked external boundary, produced:

```json
{"answer":"","error":null,"answer_error":null,"provider":"Gemini","fallback_calls":0,"rows":[{"n":1}]}
```

The first public-`ask()` regression failed on the base behavior: `'' != 'Recovered grounded answer'`. A second RED/GREEN regression demonstrated that `MAX_TOKENS` visible partial text was previously accepted as complete. Explicit prompt/finish/rating blocks and the Streamlit error-rendering branch were also tested before their corresponding corrections.

- Empty/non-string/whitespace-only text is a normalized `GeminiResponseError`, not successful generation.
- `MAX_TOKENS` and missing/unspecified completion status on a candidate are incomplete output. They can use the configured OpenRouter chain, or one eligible alternate Gemini model if OpenRouter is absent. An empty response does not trigger application-level busy retries or Cypher self-correction.
- Explicit prompt blocks, blocked safety ratings, and known safety/recitation/privacy finish reasons are terminal. Unknown/unsupported completion flags fail closed too; they cannot silently authorize provider rotation.
- Gemini attempt diagnostics remain request-local. A failing alternate model's completion error is not hidden behind the primary model's earlier empty response.
- If query generation fails, no search read runs. If summarization fails after retrieval, rows and coin cards remain available with `answer_error`; the UI does not report `Done`.
- Normalized completion errors do not include raw finish flags, provider response text, prompt-block messages, thought text, tool arguments, or the user's question. Existing unrelated provider/network exceptions are not comprehensively sanitized by this patch.

## Executed author-run evidence

All project execution used an unprivileged systemd sandbox, read-only source/dependencies, no production secrets, restricted networking, and resource/runtime limits.

- Immutable base suite: **122 discovered; 115 passed; 7 optional live Neo4j tests skipped**.
- Patched full suite: **140 discovered; 133 passed; the same 7 optional live Neo4j tests skipped**.
- **18 additional test definitions**, with parameterized cases covering missing candidates/content, empty parts, blank/Unicode whitespace, thought-only and tool-only output, multiple candidates, preserved normal text, truncated/incomplete completions, explicit/unknown block flags, provider exhaustion, actual Streamlit form execution, and request-local diagnostic preservation.
- The Google SDK's HTTP transport and JSON decoding were exercised against a temporary loopback HTTP fixture server. The real SDK decoded valid Cypher followed by an empty completion; the active pipeline then used the mocked OpenRouter response. This is **not live Gemini inference**. The server and SDK client were closed after execution.
- Four focused compatibility tests passed with `google-genai==1.0.0` in a separate dependency target, in addition to the current-SDK full run. This is not a full minimum-version test matrix. The older SDK warns that `LANGUAGE` is unknown; the application rejects the unsupported completion rather than accepting partial text.
- Baseline-aware Ruff (`--isolated --select E9,F,I,S,B,UP`, same repository working directory): **8 existing findings before and after; 0 introduced findings**. Pre-existing issues were not bundled into this fix.
- Existing Streamlit bare-mode/cache warnings remain. Deliberate SDK tool-only/multiple-candidate fixtures can emit SDK warnings; these are not test failures or live provider calls.

The live Neo4j matrix is retained in CI (server 5.26.0; drivers 5.20.0/6.4.1). Its remote outcome must be checked for the exact published head, separately from the local results above. No production database or inference API was used for this patch's author-run checks.

## Reproduce

```sh
python -m unittest -v test_gemini_response
python -m unittest -v
```

The loopback fixture server requires local TCP sockets; no external provider credentials are needed. Separate-context AI review and remote CI are distinct gates; passing tests alone is not a merge or deployment authorization.
