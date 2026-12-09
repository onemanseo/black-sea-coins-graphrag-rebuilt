import json
import tempfile
import unittest
from pathlib import Path

from demo_data import DEMO, load_catalog

class CatalogTests(unittest.TestCase):
    def test_synthetic_fallback_is_nonempty_and_unique(self):
        ids = [row["id"] for row in DEMO]
        self.assertTrue(ids)
        self.assertEqual(len(ids), len(set(ids)))

    def test_every_fallback_record_has_display_fields(self):
        required = {"title", "city", "period", "metal", "motif", "reference", "url"}
        self.assertTrue(all(required <= row.keys() for row in DEMO))

    def test_load_numista_export_and_preserve_image_credit(self):
        source = [{
            "id": 7, "title": "Test coin", "url": "https://en.numista.com/7",
            "issuer": {"name": "Olbia"}, "min_year": -300, "max_year": -250,
            "composition": {"text": "Bronze"}, "tags": ["Eagle"],
            "references": [{"catalogue": {"code": "TestCat"}, "number": "12"}],
            "obverse": {"description": "Head", "thumbnail": "https://en.numista.com/a.jpg", "picture_copyright": "Photographer"},
            "reverse": {"description": "Bird"},
        }]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "coins.json"
            path.write_text(json.dumps(source), encoding="utf-8")
            rows = load_catalog(path)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["city"], "Olbia")
        self.assertEqual(rows[0]["period"], "300 BC – 250 BC")
        self.assertEqual(rows[0]["reference"], "TestCat 12")
        self.assertEqual(rows[0]["image_credits"], ["Photographer"])
        self.assertEqual(rows[0]["obverse_image"], "https://en.numista.com/a.jpg")

    def test_missing_file_returns_empty(self):
        self.assertEqual(load_catalog("/definitely/not/a/catalog.json"), [])

if __name__ == "__main__":
    unittest.main()
