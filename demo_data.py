"""Load a local Numista-shaped export; keep synthetic fallback records for CI."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def _text(value: Any) -> str:
    if isinstance(value, dict):
        value = value.get("text") or value.get("name") or ""
    return str(value or "").strip()


def load_catalog(path: str | Path = "data/coins.json") -> list[dict[str, Any]]:
    """Normalize a JSON array of coin records for the local explorer."""
    source = Path(path)
    if not source.is_file():
        return []
    with source.open(encoding="utf-8") as handle:
        payload = json.load(handle)
    if isinstance(payload, dict):
        payload = payload.get("types") or payload.get("coins") or payload.get("items") or []
    if not isinstance(payload, list):
        raise ValueError("Catalogue JSON must be a list or an object wrapping a list")

    records = []
    for row in payload:
        if not isinstance(row, dict) or row.get("id") is None:
            continue
        issuer = row.get("issuer") if isinstance(row.get("issuer"), dict) else {}
        refs = row.get("references") or []
        references = []
        for ref in refs:
            if not isinstance(ref, dict):
                continue
            cat = ref.get("catalogue") or {}
            cat_name = _text(cat.get("code") if isinstance(cat, dict) else cat)
            number = _text(ref.get("number"))
            if cat_name and number:
                references.append(f"{cat_name} {number}")
        years = [row.get(k) for k in ("min_year", "max_year")]
        years = [int(y) for y in years if isinstance(y, (int, float))]
        def year_label(y: int) -> str:
            return f"{abs(y)} BC" if y < 0 else f"AD {y}"
        period = " – ".join(dict.fromkeys(year_label(y) for y in years)) or "Date unknown"
        obv_value = row.get("obverse")
        rev_value = row.get("reverse")
        obverse = obv_value if isinstance(obv_value, dict) else {}
        reverse = rev_value if isinstance(rev_value, dict) else {}
        tags = row.get("tags") if isinstance(row.get("tags"), list) else []
        records.append({
            "id": row["id"],
            "title": _text(row.get("title")) or f"Coin #{row['id']}",
            "city": _text(issuer.get("name")) or "Unknown issuer",
            "period": period,
            "metal": _text(row.get("composition")) or "Unknown",
            "motif": ", ".join(str(t) for t in tags) or "Not listed",
            "reference": "; ".join(references) or "No catalogue references listed",
            "url": row.get("url") or f"https://en.numista.com/catalogue/pieces{row['id']}.html",
            "obverse_description": _text(obverse.get("description")),
            "reverse_description": _text(reverse.get("description")),
            "obverse_image": obverse.get("thumbnail") or obverse.get("picture"),
            "reverse_image": reverse.get("thumbnail") or reverse.get("picture"),
            "image_credits": sorted({
                str(side.get("picture_copyright"))
                for side in (obverse, reverse)
                if isinstance(side, dict) and side.get("picture_copyright")
            }),
        })
    return records


DEMO = [
    {"id": 101, "title": "Bronze unit with an eagle", "city": "Olbia", "period": "Classical", "metal": "Bronze", "motif": "Eagle", "reference": "Demo catalogue O-01", "url": "https://en.numista.com/"},
    {"id": 102, "title": "Silver drachm with a marine motif", "city": "Chersonesus", "period": "Hellenistic", "metal": "Silver", "motif": "Marine animal", "reference": "Demo catalogue C-02", "url": "https://en.numista.com/"},
    {"id": 103, "title": "Provincial bronze issue", "city": "Tyra", "period": "Roman provincial", "metal": "Bronze", "motif": "Caduceus", "reference": "Demo catalogue T-03", "url": "https://en.numista.com/"},
]
