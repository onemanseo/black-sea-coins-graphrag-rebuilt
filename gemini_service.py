"""Gemini structured planning and evidence-grounded answer generation."""
from __future__ import annotations

import json
from typing import Any

from search_plan import validate_plan

PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "browse_all": {"type": "boolean"},
        "groups": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "logic": {"type": "string", "enum": ["all", "any"]},
                    "filters": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "field": {"type": "string", "enum": [
                                    "issuer", "mint", "ruler", "dynasty", "motif", "catalogue",
                                    "composition", "description", "min_year", "max_year", "weight", "size",
                                ]},
                                "operator": {"type": "string", "enum": ["contains", "eq", "lt", "lte", "gt", "gte"]},
                                "value": {"type": "string"},
                            },
                            "required": ["field", "operator", "value"],
                        },
                    },
                },
                "required": ["logic", "filters"],
            },
        },
    },
    "required": ["browse_all", "groups"],
}

PLANNER_PROMPT = """You translate a user's coin-catalogue question into a JSON filter plan, never into Cypher or code.
Use only these fields: issuer, mint, ruler, dynasty, motif, catalogue, composition, description, min_year, max_year, weight, size.
Use contains or eq for text; use eq/lt/lte/gt/gte for numbers.
Use numeric year fields carefully: for coins entirely earlier than a date, filter max_year; for coins entirely later than a date, filter min_year. Year values are signed integers (for example 300 BC is -300).
The outer groups are ANDed. Within each group, logic=any means OR and logic=all means AND.
Put alternative values of one field in one any-group. Put independent constraints in separate all-groups.
For a broad request to list records, use browse_all=true and groups=[]. If the question is not a coin-catalogue request, use browse_all=false and groups=[].
Never invent values. Do not emit any fields outside the schema.
Examples:
- 'gold or silver coins of Olbia' -> one any group with composition contains Gold/Silver, plus an all group for issuer contains Olbia.
- 'rulers in the Severan dynasty' -> one all group with dynasty contains Severan.
- 'coins heavier than 8 grams' -> one all group with weight gt 8.
"""


def _output_text(response: Any) -> str:
    text = getattr(response, "output_text", None)
    if isinstance(text, str) and text.strip():
        return text.strip()
    raise RuntimeError("Gemini returned no text output")


def plan_question(client: Any, model: str, question: str) -> dict[str, Any]:
    if not question or len(question) > 1000:
        raise ValueError("Question must contain 1–1000 characters")
    response = client.interactions.create(
        model=model,
        input=f"{PLANNER_PROMPT}\n\nUser question:\n{question}",
        response_format={"type": "text", "mime_type": "application/json", "schema": PLAN_SCHEMA},
        store=False,
        timeout=CLIENT_CALL_TIMEOUT_SECONDS,
    )
    try:
        raw = json.loads(_output_text(response))
    except json.JSONDecodeError as exc:
        raise RuntimeError("Gemini returned invalid JSON for the search plan") from exc
    return validate_plan(raw)


def answer_from_evidence(client: Any, model: str, question: str, rows: list[dict[str, Any]]) -> str:
    if not rows:
        return "No matching catalogue records were found."
    evidence = []
    for row in rows[:20]:
        evidence.append({key: row.get(key) for key in (
            "id", "title", "url", "issuer", "min_year", "max_year", "composition", "weight", "size",
            "tags", "references", "rulers", "dynasties", "mints", "obverse_description", "reverse_description",
        )})
    prompt = (
        "Answer the user's question using only the supplied JSON evidence. Do not add historical facts from memory. "
        "If the evidence does not support a detail, say it is not shown. Keep the answer concise. Cite records as Numista N#<id> "
        "and use their supplied URLs when relevant. Do not claim the result set is exhaustive.\n\n"
        f"Question:\n{question[:1000]}\n\nRetrieved Neo4j records (maximum 20; the UI also shows the full result cards):\n"
        + json.dumps(evidence, ensure_ascii=False, allow_nan=False)
    )
    response = client.interactions.create(
        model=model,
        input=prompt,
        store=False,
        timeout=CLIENT_CALL_TIMEOUT_SECONDS,
    )
    return _output_text(response)


CLIENT_HTTP_TIMEOUT_MS = 60_000
CLIENT_CALL_TIMEOUT_SECONDS = 60
CLIENT_CACHE_VERSION = "deadline60s-single-attempt-v1"


def create_client(api_key: str) -> Any:
    from importlib import import_module

    genai = import_module("google.genai")
    types = import_module("google.genai.types")
    return genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(
            timeout=CLIENT_HTTP_TIMEOUT_MS,
            retry_options=types.HttpRetryOptions(attempts=1),
        ),
    )
