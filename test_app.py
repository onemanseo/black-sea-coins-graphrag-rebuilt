import unittest

from demo_data import DEMO

class DemoCatalogTests(unittest.TestCase):
    def test_demo_records_are_present_and_unique(self):
        ids = [row["id"] for row in DEMO]
        self.assertTrue(ids)
        self.assertEqual(len(ids), len(set(ids)))

    def test_every_record_has_display_fields(self):
        required = {"title", "city", "period", "metal", "motif", "reference", "url"}
        self.assertTrue(all(required <= row.keys() for row in DEMO))

if __name__ == "__main__":
    unittest.main()
