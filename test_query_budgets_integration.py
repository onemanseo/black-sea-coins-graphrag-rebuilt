"""Optional live retrieval QA against a disposable, loopback-only Neo4j.

Run with NEO4J_TEST_URI=bolt://127.0.0.1:17687. The integration CI job starts
its own database. Never point these fixture-writing tests at production.
"""
import json
import os
import threading
import time
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock, patch

from neo4j import GraphDatabase
from neo4j.exceptions import Neo4jError

from graphrag import GraphRAG, QueryBudgetExceeded


@unittest.skipUnless(os.environ.get('NEO4J_TEST_URI'), 'disposable Neo4j not configured')
class LiveQueryBudgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        uri = os.environ['NEO4J_TEST_URI']
        if uri != 'bolt://127.0.0.1:17687':
            raise RuntimeError('Integration QA only permits its fixed loopback test endpoint.')
        cls.driver = GraphDatabase.driver(
            uri, auth=None, connection_timeout=5,
            connection_acquisition_timeout=5, max_connection_pool_size=2,
            max_transaction_retry_time=0,
        )
        try:
            cls.driver.verify_connectivity()
            cls.run_id = uuid.uuid4().hex
            cls.driver.execute_query(
                'CREATE (a:BudgetQAFixture {qa_run: $run, id: 1, title: "Ольвия"})'
                '-[:ISSUED_BY {unexported: $large}]->'
                '(:BudgetQAFixture {qa_run: $run, name: "Olbia"})',
                run=cls.run_id, large='x' * (256 * 1024 + 1), database_='neo4j',
            )
            cls.engine = GraphRAG(cls.driver, None, database='neo4j')
        except Exception:
            cls.driver.close()
            raise

    @classmethod
    def tearDownClass(cls):
        try:
            cls.driver.execute_query(
                'MATCH (n:BudgetQAFixture {qa_run: $run}) DETACH DELETE n',
                run=cls.run_id, database_='neo4j',
            )
        finally:
            cls.driver.close()

    def assert_query_closed(self, query):
        records, _, _ = self.driver.execute_query(
            'SHOW TRANSACTIONS YIELD currentQuery '
            'WHERE currentQuery = $query RETURN count(*) AS n',
            query=query, database_='neo4j',
        )
        self.assertEqual(records[0]['n'], 0)

    def test_union_is_capped_across_real_branches(self):
        query = 'UNWIND range(1, 75) AS n RETURN n UNION ALL RETURN 76 AS n LIMIT 1'
        unbounded, _, _ = self.driver.execute_query(query, database_='neo4j')
        self.assertEqual(len(unbounded), 76)
        rows = self.engine.read(query)
        self.assertEqual(len(rows), 50)
        self.assertTrue(all(isinstance(row['n'], int) for row in rows))
        self.assert_query_closed(query)

    def test_small_query_limit_and_parameters_are_preserved(self):
        rows = self.engine.read('UNWIND range(1, $upper) AS n RETURN n LIMIT 3', upper=75)
        self.assertEqual(rows, [{'n': 1}, {'n': 2}, {'n': 3}])

    def test_large_collect_is_rejected_and_connection_remains_usable(self):
        query = 'UNWIND range(1, 1001) AS n RETURN collect(n) AS data'
        for _ in range(3):
            with self.assertRaises(QueryBudgetExceeded):
                self.engine.read(query)
            self.assert_query_closed(query)
            self.assertEqual(self.engine.read('RETURN 1 AS n'), [{'n': 1}])

    def test_oversized_utf8_value_is_rejected_on_real_driver(self):
        with self.assertRaises(QueryBudgetExceeded):
            self.engine.read('RETURN $value AS data', value='🪙' * 70_000)
        self.assertEqual(self.engine.read('RETURN "Ольвия" AS title'), [{'title': 'Ольвия'}])

    def test_real_graph_exports_ignore_unexported_relationship_properties(self):
        query = (
            'MATCH p=(a:BudgetQAFixture {qa_run: $run})-[r:ISSUED_BY]->'
            '(b:BudgetQAFixture {qa_run: $run}) RETURN a AS coin, r AS relationship, p AS path'
        )
        expected, _, _ = self.driver.execute_query(query, run=self.run_id, database_='neo4j')
        rows = self.engine.read(query, run=self.run_id)
        self.assertEqual(rows, [record.data() for record in expected])
        self.assertNotIn('unexported', json.dumps(rows))
        self.assert_query_closed(query)

    def test_shared_engine_concurrent_requests_keep_real_database_rows_isolated(self):
        workers = 8
        barrier = threading.Barrier(workers, timeout=5)
        shared = GraphRAG(self.driver, None, database='neo4j', openrouter_key='fake-test-key')
        shared._vocab = {}
        initial_callback = shared.on_provider_step
        def provider(prompt, system, model=None):
            owner = prompt.rpartition('Question: ')[2].split('\n', 1)[0]
            barrier.wait()
            text = f"RETURN '{owner}' AS owner" if system is None else f'answer-{owner}'
            return text, f'served-{owner}'
        shared._openrouter_call = Mock(side_effect=provider)
        owners = [f'Q{index}' for index in range(workers)]
        events = {owner: [] for owner in owners}
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {owner: pool.submit(shared.ask, owner, on_step=events[owner].append)
                       for owner in owners}
            for owner, future in futures.items():
                result = future.result(timeout=15)
                self.assertIsNone(result.error)
                self.assertIsNone(result.answer_error)
                self.assertEqual(result.rows, [{'owner': owner}])
                self.assertEqual(result.answer, f'answer-{owner}')
                self.assertEqual(result.model, f'served-{owner}')
                responses = [item for item in events[owner] if 'responding (' in item]
                self.assertEqual(len(responses), 2)
                self.assertTrue(all(f'(served-{owner})' in item for item in responses))
        self.assertIs(shared.on_provider_step, initial_callback)
        self.assertEqual(shared.last_provider, '')
        self.assertEqual(shared.last_model, '')
        self.assertEqual(self.engine.read('RETURN 1 AS n'), [{'n': 1}])

    def test_server_enforces_requested_transaction_timeout(self):
        query = (
            'UNWIND range(1, 100000) AS a UNWIND range(1, 100000) AS b '
            'RETURN sum(a * b) AS n'
        )
        started = time.monotonic()
        with patch('graphrag.QUERY_TIMEOUT_SECONDS', 0.1):
            with self.assertRaises(Neo4jError) as failure:
                self.engine.read(query)
        self.assertTrue(str(failure.exception.code).startswith(
            'Neo.ClientError.Transaction.TransactionTimedOut'
        ), str(failure.exception.code))
        self.assertLess(time.monotonic() - started, 15)
        self.assert_query_closed(query)
        self.assertEqual(self.engine.read('RETURN 1 AS n'), [{'n': 1}])


if __name__ == '__main__':
    unittest.main()
