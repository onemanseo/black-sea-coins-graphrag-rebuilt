"""One read-only GraphRAG search flow: plan → Cypher → graph → cited summary."""
from __future__ import annotations

from typing import Any

from gemini_service import answer_from_evidence, plan_question
from graph_store import search_coins
from search_plan import build_query


def run_graph_search(question: str, client: Any, driver: Any, model: str, database: str) -> dict[str, Any]:
    plan = plan_question(client, model, question)
    query, parameters = build_query(plan)
    rows = search_coins(driver, database, query, parameters)
    answer = answer_from_evidence(client, model, question, rows)
    return {
        "plan": plan,
        "query": query,
        "parameters": parameters,
        "results": rows,
        "answer": answer,
    }
