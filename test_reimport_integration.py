"""Opt-in importer QA. Only a disposable fixed loopback Neo4j is permitted."""

import os
import unittest
import uuid

from neo4j import GraphDatabase

from graph_store import import_coins, normalise_coin


@unittest.skipUnless(
    os.environ.get("NEO4J_TEST_URI"), "disposable Neo4j not configured"
)
class LiveReimportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        uri = os.environ["NEO4J_TEST_URI"]
        if uri != "bolt://127.0.0.1:17687":
            raise RuntimeError(
                "Importer QA only permits its fixed disposable loopback endpoint."
            )
        cls.driver = GraphDatabase.driver(
            uri,
            auth=None,
            connection_timeout=5,
            connection_acquisition_timeout=5,
            max_transaction_retry_time=0,
        )
        try:
            cls.driver.verify_connectivity()
        except Exception:
            cls.driver.close()
            raise

    @classmethod
    def tearDownClass(cls):
        cls.driver.close()

    def setUp(self):
        token = uuid.uuid4().hex
        self.prefix = "ReimportQA_" + token + "_"
        self.base_id = int(token[:12], 16) << 8
        self.coin_ids = set()

    def tearDown(self):
        # Every fixture identity is unique; never remove non-fixture data or schema.
        self.query(
            "MATCH (n) WHERE (n:Coin AND n.id IN $ids) OR "
            'any(k IN ["code", "id", "name", "uid"] WHERE toString(n[k]) STARTS WITH $prefix) '
            "DETACH DELETE n",
            ids=list(self.coin_ids),
            prefix=self.prefix,
        )

    def query(self, text, **params):
        records, _, _ = self.driver.execute_query(
            text, parameters_=params, database_="neo4j"
        )
        return [record.data() for record in records]

    def coin(self, slot=0, version="old"):
        identifier = self.base_id + slot
        self.coin_ids.add(identifier)
        p = self.prefix
        return normalise_coin(
            {
                "id": identifier,
                "title": p + version,
                "issuer": {
                    "code": p + "issuer-" + version,
                    "name": p + "Issuer " + version,
                },
                "mints": [{"id": p + "mint-" + version, "name": p + "Mint " + version}],
                "ruler": [
                    {
                        "id": p + "ruler-" + version,
                        "name": p + "Ruler " + version,
                        "group": {
                            "id": p + "dynasty-" + version,
                            "name": p + "Dynasty " + version,
                        },
                    }
                ],
                "tags": [p + "tag-" + version],
                "references": [{"catalogue": p + "SNG", "number": version}],
            }
        )

    def edges(self, identifier):
        rows = self.query(
            "MATCH (c:Coin {id: $id})-[r]->(n) "
            'WHERE type(r) IN ["ISSUED_BY", "MINTED_AT", "STRUCK_UNDER", "HAS_MOTIF", "LISTED_IN"] '
            "RETURN type(r) AS type, coalesce(n.code, n.uid, n.id, n.name) AS key",
            id=identifier,
        )
        return {(row["type"], row["key"]) for row in rows}

    def expected_edges(self, coin):
        pairs = []
        if coin["issuer"] is not None:
            pairs.append(("ISSUED_BY", coin["issuer"]["code"]))
        pairs.extend(("MINTED_AT", value["id"]) for value in coin["mints"])
        pairs.extend(("STRUCK_UNDER", value["id"]) for value in coin["rulers"])
        pairs.extend(("HAS_MOTIF", value) for value in coin["tags"])
        pairs.extend(("LISTED_IN", value["uid"]) for value in coin["reference_nodes"])
        return set(pairs)

    def test_present_shared_ruler_dynasty_is_replaced_or_cleared(self):
        for slot, dynasty_present in enumerate((True, False)):
            with self.subTest(dynasty_present=dynasty_present):
                original = self.coin(slot)
                original["rulers"][0]["id"] = self.prefix + f"shared-ruler-{slot}"
                peer = self.coin(slot + 10)
                peer["rulers"] = original["rulers"]
                replacement = self.coin(slot, "new")
                replacement["rulers"][0]["id"] = original["rulers"][0]["id"]
                if not dynasty_present:
                    replacement["rulers"][0]["dynasty"] = None
                self.assertEqual(
                    import_coins(self.driver, [original, peer], "neo4j"), 2
                )
                peer_edges = self.edges(peer["id"])
                self.assertEqual(import_coins(self.driver, [replacement], "neo4j"), 1)
                actual = self.query(
                    "MATCH (:Ruler {id: $id})-[:BELONGS_TO_DYNASTY]->(d) "
                    "RETURN d.id AS id",
                    id=original["rulers"][0]["id"],
                )
                expected = (
                    {replacement["rulers"][0]["dynasty"]["id"]}
                    if dynasty_present
                    else set()
                )
                self.assertEqual({row["id"] for row in actual}, expected)
                self.assertEqual(self.edges(peer["id"]), peer_edges)

    def test_unicode_and_query_looking_values_remain_literal_data(self):
        original = self.coin()
        replacement = self.coin(version="Ολβία 🪙 ' ` // DELETE n")
        import_coins(self.driver, [original], "neo4j")
        self.assertEqual(import_coins(self.driver, [replacement], "neo4j"), 1)
        self.assertEqual(self.edges(original["id"]), self.expected_edges(replacement))

    def test_repeated_shared_ruler_entries_have_one_current_dynasty(self):
        coins = [self.coin(0), self.coin(1)]
        for coin in coins:
            coin["rulers"] *= 2
        for _ in range(2):
            self.assertEqual(import_coins(self.driver, coins, "neo4j", batch_size=2), 2)
            for coin in coins:
                self.assertEqual(self.edges(coin["id"]), self.expected_edges(coin))
            self.assertEqual(
                self.query(
                    "MATCH (:Ruler {id: $id})-[r:BELONGS_TO_DYNASTY]->() "
                    "RETURN count(r) AS n",
                    id=coins[0]["rulers"][0]["id"],
                ),
                [{"n": 1}],
            )

    def test_reimport_replaces_all_coin_owned_relationships(self):
        original, replacement = self.coin(), self.coin(version="new")
        self.assertEqual(import_coins(self.driver, [original], "neo4j"), 1)
        self.assertEqual(self.edges(original["id"]), self.expected_edges(original))
        self.assertEqual(import_coins(self.driver, [replacement], "neo4j"), 1)
        self.assertEqual(self.edges(original["id"]), self.expected_edges(replacement))

    def test_missing_optional_data_clears_coin_edges_but_not_unmentioned_ruler(self):
        original = self.coin()
        import_coins(self.driver, [original], "neo4j")
        blank = normalise_coin({"id": original["id"], "title": "Blank snapshot"})
        self.assertEqual(import_coins(self.driver, [blank], "neo4j"), 1)
        self.assertEqual(self.edges(original["id"]), set())
        self.assertEqual(
            self.query(
                "MATCH (c:Coin {id: $id}) RETURN c.title AS title", id=original["id"]
            ),
            [{"title": "Blank snapshot"}],
        )
        dynasty = self.query(
            "MATCH (:Ruler {id: $id})-[:BELONGS_TO_DYNASTY]->(d) RETURN d.id AS id",
            id=original["rulers"][0]["id"],
        )
        self.assertEqual(dynasty, [{"id": original["rulers"][0]["dynasty"]["id"]}])

    def test_other_coin_nodes_and_unmanaged_or_incoming_links_are_preserved(self):
        original, peer = self.coin(), self.coin(1)
        import_coins(self.driver, [original, peer], "neo4j")
        peer_edges = self.edges(peer["id"])
        self.query(
            "MATCH (c:Coin {id: $id}) CREATE (x:ImportExtra {id: $extra}) "
            "CREATE (c)-[:CUSTOM_NOTE]->(x) CREATE (x)-[:MINTED_AT]->(c)",
            id=original["id"],
            extra=self.prefix + "extra",
        )
        before_nodes = self.query(
            "MATCH (n) WHERE "
            'any(k IN ["code", "id", "name", "uid"] WHERE toString(n[k]) STARTS WITH $prefix) '
            "RETURN elementId(n) AS id",
            prefix=self.prefix,
        )
        replacement = self.coin(version="new")
        import_coins(self.driver, [replacement], "neo4j")
        self.assertEqual(self.edges(peer["id"]), peer_edges)
        after_nodes = self.query(
            "MATCH (n) WHERE "
            'any(k IN ["code", "id", "name", "uid"] WHERE toString(n[k]) STARTS WITH $prefix) '
            "RETURN elementId(n) AS id",
            prefix=self.prefix,
        )
        self.assertTrue(
            {row["id"] for row in before_nodes} <= {row["id"] for row in after_nodes}
        )
        self.assertEqual(
            self.query(
                "MATCH (c:Coin {id: $id})-[:CUSTOM_NOTE]->(x) "
                "MATCH (x)-[:MINTED_AT]->(c) RETURN count(x) AS n",
                id=original["id"],
            ),
            [{"n": 1}],
        )

    def test_repeated_snapshot_deduplicates_old_links_and_remains_idempotent(self):
        coin = self.coin()
        import_coins(self.driver, [coin], "neo4j")
        self.query(
            "MATCH (c:Coin {id: $id})-[:MINTED_AT]->(m) CREATE (c)-[:MINTED_AT]->(m)",
            id=coin["id"],
        )
        self.query(
            "MATCH (r:Ruler {id: $id})-[:BELONGS_TO_DYNASTY]->(d) "
            "CREATE (r)-[:BELONGS_TO_DYNASTY]->(d)",
            id=coin["rulers"][0]["id"],
        )
        for _ in range(3):
            self.assertEqual(import_coins(self.driver, [coin], "neo4j"), 1)
            self.assertEqual(self.edges(coin["id"]), self.expected_edges(coin))
            self.assertEqual(
                self.query(
                    "MATCH (:Coin {id: $id})-[r]->() RETURN count(r) AS n",
                    id=coin["id"],
                ),
                [{"n": 5}],
            )
            self.assertEqual(
                self.query(
                    "MATCH (:Ruler {id: $id})-[r:BELONGS_TO_DYNASTY]->() "
                    "RETURN count(r) AS n",
                    id=coin["rulers"][0]["id"],
                ),
                [{"n": 1}],
            )

    def test_multi_value_and_empty_rows_keep_processed_counts_and_cardinality(self):
        from copy import deepcopy

        coins = [self.coin(0), normalise_coin({"id": self.coin(1)["id"]})]
        populated = coins[0]
        for field in ("mints", "rulers", "reference_nodes"):
            other = deepcopy(populated[field][0])
            key = "uid" if field == "reference_nodes" else "id"
            other[key] += "-second"
            populated[field].append(other)
        populated["tags"].append(self.prefix + "second-tag")
        for _ in range(2):
            self.assertEqual(import_coins(self.driver, coins, "neo4j", batch_size=2), 2)
            self.assertEqual(
                self.edges(populated["id"]), self.expected_edges(populated)
            )
            self.assertEqual(self.edges(coins[1]["id"]), set())
            self.assertEqual(
                self.query(
                    "MATCH (c:Coin) WHERE c.id IN $ids RETURN count(c) AS n",
                    ids=[coin["id"] for coin in coins],
                ),
                [{"n": 2}],
            )

    def test_batch_failure_rolls_back_replacement_not_already_committed_batches(self):
        from neo4j.exceptions import Neo4jError

        for batch_size in (1, 2):
            with self.subTest(batch_size=batch_size):
                original, replacement, invalid = (
                    self.coin(),
                    self.coin(version="new"),
                    self.coin(1, "bad"),
                )
                invalid["mints"][0]["id"] = None  # Force a real server MERGE error.
                import_coins(self.driver, [original], "neo4j")
                with self.assertRaises(Neo4jError):
                    import_coins(
                        self.driver,
                        [replacement, invalid],
                        "neo4j",
                        batch_size=batch_size,
                    )
                expected = replacement if batch_size == 1 else original
                self.assertEqual(
                    self.edges(original["id"]), self.expected_edges(expected)
                )
                self.assertEqual(
                    self.query(
                        "MATCH (c:Coin {id: $id}) RETURN c.title AS title",
                        id=original["id"],
                    ),
                    [{"title": expected["title"]}],
                )
                self.assertEqual(
                    self.query(
                        "MATCH (c:Coin {id: $id}) RETURN count(c) AS n",
                        id=invalid["id"],
                    ),
                    [{"n": 0}],
                )
                self.assertEqual(import_coins(self.driver, [replacement], "neo4j"), 1)

    def test_explicit_rollback_restores_links_after_the_delete_has_executed(self):
        from graph_store import _write_batch

        original, replacement = self.coin(), self.coin(version="new")
        import_coins(self.driver, [original], "neo4j")
        with self.driver.session(database="neo4j") as session:
            with self.assertRaisesRegex(RuntimeError, "abort fixture transaction"):
                with session.begin_transaction() as tx:
                    self.assertEqual(_write_batch(tx, [replacement]), 1)
                    changed = tx.run(
                        "MATCH (:Coin {id: $id})-[:MINTED_AT]->(m) RETURN m.id AS id",
                        id=original["id"],
                    ).data()
                    self.assertEqual(changed, [{"id": replacement["mints"][0]["id"]}])
                    raise RuntimeError("abort fixture transaction")
        self.assertEqual(self.edges(original["id"]), self.expected_edges(original))

    def test_reimport_through_the_actual_cli_updates_relationships(self):
        import contextlib
        import io
        import json
        import tempfile
        from pathlib import Path
        from types import SimpleNamespace
        from unittest.mock import Mock, patch

        import ingest

        identifier = self.coin()["id"]
        settings = SimpleNamespace(
            graph_ready=True,
            neo4j_uri="bolt://127.0.0.1:17687",
            neo4j_username="fixture",
            neo4j_password=self.prefix,
            neo4j_database="neo4j",
        )
        created = []

        def make_driver(*_):
            driver = GraphDatabase.driver(settings.neo4j_uri, auth=None)
            original_close = driver.close
            self.addCleanup(original_close)
            driver.close = Mock(wraps=original_close)
            created.append(driver)
            return driver

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "fixture.json"
            with (
                patch("ingest.load_settings", return_value=settings),
                patch("ingest.create_driver", side_effect=make_driver),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                for version in ("old", "new"):
                    raw = {
                        "id": identifier,
                        "title": "CLI fixture",
                        "tags": [self.prefix + version],
                        "issuer": {
                            "code": self.prefix + version,
                            "name": self.prefix + version,
                        },
                    }
                    path.write_text(json.dumps([raw]), encoding="utf-8")
                    self.assertEqual(
                        ingest.main(
                            [
                                str(path),
                                "--confirm-private-personal-use",
                                "--batch-size",
                                "1",
                            ]
                        ),
                        0,
                    )
        self.assertEqual(
            self.edges(identifier), self.expected_edges(normalise_coin(raw))
        )
        self.assertEqual(len(created), 2)
        for driver in created:
            driver.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
