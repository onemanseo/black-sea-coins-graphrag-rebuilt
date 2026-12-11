"""Loopback HTTP QA: exercise real urllib I/O, never the external provider."""
import json
import threading
import unittest
from collections import deque
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import Mock, patch

from graphrag import GraphRAG, OPENROUTER_FREE_FALLBACKS


def payload(text, model):
    return json.dumps({'model': model, 'choices': [
        {'message': {'content': text}, 'finish_reason': 'stop'}
    ]}).encode('utf-8')


@contextmanager
def loopback_provider(replies):
    pending = deque(replies)
    received = []
    lock = threading.Lock()
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            with lock:
                received.append(body)
                status, response = pending.popleft() if pending else (500, b'fixture exhausted')
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(response)))
            self.end_headers()
            self.wfile.write(response)
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True)
    thread.start()
    try:
        yield SimpleNamespace(url=f'http://127.0.0.1:{server.server_port}/chat/completions',
                              received=received)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        if thread.is_alive():
            raise AssertionError('The loopback QA server did not stop.')


class OpenRouterHTTPTests(unittest.TestCase):
    def engine(self):
        engine = GraphRAG(None, None, openrouter_key='fake-test-key')
        engine._vocab = {}
        engine.read = Mock(return_value=[{'coin': {'id': 1, 'title': 'Fixture'}}])
        return engine

    def test_real_http_malformed_cypher_response_rotates_then_answers(self):
        engine = self.engine()
        replies = [(200, b'<html>PRIVATE_BODY_SENTINEL</html>'),
                   (200, payload('RETURN 1 AS n', 'query-fallback')),
                   (200, payload('Recovered over HTTP', 'answer-served'))]
        events = []
        with loopback_provider(replies) as server:
            with patch('graphrag.OPENROUTER_URL', server.url):
                result = engine.ask('PRIVATE_QUESTION_SENTINEL', max_attempts=3, on_step=events.append)
            self.assertEqual(len(server.received), 3)
            self.assertEqual([body['model'] for body in server.received],
                             [engine.openrouter_model, OPENROUTER_FREE_FALLBACKS[0],
                              engine.openrouter_model])
            self.assertEqual(server.received[2]['messages'][0]['role'], 'system')
        self.assertIsNone(result.error)
        self.assertIsNone(result.answer_error)
        self.assertEqual(result.attempts, 1)
        self.assertEqual(result.answer, 'Recovered over HTTP')
        self.assertEqual(result.model, 'answer-served')
        self.assertEqual(result.rows, [{'coin': {'id': 1, 'title': 'Fixture'}}])
        self.assertNotIn('PRIVATE_BODY_SENTINEL', '\n'.join(events))
        engine.read.assert_called_once()

    def test_real_http_invalid_answer_encoding_rotates_without_losing_facts(self):
        engine = self.engine()
        replies = [(200, payload('RETURN 1 AS n', 'query-served')),
                   (200, b'"\x80"'),
                   (200, payload('Answer recovered', 'answer-fallback'))]
        with loopback_provider(replies) as server:
            with patch('graphrag.OPENROUTER_URL', server.url):
                result = engine.ask('test', max_attempts=3)
            self.assertEqual([body['model'] for body in server.received],
                             [engine.openrouter_model, engine.openrouter_model,
                              OPENROUTER_FREE_FALLBACKS[0]])
        self.assertIsNone(result.error)
        self.assertIsNone(result.answer_error)
        self.assertEqual(result.answer, 'Answer recovered')
        self.assertEqual(result.model, 'answer-fallback')
        self.assertEqual(result.rows, [{'coin': {'id': 1, 'title': 'Fixture'}}])
        engine.read.assert_called_once()

    def test_real_http_auth_error_is_terminal_even_with_a_malformed_body(self):
        engine = self.engine()
        with loopback_provider([(403, b'{"PRIVATE_BODY_SENTINEL":')]) as server:
            with patch('graphrag.OPENROUTER_URL', server.url):
                result = engine.ask('test', max_attempts=3)
            self.assertEqual(len(server.received), 1)
        self.assertEqual(result.error, 'OpenRouter HTTP 403')
        self.assertEqual(result.provider, 'OpenRouter')
        self.assertEqual(result.attempts, 1)
        self.assertEqual(result.rows, [])
        engine.read.assert_not_called()


if __name__ == '__main__':
    unittest.main()
