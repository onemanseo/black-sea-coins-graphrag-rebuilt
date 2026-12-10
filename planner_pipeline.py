"""One read-only GraphRAG flow: plan → Cypher → graph → local result summary."""
from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from gemini_service import (
    PlannerProvider,
    answer_from_evidence,
    plan_question,
    plan_question_with_fallback,
)
from graph_store import search_coins
from search_plan import build_query


def run_graph_search(
    question: str,
    client: Any,
    driver: Any,
    model: str,
    database: str,
    on_step: Callable[[str], None] | None = None,
    *,
    planner_providers: list[PlannerProvider] | None = None,
) -> dict[str, Any]:
    """Plan through configured fallbacks, query Neo4j, and summarize locally."""
    started = time.monotonic()

    def report(message: str) -> None:
        if on_step is not None:
            on_step(f"{message} · {time.monotonic() - started:.1f}s")

    providers = planner_providers or [
        PlannerProvider("Gemini", model, lambda q: plan_question(client, model, q))
    ]
    report("1/3 · Translating the question into a structured search plan")
    plan, (provider_used, model_used) = plan_question_with_fallback(
        question,
        providers,
        on_attempt=lambda message: report(f"1/3 · {message}"),
    )
    selected_index = next(
        index for index, item in enumerate(providers)
        if item.name == provider_used and item.model == model_used
    )
    filter_count = sum(len(group["filters"]) for group in plan["groups"])
    plan_label = "browse-all request" if plan["browse_all"] else f"{filter_count} validated filter(s)"
    report(f"1/3 · Search plan validated by {provider_used}/{model_used} ({plan_label}); compiling read-only Cypher")

    query, parameters = build_query(plan)
    report("2/3 · Running the parameterized, read-only query in Neo4j")
    rows = search_coins(driver, database, query, parameters)
    report(f"2/3 · Neo4j returned {len(rows)} record(s)")

    report("3/3 · Preparing the result summary without another model call")
    answer = answer_from_evidence(None, "", question, rows)
    report("3/3 · Result summary ready")

    return {
        "plan": plan,
        "query": query,
        "parameters": parameters,
        "results": rows,
        "answer": answer,
        "provider_used": provider_used,
        "model_used": model_used,
        "fallback_count": selected_index,
        "duration_seconds": round(time.monotonic() - started, 1),
    }
