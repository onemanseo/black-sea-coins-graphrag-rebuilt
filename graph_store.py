"""Numista JSON normalization and idempotent Neo4j import/read helpers."""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import urlparse


CONSTRAINTS = (
    "CREATE CONSTRAINT coin_id IF NOT EXISTS FOR (n:Coin) REQUIRE n.id IS UNIQUE",
    "CREATE CONSTRAINT issuer_code IF NOT EXISTS FOR (n:Issuer) REQUIRE n.code IS UNIQUE",
    "CREATE CONSTRAINT mint_id IF NOT EXISTS FOR (n:Mint) REQUIRE n.id IS UNIQUE",
    "CREATE CONSTRAINT ruler_id IF NOT EXISTS FOR (n:Ruler) REQUIRE n.id IS UNIQUE",
    "CREATE CONSTRAINT dynasty_id IF NOT EXISTS FOR (n:Dynasty) REQUIRE n.id IS UNIQUE",
    "CREATE CONSTRAINT tag_name IF NOT EXISTS FOR (n:Tag) REQUIRE n.name IS UNIQUE",
    "CREATE CONSTRAINT catref_uid IF NOT EXISTS FOR (n:CatalogRef) REQUIRE n.uid IS UNIQUE",
)

# Coin edges are owned by this importer; target nodes remain shared.
# A present ruler supplies global dynasty metadata, including explicit absence.
UPSERT_BATCH = """
UNWIND $coins AS row
MERGE (c:Coin {id: row.id})
SET c.title = row.title, c.url = row.url,
    c.min_year = row.min_year, c.max_year = row.max_year,
    c.weight = row.weight, c.size = row.size,
    c.composition = row.composition, c.technique = row.technique,
    c.search_text = row.search_text, c.tags = row.tags,
    c.references = row.references,
    c.obverse_desc = row.obverse_description,
    c.reverse_desc = row.reverse_description,
    c.obverse_lettering = row.obverse_lettering,
    c.reverse_lettering = row.reverse_lettering,
    c.obverse_img = row.obverse_image, c.reverse_img = row.reverse_image,
    c.obverse_copyright = row.obverse_copyright,
    c.reverse_copyright = row.reverse_copyright,
    c.issuer_name = row.issuer_name
FOREACH (old IN [(c)-[rel:ISSUED_BY|MINTED_AT|STRUCK_UNDER|HAS_MOTIF|LISTED_IN]->() | rel] |
    DELETE old
)
FOREACH (i IN CASE WHEN row.issuer IS NULL THEN [] ELSE [row.issuer] END |
    MERGE (issuer:Issuer {code: i.code})
    SET issuer.name = i.name
    MERGE (c)-[:ISSUED_BY]->(issuer)
)
FOREACH (m IN row.mints |
    MERGE (mint:Mint {id: m.id})
    SET mint.name = m.name
    MERGE (c)-[:MINTED_AT]->(mint)
)
FOREACH (r IN row.rulers |
    MERGE (ruler:Ruler {id: r.id})
    SET ruler.name = r.name, ruler.wikidata_id = r.wikidata_id
    MERGE (c)-[:STRUCK_UNDER]->(ruler)
    FOREACH (old IN [(ruler)-[rel:BELONGS_TO_DYNASTY]->() | rel] | DELETE old)
    FOREACH (d IN CASE WHEN r.dynasty IS NULL THEN [] ELSE [r.dynasty] END |
        MERGE (dynasty:Dynasty {id: d.id})
        SET dynasty.name = d.name
        MERGE (ruler)-[:BELONGS_TO_DYNASTY]->(dynasty)
    )
)
FOREACH (t IN row.tags |
    MERGE (tg:Tag {name: t})
    MERGE (c)-[:HAS_MOTIF]->(tg)
)
FOREACH (ref IN row.reference_nodes |
    MERGE (cr:CatalogRef {uid: ref.uid})
    SET cr.catalogue = ref.catalogue, cr.number = ref.number
    MERGE (c)-[:LISTED_IN]->(cr)
)
RETURN count(c) AS processed
"""


def _text(value: Any) -> str:
    if isinstance(value, dict):
        value = value.get("text") or value.get("name") or ""
    return str(value or "").strip()


def _safe_numista_url(value: Any, coin_id: int) -> str:
    candidate = str(value or "")
    parsed = urlparse(candidate)
    if parsed.scheme == "https" and parsed.hostname == "en.numista.com":
        return candidate
    return f"https://en.numista.com/{coin_id}"


def _num(value: Any) -> float | int | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(result):
        return None
    return int(result) if result.is_integer() else result


def _image_url(side: Any) -> str | None:
    if not isinstance(side, dict):
        return None
    value = str(side.get("thumbnail") or side.get("picture") or "")
    parsed = urlparse(value)
    if parsed.scheme == "https" and parsed.hostname == "en.numista.com":
        return value
    return None


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def normalise_coin(row: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(row, dict) or row.get("id") is None:
        raise ValueError("Each coin record must be an object with an id")
    try:
        coin_id = int(row["id"])
    except (TypeError, ValueError):
        raise ValueError("Coin id must be an integer") from None
    issuer_obj = _as_dict(row.get("issuer"))
    issuer_name = _text(issuer_obj.get("name"))
    issuer_code = _text(issuer_obj.get("code")) or issuer_name.casefold().replace(" ", "-")
    issuer = {"code": issuer_code, "name": issuer_name} if issuer_code and issuer_name else None

    mints = []
    for mint in _as_list(row.get("mints")):
        if isinstance(mint, str):
            name, identifier = mint.strip(), mint.strip().casefold()
        elif isinstance(mint, dict):
            name = _text(mint.get("name"))
            identifier = str(mint.get("id") or name.casefold())
        else:
            continue
        if name:
            mints.append({"id": identifier, "name": name})

    rulers = []
    for ruler in _as_list(row.get("ruler")):
        if not isinstance(ruler, dict) or not _text(ruler.get("name")):
            continue
        name = _text(ruler.get("name"))
        group = _as_dict(ruler.get("group"))
        dynasty_name = _text(group.get("name"))
        dynasty = None
        if dynasty_name:
            dynasty = {"id": str(group.get("id") or dynasty_name.casefold()), "name": dynasty_name}
        rulers.append({
            "id": str(ruler.get("id") or name.casefold()),
            "name": name,
            "wikidata_id": _text(ruler.get("wikidata_id")) or None,
            "dynasty": dynasty,
        })

    reference_nodes = []
    reference_labels = []
    for ref in _as_list(row.get("references")):
        if not isinstance(ref, dict):
            continue
        cat = ref.get("catalogue")
        cat_code = _text(_as_dict(cat).get("code")) if isinstance(cat, dict) else _text(cat)
        number = _text(ref.get("number"))
        if not cat_code and not number:
            continue
        label = " ".join(part for part in (cat_code, number) if part)
        uid = f"{cat_code} {number}" if cat_code and number else label
        reference_nodes.append({"uid": uid, "label": label, "catalogue": cat_code, "number": number})
        reference_labels.append(label)

    obverse = _as_dict(row.get("obverse"))
    reverse = _as_dict(row.get("reverse"))
    tags = sorted({_text(tag) for tag in _as_list(row.get("tags")) if _text(tag)})
    obverse_description = _text(obverse.get("description"))
    reverse_description = _text(reverse.get("description"))
    obverse_lettering = _text(obverse.get("lettering"))
    reverse_lettering = _text(reverse.get("lettering"))
    composition = _text(row.get("composition"))
    title = _text(row.get("title")) or f"Coin #{coin_id}"
    search_text = " ".join((title, composition, issuer_name, *tags, *reference_labels,
                            obverse_description, reverse_description,
                            obverse_lettering, reverse_lettering)).strip()
    return {
        "id": coin_id,
        "title": title,
        "url": _safe_numista_url(row.get("url"), coin_id),
        "issuer": issuer,
        "issuer_name": issuer_name,
        "min_year": _num(row.get("min_year")),
        "max_year": _num(row.get("max_year")),
        "weight": _num(row.get("weight")),
        "size": _num(row.get("size")),
        "composition": composition,
        "technique": _text(row.get("technique")),
        "search_text": search_text,
        "tags": tags,
        "references": reference_labels,
        "reference_nodes": reference_nodes,
        "mints": mints,
        "rulers": rulers,
        "obverse_description": obverse_description,
        "reverse_description": reverse_description,
        "obverse_lettering": obverse_lettering,
        "reverse_lettering": reverse_lettering,
        "obverse_image": _image_url(obverse),
        "reverse_image": _image_url(reverse),
        "obverse_copyright": _text(obverse.get("picture_copyright")),
        "reverse_copyright": _text(reverse.get("picture_copyright")),
    }


def load_numista_json(path: str | Path) -> list[dict[str, Any]]:
    with Path(path).open(encoding="utf-8") as handle:
        rows = json.load(handle)
    if isinstance(rows, dict):
        rows = rows.get("types") or rows.get("coins") or rows.get("items")
    if not isinstance(rows, list):
        raise ValueError("Coin export must contain a JSON array")
    coins = [normalise_coin(row) for row in rows]
    ids = [coin["id"] for coin in coins]
    if len(ids) != len(set(ids)):
        raise ValueError("Catalogue export contains duplicate coin ids")
    return coins


def ensure_constraints(driver: Any, database: str) -> None:
    with driver.session(database=database or None) as session:
        for statement in CONSTRAINTS:
            session.run(statement).consume()


def _write_batch(tx: Any, batch: list[dict[str, Any]]) -> int:
    result = tx.run(UPSERT_BATCH, coins=batch)
    records = result.data()
    return int(records[0]["processed"]) if records else 0


def import_coins(driver: Any, coins: list[dict[str, Any]], database: str, batch_size: int = 50) -> int:
    """Apply unique normalized snapshots, atomically per batch, not per catalogue.

    Shared ruler dynasty assignments must agree across the complete input.
    Only imported coin edges and explicitly present ruler metadata are replaced.
    """
    if batch_size < 1 or batch_size > 500:
        raise ValueError("batch_size must be between 1 and 500")
    # A ruler is shared by coins. Replacement cannot choose two incompatible
    # dynasty snapshots; check the whole import before even writing schema.
    ids = [coin["id"] for coin in coins]
    if len(ids) != len(set(ids)):
        raise ValueError("Catalogue import contains duplicate coin ids")
    dynasties: dict[str, str | None] = {}
    for coin in coins:
        for ruler in coin["rulers"]:
            ruler_id = ruler["id"]
            dynasty_id = ruler["dynasty"]["id"] if ruler["dynasty"] is not None else None
            if ruler_id in dynasties and dynasties[ruler_id] != dynasty_id:
                raise ValueError("Conflicting dynasty assignments for the same ruler")
            dynasties[ruler_id] = dynasty_id
    ensure_constraints(driver, database)
    imported = 0
    with driver.session(database=database or None) as session:
        for start in range(0, len(coins), batch_size):
            batch = coins[start:start + batch_size]
            imported += session.execute_write(_write_batch, batch)
    return imported


def search_coins(driver: Any, database: str, query: str, params: dict[str, Any]) -> list[dict[str, Any]]:
    with driver.session(database=database or None) as session:
        return session.execute_read(lambda tx: tx.run(query, **params).data())


def get_graph_stats(driver: Any, database: str) -> dict[str, int]:
    labels = ("Coin", "CatalogRef", "Tag", "Dynasty", "Mint", "Ruler", "Issuer")
    result: dict[str, int] = {}
    with driver.session(database=database or None) as session:
        for label in labels:
            record = session.run(f"MATCH (n:{label}) RETURN count(n) AS total").single()
            result[label] = int(record["total"]) if record else 0
    return result


def create_driver(uri: str, username: str, password: str) -> Any:
    from neo4j import GraphDatabase
    driver = GraphDatabase.driver(uri, auth=(username, password))
    try:
        driver.verify_connectivity()
    except Exception:
        driver.close()
        raise
    return driver
