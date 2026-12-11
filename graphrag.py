"""GraphRAG core: question -> Cypher (Gemini) -> Neo4j -> grounded answer (Gemini).

Kept free of Streamlit so it can be unit-tested and reused (CLI, API, MCP).
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from collections.abc import Mapping, Sequence, Set
from copy import copy
from dataclasses import dataclass, field
from typing import Any, Callable

# Default model; override with the GEMINI_MODEL secret. Google retires model names
# for new API keys over time, so GraphRAG also falls back to the newest available
# "flash" model when the configured one returns 404 NOT_FOUND.
MODEL = "gemini-3.5-flash-lite"
OPENROUTER_MODEL = "nvidia/nemotron-3-ultra-550b-a55b:free"
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
# All entries are text-capable, zero-priced models in OpenRouter's catalogue.
# The free router can route to additional free models when named ones are busy.
OPENROUTER_FREE_FALLBACKS = (
    "nvidia/nemotron-3.5-lightning:free",
    "openrouter/free",
    "recursive/flint-v1.1:free",
    "liquid/lfm-3-1.7b:free",
)
MAX_ROWS = 50          # global cap on consumed rows, including UNION results
MAX_VOCAB_ROWS = 1000   # separate cap for trusted service queries
MAX_RESULT_BYTES = 256 * 1024
MAX_COLLECTION_ITEMS = 1000
MAX_RESULT_VALUES = 10_000
MAX_VALUE_DEPTH = 16
QUERY_TIMEOUT_SECONDS = 20.0
MAX_CONTEXT_CHARS = 30_000

# --------------------------------------------------------------------------- #
# Schema description given to the LLM
# --------------------------------------------------------------------------- #
GRAPH_SCHEMA = """
Node labels and properties
  (:Coin {id:int, title, url, min_year:int, max_year:int, weight:float (grams),
          size:float (mm), composition ('Bronze'|'Silver'|'Gold'|'Copper'|...),
          technique, obverse_desc, reverse_desc, obverse_lettering,
          reverse_lettering, obverse_img, reverse_img})
  (:Issuer {code, name})      codes: 'olbia', 'olbia_rom_prov', 'chersonesus_rom_prov', 'tyra_rom_prov'
  (:Mint {id, name})
  (:Ruler {id, name, wikidata_id, nomisma_id})
  (:Dynasty {id, name})
  (:CatalogRef {uid, catalogue, number})   uid = catalogue + ' ' + number, e.g. 'Anokhin 222'
  (:Tag {name})               iconographic motif

Relationships
  (:Coin)-[:ISSUED_BY]->(:Issuer)
  (:Coin)-[:MINTED_AT]->(:Mint)
  (:Coin)-[:STRUCK_UNDER]->(:Ruler)
  (:Ruler)-[:BELONGS_TO_DYNASTY]->(:Dynasty)
  (:Coin)-[:LISTED_IN]->(:CatalogRef)
  (:Coin)-[:HAS_MOTIF]->(:Tag)
""".strip()

CYPHER_RULES = f"""
Rules:
1. Output ONE read-only Cypher query and nothing else (no prose, no markdown).
   Never use CREATE, INSERT, MERGE, SET, DELETE, REMOVE, DROP, LOAD CSV or CALL procedures.
   Do not include comments or multiple statements. Use literal Unicode text, not Unicode escape sequences.
2. Descriptions and entity names are stored in ENGLISH. Translate question terms to English
   when matching those fields and use the exact vocabulary values listed below.
   Lettering is stored in its original script: do not translate inscriptions or change
   their Unicode spelling. Match c.obverse_lettering / c.reverse_lettering directly;
   use case-insensitive CONTAINS when appropriate.
3. Years BC are NEGATIVE integers (300 BC = -300). A coin dates to year Y when
   c.min_year <= Y <= c.max_year.
4. For free-text matching of descriptions use case-insensitive CONTAINS on
   toLower(c.obverse_desc) / toLower(c.reverse_desc) and include spelling
   variants (Herakles/Heracles/Hercules; Athena/Pallas; Apollo; Demeter...).
5. Compare composition case-insensitively: toLower(c.composition) IN [...].
6. Whenever coins are returned, return them as the map projection
   `c {{.id, .title, .url, .min_year, .max_year, .weight, .size, .composition,
   .obverse_desc, .reverse_desc, .obverse_lettering, .reverse_lettering,
   .obverse_img, .reverse_img}} AS coin`
   plus useful context columns, e.g. collect(DISTINCT r.name) AS rulers,
   collect(DISTINCT cr.uid) AS catalogue_refs, iss.name AS issuer.
   Use OPTIONAL MATCH for context that may be missing.
7. Always end with LIMIT {MAX_ROWS} or less. For counts/aggregations return the
   aggregate columns instead of coins.
""".strip()

FEW_SHOTS = [
    (
        "Show gold and silver coins of Olbia weighing more than 2 grams",
        """MATCH (c:Coin)-[:ISSUED_BY]->(iss:Issuer)
WHERE iss.code STARTS WITH 'olbia'
  AND toLower(c.composition) IN ['gold', 'silver'] AND c.weight > 2
OPTIONAL MATCH (c)-[:LISTED_IN]->(cr:CatalogRef)
RETURN c {.id, .title, .url, .min_year, .max_year, .weight, .size, .composition,
          .obverse_desc, .reverse_desc, .obverse_lettering, .reverse_lettering,
          .obverse_img, .reverse_img} AS coin,
       iss.name AS issuer, collect(DISTINCT cr.uid) AS catalogue_refs
ORDER BY c.weight DESC LIMIT 50""",
    ),
    (
        "Which coins of the Severans carry a deer motif?",
        """MATCH (c:Coin)-[:STRUCK_UNDER]->(r:Ruler)-[:BELONGS_TO_DYNASTY]->(d:Dynasty {name: 'Severan dynasty'})
MATCH (c)-[:HAS_MOTIF]->(:Tag {name: 'Deer or cervid'})
OPTIONAL MATCH (c)-[:LISTED_IN]->(cr:CatalogRef)
RETURN c {.id, .title, .url, .min_year, .max_year, .weight, .size, .composition,
          .obverse_desc, .reverse_desc, .obverse_lettering, .reverse_lettering,
          .obverse_img, .reverse_img} AS coin,
       collect(DISTINCT r.name) AS rulers, collect(DISTINCT cr.uid) AS catalogue_refs
LIMIT 50""",
    ),
    (
        "Find coins listed as Anokhin no. 222 and show their concordance in other catalogues",
        """MATCH (c:Coin)-[:LISTED_IN]->(a:CatalogRef)
WHERE a.catalogue STARTS WITH 'Anokhin' AND a.number = '222'
OPTIONAL MATCH (c)-[:LISTED_IN]->(other:CatalogRef) WHERE other <> a
RETURN c {.id, .title, .url, .min_year, .max_year, .weight, .size, .composition,
          .obverse_desc, .reverse_desc, .obverse_lettering, .reverse_lettering,
          .obverse_img, .reverse_img} AS coin,
       a.uid AS matched_ref, collect(DISTINCT other.uid) AS concordance
LIMIT 50""",
    ),
]

ANSWER_RULES = """
You are a numismatic research assistant. Answer the user's question using ONLY
the JSON records retrieved from the knowledge graph below. Do not use outside
knowledge, do not guess catalogue numbers, weights or dates.
- Reply in the same language as the question.
- Cite coins by title and Numista id, and list catalogue references exactly as given.
- Years: negative numbers are BC (e.g. -350 -> 350 BC).
- If the records are empty or do not answer the question, say so plainly and
  suggest how to rephrase. Never invent coins.
- Be concise: a short summary, then a bullet per coin (max ~10 bullets; mention
  how many more exist if truncated).
""".strip()

# --------------------------------------------------------------------------- #
# Safety / parsing helpers (pure functions, unit-tested)
# --------------------------------------------------------------------------- #
_WRITE_CLAUSES = re.compile(
    r"\b(CREATE|INSERT|MERGE|SET|DELETE|DETACH|REMOVE|DROP|LOAD\s+CSV|CALL|FOREACH|GRANT|DENY|REVOKE)\b",
    re.IGNORECASE,
)
_STRINGS = re.compile(r"'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"")


def extract_cypher(text: str) -> str:
    """Strip markdown fences / leading prose from an LLM reply."""
    text = (text or "").strip()
    fence = re.search(r"```(?:cypher)?\s*(.*?)```", text, re.DOTALL | re.IGNORECASE)
    if fence:
        text = fence.group(1).strip()
    m = re.search(r"\b(MATCH|OPTIONAL\s+MATCH|WITH|UNWIND|RETURN)\b", text, re.IGNORECASE)
    if m:
        text = text[m.start():]
    return text.rstrip(";").strip()


def is_read_only(cypher: str) -> bool:
    """Check a conservative Cypher subset, not database authorization.

    Scan literals and quoted identifiers independently so quotes inside a name
    cannot hide executable clauses. Reject ambiguous/unsupported syntax rather
    than interpreting comments or Unicode-escaped source characters.
    Database-enforced read-only privileges remain mandatory.
    """
    if re.search(r"\\[uU]", cypher):
        return False
    executable = []
    pos = 0
    while pos < len(cypher):
        char = cypher[pos]
        if char in "'\"":
            literal = _STRINGS.match(cypher, pos)
            if literal is None:
                return False
            executable.append(" ")
            pos = literal.end()
        elif char == "`":
            pos += 1
            while pos < len(cypher):
                if cypher[pos] == "\\":
                    return False
                if cypher[pos] == "`":
                    if cypher[pos:pos + 2] == "``":
                        pos += 2
                        continue
                    pos += 1
                    break
                pos += 1
            else:
                return False
            executable.append(" identifier ")
        elif char == ";" or cypher.startswith(("//", "/*", "*/"), pos):
            return False
        else:
            executable.append(char)
            pos += 1
    statement = "".join(executable)
    if not re.match(r"\s*(?:MATCH|OPTIONAL\s+MATCH|WITH|UNWIND|RETURN)\b", statement, re.IGNORECASE):
        return False
    return not _WRITE_CLAUSES.search(statement)


def ensure_limit(cypher: str, limit: int = MAX_ROWS) -> str:
    """Append/clamp a simple final LIMIT as an optimization, not a safety boundary.

    This is not a Cypher parser: UNION branches and expressions can escape the
    final textual limit. GraphRAG.read() enforces the global consumption budget.
    """
    m = re.search(r"\bLIMIT\s+(\d+)\s*$", cypher, re.IGNORECASE)
    if m:
        if int(m.group(1)) > limit:
            cypher = cypher[: m.start()] + f"LIMIT {limit}"
        return cypher
    return f"{cypher}\nLIMIT {limit}"


def image_url(value: Any) -> str | None:
    """Only absolute URLs can be shown in the cloud; local paths are dropped."""
    if not isinstance(value, str) or not value.strip():
        return None
    value = value.strip()
    if value.startswith("//"):
        return "https:" + value
    if value.startswith(("http://", "https://")):
        return value
    return None


def format_year(year: Any) -> str:
    if year is None:
        return "?"
    year = int(year)
    return f"{-year} BC" if year < 0 else f"AD {year}"


def format_period(min_year: Any, max_year: Any) -> str:
    if min_year is None and max_year is None:
        return "date unknown"
    if min_year == max_year or max_year is None:
        return format_year(min_year)
    return f"{format_year(min_year)} – {format_year(max_year)}"


def _is_coin(value: Any) -> bool:
    return isinstance(value, dict) and "id" in value and "title" in value


def _context_key(value: Any) -> Any:
    """Type-aware structural identity without stringifying displayed values."""
    if isinstance(value, dict):
        return (type(value), frozenset((_context_key(k), _context_key(v)) for k, v in value.items()))
    if isinstance(value, (list, tuple)):
        return (type(value), tuple(_context_key(item) for item in value))
    if isinstance(value, bytearray):
        return (type(value), bytes(value))
    if isinstance(value, float) and value != value:
        return (type(value), "NaN")
    return (type(value), value)


def collect_coins(rows: list[dict]) -> list[dict]:
    """Attach ordered unique sibling context; keep the first coin projection."""
    coins: dict[Any, dict] = {}
    context_values: dict[Any, dict[str, dict]] = {}
    list_fields: set[tuple[Any, str]] = set()
    for row in rows:
        for key, value in row.items():
            if not _is_coin(value):
                continue
            identifier = value["id"]
            card = coins.setdefault(identifier, {**value, "context": {}})
            fields = context_values.setdefault(identifier, {})
            for k, v in row.items():
                if k != key and not _is_coin(v) and v not in (None, [], ""):
                    values = fields.setdefault(k, {})
                    if isinstance(v, list):
                        list_fields.add((identifier, k))
                        incoming = v
                    else:
                        incoming = [v]
                    for item in incoming:
                        values.setdefault(_context_key(item), item)
                    if len(values) > 1 or (identifier, k) in list_fields:
                        card["context"][k] = list(values.values())
                    else:
                        card["context"][k] = next(iter(values.values()))
    return list(coins.values())


_SKIP_MODEL_WORDS = ("image", "tts", "audio", "live", "embedding", "vision", "thinking", "exp")


def classify_error(message: str) -> str:
    """Map an exception message to who failed, so the UI can say the right thing.

    Returns one of: gemini_busy, gemini_quota, gemini_model, gemini_key,
    gemini_response, gemini_blocked, neo4j, openrouter, timeout, other.
    """
    m = message or ""
    low = m.lower()
    if m == "Gemini returned a blocked response":
        return "gemini_blocked"
    if m.startswith("Gemini returned "):
        return "gemini_response"
    if "OpenRouter HTTP" in m or "OpenRouter returned" in m:
        return "openrouter"
    if "401" in m and ("UNAUTHENTICATED" in m or "API key not valid" in m):
        return "gemini_key"
    if "503" in m or "UNAVAILABLE" in m or "overloaded" in low or "high demand" in low:
        return "gemini_busy"
    if "429" in m or "RESOURCE_EXHAUSTED" in m or "quota" in low:
        return "gemini_quota"
    if "NOT_FOUND" in m and "model" in low:
        return "gemini_model"
    if "API_KEY_INVALID" in m or "PERMISSION_DENIED" in m or "api key" in low:
        return "gemini_key"
    if "timed out" in low or "timeout" in low or "deadline" in low:
        return "timeout"
    # Connectivity/auth only. Cypher errors (Neo.ClientError.Statement.*) stay "other",
    # so the pipeline can feed them back to the LLM for self-correction.
    if any(k in m for k in ("ServiceUnavailable", "Neo.ClientError.Security", "AuthError",
                            "SessionExpired", "DatabaseNotFound")) \
            or "routing information" in low or "failed to establish connection" in low:
        return "neo4j"
    return "other"


def pick_fallback_model(names: list[str], exclude: tuple[str, ...] = ()) -> str | None:
    """Choose the newest general-purpose Gemini Flash model from a model list.

    Prefers stable over preview, and full Flash over Flash-Lite.
    """
    def version(name: str) -> tuple:
        m = re.search(r"gemini-(\d+(?:\.\d+)?)", name)
        return (float(m.group(1)) if m else 0.0,)

    candidates = []
    for raw in names:
        name = raw.split("/")[-1]
        if name in exclude or not name.startswith("gemini-") or "flash" not in name:
            continue
        if any(w in name for w in _SKIP_MODEL_WORDS):
            continue
        stable = "preview" not in name
        full = "lite" not in name
        candidates.append(((stable, version(name), full), name))
    return max(candidates)[1] if candidates else None


def build_cypher_prompt(question: str, vocabulary: dict[str, list[str]] | None = None) -> str:
    vocab = ""
    if vocabulary:
        vocab = "\n".join(f"  {k}: {json.dumps(v, ensure_ascii=False)}" for k, v in vocabulary.items())
        vocab = f"\nKnown vocabulary values in the database:\n{vocab}\n"
    shots = "\n\n".join(f"Question: {q}\nCypher:\n{c}" for q, c in FEW_SHOTS)
    return (
        "You translate questions about an ancient-coin knowledge graph into Neo4j Cypher.\n\n"
        f"Graph schema:\n{GRAPH_SCHEMA}\n{vocab}\n{CYPHER_RULES}\n\n"
        f"Examples:\n\n{shots}\n\nQuestion: {question}\nCypher:\n"
    )


# --------------------------------------------------------------------------- #
# Pipeline
# --------------------------------------------------------------------------- #
VOCAB_QUERIES = {
    "Issuer.code / name": "MATCH (n:Issuer) RETURN n.code + ' = ' + n.name AS v ORDER BY v",
    "Ruler.name": "MATCH (n:Ruler) RETURN n.name AS v ORDER BY v",
    "Dynasty.name": "MATCH (n:Dynasty) RETURN n.name AS v ORDER BY v",
    "Mint.name": "MATCH (n:Mint) RETURN n.name AS v ORDER BY v",
    "CatalogRef.catalogue": "MATCH (n:CatalogRef) RETURN DISTINCT n.catalogue AS v ORDER BY v",
    "Tag.name": "MATCH (n:Tag) RETURN n.name AS v ORDER BY v",
    "Coin.composition": "MATCH (n:Coin) RETURN DISTINCT n.composition AS v ORDER BY v",
}


@dataclass
class GraphRAGResult:
    question: str
    cypher: str = ""
    rows: list[dict] = field(default_factory=list)
    coins: list[dict] = field(default_factory=list)
    answer: str = ""
    error: str | None = None
    attempts: int = 0
    answer_error: str | None = None   # data retrieved, but the summary step failed
    model: str = ""
    provider: str = ""
    fallback_reason: str = ""


class GeminiResponseError(RuntimeError):
    """Unusable Gemini output with a safe code and explicit recovery policy."""

    def __init__(self, code: str, retryable: bool = True):
        self.code = code
        self.retryable = retryable
        super().__init__(f"Gemini returned {code}")


class OpenRouterError(RuntimeError):
    """Provider failure with a safe code; never include response bodies or keys."""

    def __init__(self, code: int | str, retryable: bool = False):
        self.code = code
        self.retryable = retryable
        super().__init__(f"OpenRouter HTTP {code}" if isinstance(code, int)
                         else f"OpenRouter returned {code}")


class QueryBudgetExceeded(RuntimeError):
    """The read result cannot be retained safely; do not retry as bad Cypher."""


def _check_result_value(value, budget: list[int], depth: int = 0) -> None:
    """Bound source values before Record.data() recursively copies a record."""
    from neo4j.graph import Path, Relationship

    budget[1] -= 1
    if depth > MAX_VALUE_DEPTH or budget[1] < 0:
        raise QueryBudgetExceeded("Neo4j result budget exceeded; narrow the question.")
    if isinstance(value, Relationship):
        # Record.data() exports endpoints and type, not relationship properties.
        exported = (value.start_node, type(value).__name__, value.end_node)
        _check_result_value(exported, budget, depth + 1)
    elif isinstance(value, Path):
        if 2 * len(value.relationships) + 1 > MAX_COLLECTION_ITEMS:
            raise QueryBudgetExceeded("Neo4j result budget exceeded; narrow the question.")
        _check_result_value(value.start_node, budget, depth + 1)
        for relationship, node in zip(value.relationships, value.nodes[1:]):
            _check_result_value(type(relationship).__name__, budget, depth + 1)
            _check_result_value(node, budget, depth + 1)
    elif isinstance(value, Mapping):
        if len(value) > MAX_COLLECTION_ITEMS:
            raise QueryBudgetExceeded("Neo4j result budget exceeded; narrow the question.")
        for key, item in value.items():
            _check_result_value(key, budget, depth + 1)
            _check_result_value(item, budget, depth + 1)
    elif isinstance(value, str):
        if len(value) > budget[0]:
            raise QueryBudgetExceeded("Neo4j result budget exceeded; narrow the question.")
        budget[0] -= len(value.encode('utf-8'))
        if budget[0] < 0:
            raise QueryBudgetExceeded("Neo4j result budget exceeded; narrow the question.")
    elif isinstance(value, (Sequence, Set)):
        if len(value) > MAX_COLLECTION_ITEMS:
            raise QueryBudgetExceeded("Neo4j result budget exceeded; narrow the question.")
        for item in value:
            _check_result_value(item, budget, depth + 1)


class GraphRAG:
    def __init__(self, driver, genai_client, model: str = MODEL, database: str | None = None,
                 openrouter_key: str | None = None, openrouter_model: str = OPENROUTER_MODEL):
        self.driver = driver
        self.database = database or None  # Aura: database name = instance id
        self.client = genai_client
        self.model = model
        self.openrouter_key = openrouter_key.strip() if openrouter_key else None
        if not (openrouter_model == "openrouter/free" or openrouter_model.endswith(":free")):
            raise ValueError("OpenRouter fallback must use a free model")
        self.openrouter_model = openrouter_model
        self.last_provider = ""
        self.last_model = ""
        self.last_attempted_provider = ""
        self.last_attempted_model = ""
        self.last_fallback_reason = ""
        self.on_provider_step: Callable[[str], None] = lambda _message: None
        self._vocab: dict[str, list[str]] | None = None

    # -- Neo4j ------------------------------------------------------------- #
    def read(self, cypher: str, *, _row_limit: int = MAX_ROWS, **params) -> list[dict]:
        from itertools import islice

        from neo4j import READ_ACCESS

        if type(_row_limit) is not int or not 1 <= _row_limit <= MAX_VOCAB_ROWS:
            raise ValueError(f"Row limit must be an integer between 1 and {MAX_VOCAB_ROWS}.")
        with self.driver.session(
            database=self.database, default_access_mode=READ_ACCESS, fetch_size=MAX_ROWS
        ) as session:
            with session.begin_transaction(timeout=QUERY_TIMEOUT_SECONDS) as transaction:
                result = transaction.run(cypher, params)
                rows = []
                remaining = MAX_RESULT_BYTES - 2  # JSON array brackets
                value_budget = [remaining, MAX_RESULT_VALUES]
                for record in islice(result, _row_limit):
                    value_budget[0] = remaining
                    _check_result_value(record, value_budget)
                    row = record.data()
                    size = len(json.dumps(row, ensure_ascii=False, default=str).encode('utf-8'))
                    size += 2 if rows else 0  # default JSON comma + space
                    if size > remaining:
                        raise QueryBudgetExceeded("Neo4j result budget exceeded; narrow the question.")
                    remaining -= size
                    rows.append(row)
                return rows

    def vocabulary(self) -> dict[str, list[str]]:
        if self._vocab is not None:
            return self._vocab
        vocab = {}
        for name, q in VOCAB_QUERIES.items():
            try:
                vocab[name] = [r["v"] for r in self.read(q, _row_limit=MAX_VOCAB_ROWS) if r["v"]]
            except Exception:  # vocabulary is a nice-to-have
                continue
        # A failed category must remain retryable on the next search. Never
        # publish a partial snapshot over another request's healthy cache.
        if len(vocab) == len(VOCAB_QUERIES):
            self._vocab = vocab
        return vocab

    def stats(self) -> dict[str, int]:
        rows = self.read("MATCH (n) RETURN labels(n)[0] AS label, count(*) AS n")
        return {r["label"]: r["n"] for r in rows}

    # -- Gemini ------------------------------------------------------------ #
    def _call(self, prompt: str, system: str | None) -> str:
        from google.genai import types

        resp = self.client.models.generate_content(
            model=self.model,
            contents=prompt,
            config=types.GenerateContentConfig(system_instruction=system, temperature=0),
        )
        feedback = getattr(resp, "prompt_feedback", None)
        block_reason = getattr(feedback, "block_reason", None)
        block_reason = getattr(block_reason, "value", block_reason)
        if block_reason not in (None, "", "BLOCKED_REASON_UNSPECIFIED"):
            raise GeminiResponseError("a blocked response", retryable=False)
        candidates = getattr(resp, "candidates", None)
        candidate = candidates[0] if candidates else None
        for source in (feedback, candidate):
            ratings = getattr(source, "safety_ratings", None) or ()
            if any(getattr(rating, "blocked", None) is True for rating in ratings):
                raise GeminiResponseError("a blocked response", retryable=False)
        if candidate is not None:
            reason = getattr(candidate, "finish_reason", None)
            reason = getattr(reason, "value", reason)
            if reason in (
                "SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII",
                "IMAGE_SAFETY", "IMAGE_PROHIBITED_CONTENT", "IMAGE_RECITATION", "MODEL_ARMOR",
            ):
                raise GeminiResponseError("a blocked response", retryable=False)
            if reason == "MAX_TOKENS":
                raise GeminiResponseError("a truncated response")
            if reason in (None, "", "FINISH_REASON_UNSPECIFIED"):
                raise GeminiResponseError("an incomplete response")
            if reason != "STOP":
                # Unknown completion flags may represent future policy blocks.
                raise GeminiResponseError("an unsupported completion", retryable=False)
        return resp.text or ""

    RETRY_DELAYS = (2, 5)  # seconds between retries on a busy model

    def _call_with_retry(self, prompt: str, system: str | None) -> str:
        # Prefer the independent provider immediately on quota/overload when present.
        delays = () if self.openrouter_key else self.RETRY_DELAYS
        for delay in (*delays, None):
            try:
                text = self._call(prompt, system)
                if not isinstance(text, str) or not text.strip():
                    raise GeminiResponseError("no usable text")
                return text
            except Exception as exc:
                if classify_error(str(exc)) not in ("gemini_busy", "gemini_quota") or delay is None:
                    raise
                time.sleep(delay)
        raise RuntimeError("unreachable")

    def _openrouter_call(self, prompt: str, system: str | None, model: str | None = None) -> tuple[str, str]:
        selected = model or self.openrouter_model
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        body = json.dumps({
            "model": selected,
            "messages": messages,
            "temperature": 0,
            "max_tokens": 2400,
            **({"reasoning": {"effort": "none"}} if selected in (
                "nvidia/nemotron-3-ultra-550b-a55b:free",
                "nvidia/nemotron-3.5-lightning:free",
            ) else {}),
        }).encode("utf-8")
        request = urllib.request.Request(
            OPENROUTER_URL,
            data=body,
            headers={
                "Authorization": f"Bearer {self.openrouter_key}",
                "Content-Type": "application/json",
                "HTTP-Referer": "https://github.com/onemanseo/black-sea-coins-graphrag-rebuilt",
                "X-Title": "Black Sea Coins GraphRAG",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                try:
                    payload = json.load(response)
                except (ValueError, RecursionError):
                    # JSON syntax/Unicode errors and interpreter parser limits.
                    # Keep decoding failures retryable without exposing the body.
                    raise OpenRouterError("an invalid JSON response", retryable=True) from None
        except urllib.error.HTTPError as exc:
            # A 404 can mean this *model* is unavailable to this key or provider.
            # Keep account-level auth errors terminal; try the next free model.
            raise OpenRouterError(exc.code, retryable=exc.code in (404, 408, 429, 500, 502, 503, 504)) from None
        except (TimeoutError, urllib.error.URLError):
            raise OpenRouterError("network/timeout", retryable=True) from None
        try:
            choice = payload["choices"][0]
            content = choice["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise OpenRouterError("an invalid response", retryable=True) from None
        if not isinstance(content, str) or not content.strip():
            raise OpenRouterError("no text", retryable=True)
        if choice.get("finish_reason") == "length":
            raise OpenRouterError("a truncated response", retryable=True)
        served_model = payload.get("model")
        return content, served_model if isinstance(served_model, str) else selected

    def _openrouter_generate(self, prompt: str, system: str | None) -> str:
        models = tuple(dict.fromkeys((self.openrouter_model, *OPENROUTER_FREE_FALLBACKS)))
        for model in models:
            self.last_attempted_provider, self.last_attempted_model = "OpenRouter", model
            self.on_provider_step(f"Trying OpenRouter free model {model}")
            try:
                text, served_model = self._openrouter_call(prompt, system, model=model)
            except OpenRouterError as exc:
                if not exc.retryable:
                    raise  # 401/403 or bad request: rotating models cannot fix this
                self.on_provider_step(f"{model} unavailable ({exc}); trying another free model")
                if model == models[-1]:
                    raise
                continue
            self.last_provider, self.last_model = "OpenRouter", served_model
            self.on_provider_step(f"OpenRouter free model responding ({served_model})")
            return text
        raise RuntimeError("No available OpenRouter free model")

    def _generate(self, prompt: str, system: str | None = None) -> str:
        if self.client is not None:
            self.last_attempted_provider, self.last_attempted_model = "Gemini", self.model
            try:
                text = self._call_with_retry(prompt, system)
            except Exception as exc:
                if isinstance(exc, GeminiResponseError) and not exc.retryable:
                    raise  # Never route around an explicit provider block.
                kind = classify_error(str(exc))
                if kind in ("gemini_model", "gemini_busy", "gemini_response") and not self.openrouter_key:
                    try:
                        names = [
                            m.name for m in self.client.models.list()
                            if "generateContent" in (getattr(m, "supported_actions", None) or ["generateContent"])
                        ]
                        fallback = pick_fallback_model(names, exclude=(self.model,))
                        if fallback:
                            self.model = fallback
                            self.last_fallback_reason = kind
                            self.last_attempted_provider, self.last_attempted_model = "Gemini", self.model
                            text = self._call_with_retry(prompt, system)
                            self.last_provider, self.last_model = "Gemini", self.model
                            return text
                    except GeminiResponseError:
                        raise  # Preserve the actual completion failure of the alternate model.
                    except Exception:
                        pass
                if not self.openrouter_key or kind not in (
                    "gemini_model", "gemini_busy", "gemini_quota", "gemini_key", "gemini_response", "timeout"
                ):
                    raise
                self.last_fallback_reason = kind
                self.on_provider_step(
                    f"Gemini not used ({kind.replace('gemini_', '').replace('_', ' ')}); "
                    "trying OpenRouter free model"
                )
            else:
                self.last_provider, self.last_model = "Gemini", self.model
                return text
        else:
            self.on_provider_step("Gemini not used (no usable API key); trying OpenRouter free model")
        if not self.openrouter_key:
            raise RuntimeError("No available LLM provider configured")
        return self._openrouter_generate(prompt, system)

    def text_to_cypher(self, question: str, previous: str = "", error: str = "") -> str:
        # A request keeps its one optional snapshot, even when incomplete;
        # coordinator retries belong to a later request, not Cypher correction.
        vocabulary = self._vocab if self._vocab is not None else self.vocabulary()
        prompt = build_cypher_prompt(question, vocabulary)
        if error:
            prompt += (
                f"\n-- Your previous attempt failed.\n-- Query:\n{previous}\n"
                f"-- Error: {error}\n-- Return a corrected query.\nCypher:\n"
            )
        return extract_cypher(self._generate(prompt))

    def grounded_answer(self, question: str, rows: list[dict]) -> str:
        context = json.dumps(rows, ensure_ascii=False, default=str)
        if len(context) > MAX_CONTEXT_CHARS:
            context = context[:MAX_CONTEXT_CHARS] + " …(truncated)"
        prompt = f"Question: {question}\n\nRetrieved records ({len(rows)}):\n{context}"
        return self._generate(prompt, system=ANSWER_RULES)

    # -- End to end -------------------------------------------------------- #
    def ask(
        self,
        question: str,
        max_attempts: int = 2,
        on_step: Callable[[str], None] | None = None,
    ) -> GraphRAGResult:
        """Run with request-local callbacks, diagnostics, and fallback selection.

        The cached engine coordinates shared clients and vocabulary only. A
        shallow worker snapshot keeps per-call assignments off that shared
        engine; result diagnostics belong to the returned GraphRAGResult.
        """
        worker = copy(self)
        worker.vocabulary = self.vocabulary  # populate/reuse the coordinator cache
        return worker._ask(question, max_attempts=max_attempts, on_step=on_step)

    def _ask(
        self,
        question: str,
        max_attempts: int = 2,
        on_step: Callable[[str], None] | None = None,
    ) -> GraphRAGResult:
        """Execute on a private worker, never directly on the cached engine."""
        started = time.monotonic()

        def step(msg: str) -> None:
            if on_step:
                on_step(f"{msg} · {time.monotonic() - started:.1f}s")

        res = GraphRAGResult(question=question)
        self.on_provider_step = step
        self.last_provider = self.last_model = ""
        self.last_attempted_provider = self.last_attempted_model = ""
        self.last_fallback_reason = ""
        if self._vocab is None:
            self._vocab = self.vocabulary()
            step(f"Loaded live vocabulary from Neo4j ({sum(map(len, self._vocab.values()))} values)")
        error = ""
        for attempt in range(1, max_attempts + 1):
            res.attempts = attempt
            try:
                step("Asking Gemini or OpenRouter free model to write Cypher" + (" (self-correction)" if error else ""))
                res.cypher = self.text_to_cypher(question, res.cypher, error)
                if not is_read_only(res.cypher):
                    raise ValueError("Generated query is not read-only; refusing to run it.")
                res.cypher = ensure_limit(res.cypher)
                step("Cypher ready, running it in Neo4j")
                res.rows = self.read(res.cypher)
                step(f"Neo4j returned {len(res.rows)} rows")
                error = ""
                break
            except Exception as exc:
                error = str(exc)
                step(f"Failed: {error[:160]}")
                transaction_timeout = str(getattr(exc, "code", "") or "").startswith(
                    "Neo.ClientError.Transaction.TransactionTimedOut"
                )
                if isinstance(exc, QueryBudgetExceeded) or transaction_timeout or classify_error(error) != "other":
                    break  # infrastructure failure (Gemini / Neo4j): don't ask the LLM to "fix" it
                # otherwise: a bad query — retry once with the error fed back
        res.model = self.last_model or self.last_attempted_model or self.model
        res.provider = self.last_provider or self.last_attempted_provider
        res.fallback_reason = self.last_fallback_reason
        if error:
            res.error = error
            return res
        res.coins = collect_coins(res.rows)
        try:
            step("Asking the available model for a grounded answer")
            res.answer = self.grounded_answer(question, res.rows)
            step("Answer ready")
        except Exception as exc:  # facts are retrieved; still show them
            res.answer_error = str(exc)
        res.model = self.last_model or self.last_attempted_model or self.model
        res.provider = self.last_provider or self.last_attempted_provider
        res.fallback_reason = self.last_fallback_reason
        return res
