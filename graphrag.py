"""One read-only GraphRAG search flow: plan → Cypher → graph → cited summary."""
from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from gemini_service import answer_from_evidence, plan_question
from graph_store import search_coins
from search_plan import build_query


def run_graph_search(
    question: str,
    client: Any,
    driver: Any,
    model: str,
    database: str,
    on_step: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Run the safe plan→query→answer pipeline and report live progress steps."""
    started = time.monotonic()

    def report(message: str) -> None:
        if on_step is not None:
            on_step(f"{message} · {time.monotonic() - started:.1f}s")

    report("1/3 · Asking Gemini to translate the question into a structured search plan")
    plan = plan_question(client, model, question)
    filter_count = sum(len(group["filters"]) for group in plan["groups"])
    plan_label = "browse-all request" if plan["browse_all"] else f"{filter_count} validated filter(s)"
    report(f"1/3 · Search plan validated ({plan_label}); compiling read-only Cypher")

    query, parameters = build_query(plan)
    report("2/3 · Running the parameterized, read-only query in Neo4j")
    rows = search_coins(driver, database, query, parameters)
    report(f"2/3 · Neo4j returned {len(rows)} record(s)")

    if rows:
        report("3/3 · Asking Gemini to answer from the retrieved graph records")
    else:
        report("3/3 · No records found; preparing a no-match response without another Gemini call")
    answer = answer_from_evidence(client, model, question, rows)
    if rows:
        report("3/3 · Grounded answer ready")
    else:
        report("3/3 · No-match response ready")

    return {
        "plan": plan,
        "query": query,
        "parameters": parameters,
        "results": rows,
        "answer": answer,
        "duration_seconds": round(time.monotonic() - started, 1),
    }
