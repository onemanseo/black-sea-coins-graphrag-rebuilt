"""Unit tests for the pure parts of the pipeline (no Neo4j / Gemini needed).

    python -m unittest discover -s tests
"""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from graphrag import (  # noqa: E402
    build_cypher_prompt,
    classify_error,
    collect_coins,
    ensure_limit,
    extract_cypher,
    format_period,
    pick_fallback_model,
    image_url,
    is_read_only,
)


NUMISTA_SAMPLE = {
    "id": 149982,
    "url": "https://en.numista.com/catalogue/pieces149982.html",
    "title": "AE (Julia Domna)",
    "issuer": {"code": "tyra_rom_prov", "name": "Tyra"},
    "min_year": 193,
    "max_year": 211,
    "ruler": [
        {
            "id": 7,
            "name": "Julia Domna",
            "wikidata_id": "Q233878",
            "nomisma_id": "julia_domna",
            "group": {"id": 3, "name": "Severan dynasty"},
        }
    ],
    "composition": {"text": "Bronze"},
    "technique": {"text": "Hammered"},
    "weight": "5.1",
    "size": 21,
    "obverse": {
        "description": "Draped bust of Julia Domna right",
        "lettering": "ΙΟΥΛΙΑ ΔΟΜΝΑ",
        "picture": "https://en.numista.com/catalogue/photos/x/obv-original.jpg",
        "thumbnail": "https://en.numista.com/catalogue/photos/x/obv-180.jpg",
    },
    "reverse": {"description": "Deer standing right"},
    "reverse_img": "images/149982_reverse.jpg",
    "mints": [{"id": 1, "name": "Tyras, Moesia"}],
    "references": [
        {"catalogue": {"id": 1, "code": "Anokhin"}, "number": "222"},
        {"catalogue": {"id": 2, "code": "SNG BM Black Sea"}, "number": "1234"},
    ],
    "tags": ["Deer or cervid", "Deer or cervid"],
}


class GraphRAGTests(unittest.TestCase):
    def test_extract_cypher_from_fenced_reply(self):
        reply = "Here you go:\n```cypher\nMATCH (c:Coin) RETURN c LIMIT 5;\n```"
        self.assertEqual(extract_cypher(reply), "MATCH (c:Coin) RETURN c LIMIT 5")

    def test_read_only_guard(self):
        self.assertTrue(is_read_only("MATCH (c:Coin) WHERE c.title CONTAINS 'SET' RETURN c"))
        self.assertTrue(is_read_only("MATCH (c:Coin) RETURN c.offset"))
        for bad in [
            "MATCH (c) DETACH DELETE c",
            "MATCH (c:Coin) SET c.x = 1",
            "MERGE (c:Coin {id: 1})",
            "CALL dbms.components()",
            "LOAD CSV FROM 'x' AS row RETURN row",
        ]:
            self.assertFalse(is_read_only(bad), bad)

    def test_ensure_limit(self):
        self.assertTrue(ensure_limit("MATCH (c) RETURN c").endswith("LIMIT 50"))
        self.assertTrue(ensure_limit("MATCH (c) RETURN c LIMIT 1000").endswith("LIMIT 50"))
        self.assertTrue(ensure_limit("MATCH (c) RETURN c LIMIT 5").endswith("LIMIT 5"))

    def test_image_url_and_period(self):
        self.assertIsNone(image_url("images/52724_obverse.jpg"))
        self.assertEqual(image_url("https://a/b.jpg"), "https://a/b.jpg")
        self.assertEqual(format_period(-350, -300), "350 BC – 300 BC")
        self.assertEqual(format_period(180, 180), "AD 180")

    def test_collect_coins_merges_context(self):
        coin = {"id": 1, "title": "AE", "url": "u"}
        rows = [
            {"coin": coin, "rulers": ["Commodus"], "issuer": "Tyra"},
            {"coin": coin, "rulers": ["Commodus"], "issuer": "Tyra"},
        ]
        cards = collect_coins(rows)
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0]["context"], {"rulers": ["Commodus"], "issuer": "Tyra"})

    def test_pick_fallback_model(self):
        names = [
            "models/gemini-2.0-flash", "models/gemini-3.5-flash-lite",
            "models/gemini-3.5-flash-preview-05", "models/gemini-3.5-flash-image",
            "models/gemini-3.5-pro", "models/text-embedding-004", "models/gemini-3.5-flash",
        ]
        self.assertEqual(pick_fallback_model(names), "gemini-3.5-flash")
        self.assertEqual(pick_fallback_model(names[:2]), "gemini-3.5-flash-lite")
        self.assertIsNone(pick_fallback_model(["models/gemini-3.5-pro"]))
        self.assertEqual(pick_fallback_model(names, exclude=("gemini-3.5-flash",)), "gemini-3.5-flash-lite")

    def test_classify_error(self):
        self.assertEqual(classify_error("503 UNAVAILABLE. This model is currently experiencing high demand"), "gemini_busy")
        self.assertEqual(classify_error("429 RESOURCE_EXHAUSTED"), "gemini_quota")
        self.assertEqual(classify_error("404 NOT_FOUND. This model models/x is no longer available"), "gemini_model")
        self.assertEqual(classify_error("ServiceUnavailable: Unable to retrieve routing information"), "neo4j")
        self.assertEqual(classify_error("Neo.ClientError.Security.Unauthorized"), "neo4j")
        # a bad generated query must stay retryable by the LLM
        self.assertEqual(classify_error("Neo.ClientError.Statement.SyntaxError: Invalid input"), "other")
        self.assertEqual(classify_error("Generated query is not read-only"), "other")
        self.assertEqual(classify_error("httpx.ReadTimeout: The read operation timed out"), "timeout")

    def test_prompt_contains_schema_and_vocab(self):
        p = build_cypher_prompt("question", {"Tag.name": ["Eagle"]})
        self.assertIn("STRUCK_UNDER", p)
        self.assertIn('"Eagle"', p)
        self.assertTrue(p.rstrip().endswith("Cypher:"))


if __name__ == "__main__":
    unittest.main()
