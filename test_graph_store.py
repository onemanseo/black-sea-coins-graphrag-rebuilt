import unittest

from graph_store import CONSTRAINTS, UPSERT_BATCH, import_coins, normalise_coin


class FakeResult:
    def __init__(self, total=0):
        self.total = total

    def data(self):
        return [{"processed": self.total}]

    def consume(self):
        return None


class FakeTx:
    def __init__(self):
        self.batches = []

    def run(self, query, **params):
        self.batches.append((query, params["coins"]))
        return FakeResult(len(params["coins"]))


class FakeSession:
    def __init__(self, driver):
        self.driver = driver

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def run(self, query):
        self.driver.constraints.append(query)
        return FakeResult()

    def execute_write(self, callback, batch):
        tx = FakeTx()
        result = callback(tx, batch)
        self.driver.batches.extend(tx.batches)
        return result


class FakeDriver:
    def __init__(self):
        self.constraints = []
        self.batches = []

    def session(self, database):
        self.database = database
        return FakeSession(self)


class GraphNormalisationTests(unittest.TestCase):
    def test_numista_record_maps_to_safe_graph_payload(self):
        item = normalise_coin({
            "id": 99, "title": "Bronze coin", "url": "https://en.numista.com/99",
            "issuer": {"code": "olbia", "name": "Olbia"},
            "min_year": -300, "max_year": -250, "size": 24,
            "weight": 9.1, "composition": {"text": "Bronze"},
            "technique": {"text": "Hammered"}, "tags": ["Eagle"],
            "mints": [{"id": 1, "name": "Olbia"}],
            "ruler": [{"id": 2, "name": "Ruler", "group": {"id": 3, "name": "Dynasty"}}],
            "references": [{"catalogue": {"code": "SNG"}, "number": "12"}],
            "obverse": {"description": "Head", "thumbnail": "https://en.numista.com/p/a.jpg", "picture_copyright": "Photo owner"},
            "reverse": {"description": "Eagle"},
            "_downloaded_image_paths": ["/private/path/image.jpg"],
        })
        self.assertEqual(item["id"], 99)
        self.assertEqual(item["issuer"]["name"], "Olbia")
        self.assertEqual(item["rulers"][0]["dynasty"]["name"], "Dynasty")
        self.assertEqual(item["reference_nodes"][0]["uid"], "SNG 12")
        self.assertEqual(item["obverse_copyright"], "Photo owner")
        self.assertNotIn("/private/path", repr(item))

    def test_graph_schema_matches_existing_aura_database(self):
        constraints = "\n".join(CONSTRAINTS)
        self.assertIn(":CatalogRef", constraints)
        self.assertIn(":Tag", constraints)
        self.assertNotIn(":CatalogueReference", constraints)
        self.assertNotIn(":Motif", constraints)
        self.assertIn("MERGE (c)-[:LISTED_IN]->(cr)", UPSERT_BATCH)
        self.assertIn("MERGE (c)-[:HAS_MOTIF]->(tg)", UPSERT_BATCH)
        self.assertNotIn("HAS_REFERENCE", UPSERT_BATCH)

    def test_non_numista_url_is_replaced(self):
        item = normalise_coin({"id": 5, "url": "javascript:alert(1)"})
        self.assertEqual(item["url"], "https://en.numista.com/5")

    def test_invalid_records_are_rejected(self):
        with self.assertRaises(ValueError):
            normalise_coin({"title": "missing id"})

    def test_import_is_batched_and_uses_fixed_constraints(self):
        driver = FakeDriver()
        coins = [normalise_coin({"id": n, "title": f"Coin {n}"}) for n in range(5)]
        count = import_coins(driver, coins, "neo4j", batch_size=2)
        self.assertEqual(count, 5)
        self.assertEqual(len(driver.constraints), len(CONSTRAINTS))
        self.assertEqual([len(batch) for _, batch in driver.batches], [2, 2, 1])
        self.assertTrue(all(query == UPSERT_BATCH for query, _ in driver.batches))


if __name__ == "__main__":
    unittest.main()
