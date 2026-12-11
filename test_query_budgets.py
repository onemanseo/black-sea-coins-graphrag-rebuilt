"""Offline resource-budget tests for the active Neo4j read path."""
import json
import random
import unittest
from unittest.mock import Mock, patch

from neo4j import Record
from neo4j.graph import Graph, Node, Path

from graphrag import GraphRAG, MAX_ROWS, QueryBudgetExceeded


class StreamingResult:
    def __init__(self, rows):
        self.rows = iter(rows)
        self.records_read = 0

    def __iter__(self):
        return self

    def __next__(self):
        row = next(self.rows)
        self.records_read += 1
        return row if isinstance(row, Record) else Record(row)


class ReadTransaction:
    def __init__(self, driver):
        self.driver = driver

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.driver.transaction_closed = True
        return False

    def run(self, query, parameters=None):
        self.driver.query = query
        self.driver.parameters = parameters
        if getattr(self.driver, 'failure', None) is not None:
            raise self.driver.failure
        return self.driver.result


class ReadSession:
    def __init__(self, driver):
        self.driver = driver

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.driver.session_closed = True
        return False

    def begin_transaction(self, **kwargs):
        self.driver.transaction_options = kwargs
        return ReadTransaction(self.driver)


class StreamingDriver:
    def __init__(self, rows):
        self.result = StreamingResult(rows)
        self.transaction_closed = False
        self.session_closed = False

    def execute_query(self, query, **kwargs):
        # Model the old driver's eager default, not the implementation under test.
        return list(self.result), None, None

    def session(self, **kwargs):
        self.session_options = kwargs
        return ReadSession(self)


class CountingRecord(Record):
    data_calls = 0

    def data(self, *keys):
        type(self).data_calls += 1
        return super().data(*keys)


class QueryBudgetTests(unittest.TestCase):
    def test_seeded_nested_values_match_exact_json_byte_boundaries(self):
        rng = random.Random(20261211)
        scalars = [None, True, False, -17, 0, 3.5, 'Ольвия', '🪙', '"\\\n']
        def nested(depth):
            if depth == 0 or rng.randrange(3) == 0:
                return rng.choice(scalars)
            if rng.randrange(2):
                return [nested(depth - 1) for _ in range(rng.randrange(4))]
            return {f'key_{index}': nested(depth - 1) for index in range(rng.randrange(4))}
        for case in range(200):
            rows = [{'data': nested(4)} for _ in range(rng.randrange(1, 5))]
            size = len(json.dumps(rows, ensure_ascii=False, default=str).encode('utf-8'))
            with self.subTest(case=case, size=size):
                with patch('graphrag.MAX_RESULT_BYTES', size):
                    self.assertEqual(GraphRAG(StreamingDriver(rows), None).read('RETURN data'), rows)
                with patch('graphrag.MAX_RESULT_BYTES', size - 1):
                    with self.assertRaises(QueryBudgetExceeded):
                        GraphRAG(StreamingDriver(rows), None).read('RETURN data')

    def test_timeout_during_iteration_discards_partial_rows_without_retry(self):
        class TimedOut(RuntimeError):
            code = 'Neo.ClientError.Transaction.TransactionTimedOutClientConfiguration'
        class PartiallyFailedResult(StreamingResult):
            def __next__(self):
                if self.records_read:
                    raise TimedOut('Transaction terminated during pull')
                return super().__next__()
        driver = StreamingDriver([])
        driver.result = PartiallyFailedResult([{'n': 1}])
        engine = GraphRAG(driver, None)
        engine._vocab = {}
        engine.text_to_cypher = Mock(return_value='RETURN 1 AS n')
        engine.grounded_answer = Mock()
        result = engine.ask('test', max_attempts=2)
        self.assertIn('terminated during pull', result.error or '')
        self.assertEqual(result.attempts, 1)
        self.assertEqual(result.rows, [])
        self.assertEqual(driver.result.records_read, 1)
        engine.text_to_cypher.assert_called_once()
        engine.grounded_answer.assert_not_called()
        self.assertTrue(driver.transaction_closed)
        self.assertTrue(driver.session_closed)

    def test_unexported_relationship_properties_do_not_spend_output_budget(self):
        graph = Graph()
        start = Node(graph, 'n1', 1, ['Coin'], {'id': 1})
        end = Node(graph, 'n2', 2, ['Issuer'], {'name': 'Olbia'})
        relationship = graph.relationship_type('ISSUED_BY')(
            graph, 'r1', 1, {'unexported': 'x' * (256 * 1024 + 1)}
        )
        relationship._start_node = start
        relationship._end_node = end
        record = Record({'relationship': relationship})
        rows = GraphRAG(StreamingDriver([record]), None).read('RETURN relationship')
        self.assertEqual(rows, [record.data()])
        self.assertNotIn('unexported', json.dumps(rows))

    def test_server_timeout_code_does_not_trigger_cypher_self_correction(self):
        class TimedOut(RuntimeError):
            code = 'Neo.ClientError.Transaction.TransactionTimedOutClientConfiguration'
        driver = StreamingDriver([])
        driver.failure = TimedOut('Transaction terminated')
        engine = GraphRAG(driver, None)
        engine._vocab = {}
        engine.text_to_cypher = Mock(return_value='RETURN 1 AS n')
        engine.grounded_answer = Mock()
        result = engine.ask('test', max_attempts=2)
        self.assertEqual(result.attempts, 1)
        self.assertEqual(result.rows, [])
        engine.text_to_cypher.assert_called_once()
        engine.grounded_answer.assert_not_called()
        self.assertTrue(driver.transaction_closed)
        self.assertTrue(driver.session_closed)

    def test_exact_utf8_json_budget_includes_array_separators(self):
        rows = [{'data': 'Ольвия'}, {'data': 'Тира'}]
        exact_bytes = len(json.dumps(rows, ensure_ascii=False, default=str).encode('utf-8'))
        with patch('graphrag.MAX_RESULT_BYTES', exact_bytes - 1):
            with self.assertRaisesRegex(RuntimeError, 'result budget'):
                GraphRAG(StreamingDriver(rows), None).read('RETURN data')
        with patch('graphrag.MAX_RESULT_BYTES', exact_bytes):
            self.assertEqual(GraphRAG(StreamingDriver(rows), None).read('RETURN data'), rows)

    def test_internal_row_limit_is_validated_before_opening_a_session(self):
        for limit in (0, -1, 1001, 2.5, True):
            with self.subTest(limit=limit):
                driver = StreamingDriver([{'n': 1}])
                with self.assertRaises(ValueError):
                    GraphRAG(driver, None).read('RETURN 1 AS n', _row_limit=limit)
                self.assertFalse(hasattr(driver, 'session_options'))

    def test_trusted_vocabulary_is_not_accidentally_cut_to_the_search_row_cap(self):
        driver = StreamingDriver([{'v': f'Issuer {index}'} for index in range(75)])
        vocabulary = GraphRAG(driver, None).vocabulary()
        self.assertEqual(len(vocabulary['Issuer.code / name']), 75)

    def test_budget_failure_does_not_retry_or_send_partial_data_to_the_llm(self):
        driver = StreamingDriver([{'data': 'x' * (256 * 1024 + 1)}])
        engine = GraphRAG(driver, None)
        engine._vocab = {}
        engine.text_to_cypher = Mock(return_value='RETURN data')
        engine.grounded_answer = Mock(return_value='unused')
        result = engine.ask('test', max_attempts=2)
        self.assertIn('result budget', result.error or '')
        self.assertEqual(result.attempts, 1)
        self.assertEqual(result.rows, [])
        engine.text_to_cypher.assert_called_once()
        engine.grounded_answer.assert_not_called()

    def test_graph_entities_are_checked_as_record_data_will_export_them(self):
        graph = Graph()
        node = Node(graph, 'n1', 1, ['Coin'], {'title': 'x' * (256 * 1024 + 1)})
        end = Node(graph, 'n2', 2, ['Coin'], {})
        relationship = graph.relationship_type('RELATED')(graph, 'r1', 1, {})
        relationship._start_node = node
        relationship._end_node = end
        for value in (node, relationship, Path(node, relationship)):
            with self.subTest(type=type(value).__name__):
                CountingRecord.data_calls = 0
                record = CountingRecord({'data': value})
                with self.assertRaisesRegex(RuntimeError, 'result budget'):
                    GraphRAG(StreamingDriver([record]), None).read('RETURN data')
                self.assertEqual(CountingRecord.data_calls, 0)

    def test_many_small_collections_share_one_value_budget(self):
        CountingRecord.data_calls = 0
        record = CountingRecord({'data': [[0] * 1000 for _ in range(11)]})
        with self.assertRaisesRegex(RuntimeError, 'result budget'):
            GraphRAG(StreamingDriver([record]), None).read('RETURN data')
        self.assertEqual(CountingRecord.data_calls, 0)

    def test_deep_result_values_fail_before_record_conversion(self):
        value = 0
        for _ in range(18):
            value = [value]
        CountingRecord.data_calls = 0
        record = CountingRecord({'data': value})
        with self.assertRaisesRegex(RuntimeError, 'result budget'):
            GraphRAG(StreamingDriver([record]), None).read('RETURN data')
        self.assertEqual(CountingRecord.data_calls, 0)

    def test_collection_size_is_bounded_inside_a_single_result_row(self):
        CountingRecord.data_calls = 0
        record = CountingRecord({'data': {'coins': [0] * 1001}})
        with self.assertRaisesRegex(RuntimeError, 'result budget'):
            GraphRAG(StreamingDriver([record]), None).read('RETURN data')
        self.assertEqual(CountingRecord.data_calls, 0)

    def test_oversized_string_is_rejected_before_recursive_record_conversion(self):
        CountingRecord.data_calls = 0
        record = CountingRecord({'data': 'x' * (256 * 1024 + 1)})
        driver = StreamingDriver([record])
        with self.assertRaisesRegex(RuntimeError, 'result budget'):
            GraphRAG(driver, None).read('RETURN data')
        self.assertEqual(CountingRecord.data_calls, 0)
        self.assertTrue(driver.transaction_closed)
        self.assertTrue(driver.session_closed)

    def test_reads_have_a_server_side_transaction_timeout(self):
        driver = StreamingDriver([{'n': 1}])
        self.assertEqual(GraphRAG(driver, None).read('RETURN 1 AS n'), [{'n': 1}])
        self.assertEqual(driver.transaction_options.get('timeout'), 20.0)
        self.assertEqual(driver.session_options['default_access_mode'], 'READ')
        self.assertEqual(driver.session_options['fetch_size'], MAX_ROWS)

    def test_normal_nested_values_and_graph_exports_are_preserved(self):
        graph = Graph()
        start = Node(graph, 'n1', 1, ['Coin'], {'id': 1, 'title': 'Ольвия'})
        end = Node(graph, 'n2', 2, ['Issuer'], {'name': 'Olbia'})
        relationship = graph.relationship_type('ISSUED_BY')(graph, 'r1', 1, {})
        relationship._start_node = start
        relationship._end_node = end
        record = Record({'coin': start, 'context': {'tags': ['Eagle'], 'optional': None},
                         'relationship': relationship, 'path': Path(start, relationship)})
        driver = StreamingDriver([record])
        engine = GraphRAG(driver, None, database='catalogue')
        rows = engine.read('RETURN coin', needle='Olbia')
        self.assertEqual(rows, [record.data()])
        self.assertEqual(driver.parameters, {'needle': 'Olbia'})
        self.assertEqual(driver.session_options['database'], 'catalogue')

    def test_empty_results_close_resources(self):
        driver = StreamingDriver([])
        self.assertEqual(GraphRAG(driver, None).read('MATCH (n) RETURN n'), [])
        self.assertTrue(driver.transaction_closed)
        self.assertTrue(driver.session_closed)

    def test_utf8_and_json_escaping_count_towards_the_byte_budget(self):
        for value in ('🪙' * 70_000, '"' * 140_000):
            with self.subTest(character=value[0]):
                with self.assertRaisesRegex(RuntimeError, 'result budget'):
                    GraphRAG(StreamingDriver([{'data': value}]), None).read('RETURN data')

    def test_aggregate_value_budget_is_shared_across_rows(self):
        rows = [{'data': [0] * 1000} for _ in range(11)]
        with self.assertRaisesRegex(RuntimeError, 'result budget'):
            GraphRAG(StreamingDriver(rows), None).read('RETURN data')

    def test_long_paths_are_rejected_before_recursive_export(self):
        graph = Graph()
        node = Node(graph, 'n1', 1, ['Coin'], {'id': 1})
        relationship = graph.relationship_type('LOOP')(graph, 'r1', 1, {})
        relationship._start_node = relationship._end_node = node
        CountingRecord.data_calls = 0
        record = CountingRecord({'path': Path(node, *([relationship] * 501))})
        with self.assertRaisesRegex(RuntimeError, 'result budget'):
            GraphRAG(StreamingDriver([record]), None).read('RETURN path')
        self.assertEqual(CountingRecord.data_calls, 0)

    def test_union_results_are_globally_capped_without_eager_consumption(self):
        query = (
            "MATCH (c:Coin) RETURN c AS coin "
            "UNION ALL MATCH (c:Coin) RETURN c AS coin LIMIT 1"
        )
        driver = StreamingDriver([{'coin': index} for index in range(75)])
        engine = GraphRAG(driver, None)
        rows = engine.read(query)
        self.assertEqual(len(rows), MAX_ROWS)
        self.assertEqual(driver.result.records_read, MAX_ROWS)
        self.assertEqual(rows[0], {'coin': 0})
        self.assertTrue(driver.transaction_closed)
        self.assertTrue(driver.session_closed)


if __name__ == '__main__':
    unittest.main()
