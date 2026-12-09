"""Structured search planning with quota-aware Gemini/OpenRouter fallback."""
from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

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

CLIENT_HTTP_TIMEOUT_MS = 60_000
CLIENT_CALL_TIMEOUT_SECONDS = 60
CLIENT_CACHE_VERSION = "quota-fallback-one-planner-call-v1"
OPENROUTER_CHAT_URL = "https://openrouter.ai/api/v1/chat/completions"
_DEFAULT_COOLDOWN_SECONDS = 60
_MAX_COOLDOWN_SECONDS = 24 * 60 * 60
_RATE_LIMITED_UNTIL: dict[tuple[str, str], float] = {}
_RATE_LIMIT_LOCK = threading.Lock()


@dataclass(frozen=True)
class PlannerProvider:
    """One configured planner endpoint; call is excluded from repr to protect closures."""
    name: str
    model: str
    call: Callable[[str], dict[str, Any]] = field(repr=False, compare=False)

    @property
    def key(self) -> tuple[str, str]:
        return self.name.casefold(), self.model


class ProviderRateLimitError(RuntimeError):
    def __init__(self, provider: str, model: str, retry_after_seconds: int | None = None):
        self.provider = provider
        self.model = model
        self.retry_after_seconds = max(1, min(retry_after_seconds or _DEFAULT_COOLDOWN_SECONDS, _MAX_COOLDOWN_SECONDS))
        super().__init__(f"{provider} rate limit reached for {model}")


class AllModelsRateLimited(RuntimeError):
    """Every configured planner model is rate-limited or in cooldown."""

    def __init__(self, models: list[tuple[str, str]]):
        self.models = tuple(models)
        labels = ", ".join(f"{provider}/{model}" for provider, model in models)
        super().__init__(f"All configured planner models are rate-limited or cooling down: {labels}")


def clear_rate_limit_state() -> None:
    """Clear the process-local provider cooldown registry (used by tests)."""
    with _RATE_LIMIT_LOCK:
        _RATE_LIMITED_UNTIL.clear()


def _cooldown_remaining(key: tuple[str, str]) -> float:
    with _RATE_LIMIT_LOCK:
        until = _RATE_LIMITED_UNTIL.get(key, 0.0)
        remaining = until - time.monotonic()
        if remaining <= 0:
            _RATE_LIMITED_UNTIL.pop(key, None)
            return 0.0
        return remaining


def _mark_rate_limited(key: tuple[str, str], seconds: int) -> None:
    with _RATE_LIMIT_LOCK:
        _RATE_LIMITED_UNTIL[key] = time.monotonic() + min(max(1, seconds), _MAX_COOLDOWN_SECONDS)


def _retry_after_seconds(value: str | None) -> int | None:
    if not value:
        return None
    try:
        return max(1, min(int(value.strip()), _MAX_COOLDOWN_SECONDS))
    except ValueError:
        pass
    match = re.search(r"retry\s+in\s+((?:\d+h)?(?:\d+m)?(?:\d+(?:\.\d+)?s)?)", value, re.IGNORECASE)
    if not match or not match.group(1):
        return None
    total = 0.0
    for number, unit in re.findall(r"(\d+(?:\.\d+)?)([hms])", match.group(1), re.IGNORECASE):
        total += float(number) * {"h": 3600, "m": 60, "s": 1}[unit.lower()]
    return max(1, min(int(total), _MAX_COOLDOWN_SECONDS)) if total else None


def _is_rate_limit_error(exc: Exception) -> bool:
    status = getattr(exc, "status_code", None)
    if status is None:
        response = getattr(exc, "response", None)
        status = getattr(response, "status_code", None)
    if status is None:
        status = getattr(exc, "code", None)
    if str(status) == "429":
        return True
    text = str(exc).casefold()
    return any(token in text for token in (
        "ratelimiterror", "rate limit exceeded", "rate limit reached", "too_many_requests",
        "resource_exhausted", "quota exceeded", "quota_exceeded",
    ))


def _rate_limit_error(provider: str, model: str, exc: Exception) -> ProviderRateLimitError:
    retry_after = _retry_after_seconds(str(exc))
    if retry_after is None:
        headers = getattr(getattr(exc, "response", None), "headers", None)
        if headers is not None:
            retry_after = _retry_after_seconds(headers.get("Retry-After"))
    return ProviderRateLimitError(provider, model, retry_after)


def _output_text(response: Any) -> str:
    text = getattr(response, "output_text", None)
    if isinstance(text, str) and text.strip():
        return text.strip()
    raise RuntimeError("Gemini returned no text output")


def _parse_plan_text(text: str, provider_name: str) -> dict[str, Any]:
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"{provider_name} returned invalid JSON for the search plan") from exc
    return validate_plan(raw)


def plan_question(client: Any, model: str, question: str) -> dict[str, Any]:
    if not question or len(question) > 1000:
        raise ValueError("Question must contain 1–1000 characters")
    try:
        response = client.interactions.create(
            model=model,
            input=f"{PLANNER_PROMPT}\n\nUser question:\n{question}",
            response_format={"type": "text", "mime_type": "application/json", "schema": PLAN_SCHEMA},
            store=False,
            timeout=CLIENT_CALL_TIMEOUT_SECONDS,
        )
    except Exception as exc:
        if _is_rate_limit_error(exc):
            raise _rate_limit_error("Gemini", model, exc) from exc
        raise
    return _parse_plan_text(_output_text(response), "Gemini")


def plan_question_openrouter(api_key: str, model: str, question: str) -> dict[str, Any]:
    if not question or len(question) > 1000:
        raise ValueError("Question must contain 1–1000 characters")
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": PLANNER_PROMPT},
            {"role": "user", "content": question},
        ],
        "response_format": {"type": "json_object"},
        "temperature": 0,
        "max_tokens": 800,
    }
    request = Request(
        OPENROUTER_CHAT_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://black-sea-coins-graph.streamlit.app/",
            "X-Title": "Ancient Black Sea Coins GraphRAG",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=CLIENT_CALL_TIMEOUT_SECONDS) as response:
            body = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        if exc.code == 429:
            retry_after = _retry_after_seconds(exc.headers.get("Retry-After"))
            try:
                detail = exc.read().decode("utf-8", errors="replace")
            except Exception:
                detail = ""
            if retry_after is None:
                retry_after = _retry_after_seconds(detail)
            raise ProviderRateLimitError("OpenRouter", model, retry_after) from exc
        raise RuntimeError(f"OpenRouter request failed with HTTP {exc.code}") from None
    except URLError as exc:
        raise RuntimeError(f"OpenRouter network request failed ({type(exc.reason).__name__})") from None
    try:
        content = body["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        raise RuntimeError("OpenRouter returned no planner content") from None
    if not isinstance(content, str) or not content.strip():
        raise RuntimeError("OpenRouter returned empty planner content")
    return _parse_plan_text(content.strip(), "OpenRouter")


def plan_question_with_fallback(
    question: str,
    providers: list[PlannerProvider],
    *,
    on_attempt: Callable[[str], None] | None = None,
) -> tuple[dict[str, Any], tuple[str, str]]:
    """Try configured planners in order; switch only on an explicit rate limit."""
    if not question or len(question) > 1000:
        raise ValueError("Question must contain 1–1000 characters")
    if not providers:
        raise RuntimeError("No LLM planner is configured")
    limited: list[tuple[str, str]] = []
    for provider in providers:
        remaining = _cooldown_remaining(provider.key)
        if remaining:
            limited.append((provider.name, provider.model))
            if on_attempt:
                on_attempt(f"Rate-limit cooldown active for {provider.name}/{provider.model}; skipping")
            continue
        if on_attempt:
            on_attempt(f"Trying {provider.name}/{provider.model} for the structured search plan")
        try:
            plan = validate_plan(provider.call(question))
        except Exception as exc:
            if not isinstance(exc, ProviderRateLimitError) and not _is_rate_limit_error(exc):
                raise
            rate_error = exc if isinstance(exc, ProviderRateLimitError) else _rate_limit_error(provider.name, provider.model, exc)
            _mark_rate_limited(provider.key, rate_error.retry_after_seconds)
            limited.append((provider.name, provider.model))
            if on_attempt:
                on_attempt(
                    f"{provider.name}/{provider.model} is rate-limited; switching to the next configured model"
                )
            continue
        return plan, (provider.name, provider.model)
    raise AllModelsRateLimited(limited or [(item.name, item.model) for item in providers])


def answer_from_evidence(client: Any, model: str, question: str, rows: list[dict[str, Any]]) -> str:
    """Build a factual UI summary locally; no second model/API request is needed."""
    del client, model, question
    if not rows:
        return "No matching catalogue records were found."
    count = len(rows)
    noun = "coin record" if count == 1 else "coin records"
    return f"Neo4j returned {count} matching {noun}. Review the result cards and source links below."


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
