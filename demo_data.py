"""Load a local Numista-shaped export; keep synthetic fallback records for CI."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from graph_store import load_numista_json


def _year_label(year: int | float | None) -> str:
    if year is None:
        return ""
    number = int(year)
    return f"{abs(number)} BC" if number < 0 else f"AD {number}"


def load_catalog(path: str | Path = "data/coins.json") -> list[dict[str, Any]]:
    """Normalize local records for the UI, preserving source and image credits."""
    source = Path(path)
    if not source.is_file():
        return []
    coins = load_numista_json(source)
    records = []
    for coin in coins:
        years = [_year_label(coin.get("min_year")), _year_label(coin.get("max_year"))]
        years = [year for year in years if year]
        period = " – ".join(dict.fromkeys(years)) or "Date unknown"
        records.append({
            **coin,
            "city": coin["issuer_name"] or "Unknown issuer",
            "metal": coin["composition"] or "Unknown",
            "motif": ", ".join(coin["tags"]) or "Not listed",
            "reference": "; ".join(coin["references"]) or "No catalogue references listed",
            "image_credits": sorted({credit for credit in (coin["obverse_copyright"], coin["reverse_copyright"]) if credit}),
            "rulers": sorted({ruler["name"] for ruler in coin["rulers"]}),
            "dynasties": sorted({ruler["dynasty"]["name"] for ruler in coin["rulers"] if ruler["dynasty"]}),
            "mints": sorted({mint["name"] for mint in coin["mints"]}),
            "period": period,
        })
    return records


DEMO = [
    {"id": 101, "title": "Bronze unit with an eagle", "city": "Olbia", "period": "Classical", "metal": "Bronze", "motif": "Eagle", "reference": "Demo catalogue O-01", "url": "https://en.numista.com/"},
    {"id": 102, "title": "Silver drachm with a marine motif", "city": "Chersonesus", "period": "Hellenistic", "metal": "Silver", "motif": "Marine animal", "reference": "Demo catalogue C-02", "url": "https://en.numista.com/"},
    {"id": 103, "title": "Provincial bronze issue", "city": "Tyra", "period": "Roman provincial", "metal": "Bronze", "motif": "Caduceus", "reference": "Demo catalogue T-03", "url": "https://en.numista.com/"},
]
