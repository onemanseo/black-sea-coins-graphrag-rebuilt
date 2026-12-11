"""Regression QA for OpenRouter response decoding and model rotation."""
import io
import json
import sys
import unittest
import urllib.error
from email.message import Message
from unittest.mock import Mock, patch

from graphrag import GraphRAG, OPENROUTER_FREE_FALLBACKS, OpenRouterError


def response_bytes(text, model='served-after-json'):
    return json.dumps({'model': model, 'choices': [
        {'message': {'content': text}, 'finish_reason': 'stop'}
    ]}).encode('utf-8')


class OpenRouterJSONTests(unittest.TestCase):
    def test_parser_limits_are_retryable_provider_failures(self):
        digits = sys.get_int_max_str_digits()
        self.assertGreater(digits, 0, 'QA requires the standard interpreter digit guard.')
        depth = 100_000  # also exercises the native JSON parser's stack guard
        payloads = [b'9' * (digits + 1), b'[' * depth + b'0' + b']' * depth]
        for body in payloads:
            with self.subTest(prefix=body[:1]):
                engine = GraphRAG(None, None, openrouter_key='fake-test-key')
                response = io.BytesIO(body)
                with patch('urllib.request.urlopen', return_value=response):
                    try:
                        engine._openrouter_call('test', None)
                    except OpenRouterError as error:
                        self.assertTrue(error.retryable)
                        self.assertEqual(error.code, 'an invalid JSON response')
                    except (ValueError, RecursionError):
                        self.fail('Provider parser limit escaped the retryable adapter.')
                    else:
                        self.fail('An over-limit provider response was accepted.')
                self.assertTrue(response.closed)

    def test_invalid_unicode_bytes_are_a_retryable_provider_failure(self):
        engine = GraphRAG(None, None, openrouter_key='fake-test-key')
        response = io.BytesIO(b'"\x80"')
        with patch('urllib.request.urlopen', return_value=response):
            try:
                engine._openrouter_call('test', None)
            except OpenRouterError as error:
                self.assertTrue(error.retryable)
                self.assertEqual(error.code, 'an invalid JSON response')
            except UnicodeDecodeError:
                self.fail('Provider byte-decoding error escaped the retryable adapter.')
            else:
                self.fail('Invalid UTF-8 unexpectedly produced a response.')
        self.assertTrue(response.closed)

    def test_malformed_json_rotates_to_the_next_model(self):
        engine = GraphRAG(None, None, openrouter_key='fake-test-key')
        replies = [io.BytesIO(b'<html>not JSON</html>'),
                   io.BytesIO(response_bytes('RETURN 1 AS n'))]
        with patch('urllib.request.urlopen', side_effect=replies) as request:
            try:
                text = engine._generate('test')
            except json.JSONDecodeError:
                self.fail('Malformed provider JSON escaped model rotation.')
        self.assertEqual(text, 'RETURN 1 AS n')
        requested = [json.loads(call.args[0].data)['model'] for call in request.call_args_list]
        self.assertEqual(requested, [engine.openrouter_model, OPENROUTER_FREE_FALLBACKS[0]])
        self.assertEqual(engine.last_provider, 'OpenRouter')
        self.assertEqual(engine.last_model, 'served-after-json')
        self.assertTrue(all(reply.closed for reply in replies))

    def test_syntax_error_matrix_is_normalized_and_responses_close(self):
        bodies = [b'', b' \t\r\n', b'{"choices":[', b'not-json',
                  b'{} trailing-data', b'{"PRIVATE_BODY_SENTINEL":']
        for body in bodies:
            with self.subTest(body=body[:20]):
                engine = GraphRAG(None, None, openrouter_key='fake-test-key')
                response = io.BytesIO(body)
                with patch('urllib.request.urlopen', return_value=response):
                    with self.assertRaises(OpenRouterError) as failure:
                        engine._openrouter_call('PRIVATE_QUESTION_SENTINEL', None)
                self.assertTrue(failure.exception.retryable)
                self.assertEqual(failure.exception.code, 'an invalid JSON response')
                self.assertNotIn('PRIVATE_BODY_SENTINEL', str(failure.exception))
                self.assertNotIn('PRIVATE_QUESTION_SENTINEL', str(failure.exception))
                self.assertNotIn('fake-test-key', str(failure.exception))
                self.assertTrue(failure.exception.__suppress_context__)
                self.assertIsNone(failure.exception.__cause__)
                self.assertTrue(response.closed)

    def test_valid_json_with_invalid_schema_remains_retryable(self):
        payloads = [None, [], 'text', 42, {}, {'choices': None}, {'choices': []},
                    {'choices': [None]}, {'choices': [{'message': None}]},
                    {'choices': [{'message': {'content': 3}}]},
                    {'choices': [{'message': {'content': ''}}]}]
        for payload in payloads:
            with self.subTest(payload=payload):
                response = io.BytesIO(json.dumps(payload).encode())
                engine = GraphRAG(None, None, openrouter_key='fake-test-key')
                with patch('urllib.request.urlopen', return_value=response):
                    with self.assertRaises(OpenRouterError) as failure:
                        engine._openrouter_call('test', None)
                self.assertTrue(failure.exception.retryable)
                self.assertTrue(response.closed)

    def test_valid_json_unicode_encodings_remain_supported(self):
        text = 'Ольвия 🪙'
        payload = json.loads(response_bytes(text))
        for encoding in ('utf-8', 'utf-8-sig', 'utf-16', 'utf-32'):
            with self.subTest(encoding=encoding):
                response = io.BytesIO(json.dumps(payload, ensure_ascii=False).encode(encoding))
                engine = GraphRAG(None, None, openrouter_key='fake-test-key')
                with patch('urllib.request.urlopen', return_value=response):
                    actual, model = engine._openrouter_call('test', None)
                self.assertEqual(actual, text)
                self.assertEqual(model, 'served-after-json')
                self.assertTrue(response.closed)

    def test_ask_rotates_during_cypher_without_triggering_self_correction(self):
        engine = GraphRAG(None, None, openrouter_key='fake-test-key')
        engine._vocab = {}
        rows = [{'coin': {'id': 1, 'title': 'Fixture'}}]
        engine.read = Mock(return_value=rows)
        responses = [io.BytesIO(b'{broken JSON'),
                     io.BytesIO(response_bytes('RETURN 1 AS n', 'query-served')),
                     io.BytesIO(response_bytes('A grounded answer', 'answer-served'))]
        events = []
        with patch('urllib.request.urlopen', side_effect=responses) as request:
            result = engine.ask('test', max_attempts=3, on_step=events.append)
        self.assertIsNone(result.error)
        self.assertIsNone(result.answer_error)
        self.assertEqual(result.attempts, 1)
        self.assertEqual(result.rows, rows)
        self.assertEqual(result.answer, 'A grounded answer')
        self.assertEqual(result.model, 'answer-served')
        engine.read.assert_called_once()
        selected = [json.loads(call.args[0].data)['model'] for call in request.call_args_list]
        self.assertEqual(selected, [engine.openrouter_model, OPENROUTER_FREE_FALLBACKS[0],
                                    engine.openrouter_model])
        self.assertFalse(any('self-correction' in event for event in events))
        self.assertTrue(all(response.closed for response in responses))

    def test_ask_rotates_during_answer_without_losing_retrieved_rows(self):
        engine = GraphRAG(None, None, openrouter_key='fake-test-key')
        engine._vocab = {}
        rows = [{'coin': {'id': 1, 'title': 'Fixture'}}]
        engine.read = Mock(return_value=rows)
        responses = [io.BytesIO(response_bytes('RETURN 1 AS n', 'query-served')),
                     io.BytesIO(b'{broken JSON'),
                     io.BytesIO(response_bytes('Recovered answer', 'answer-fallback'))]
        with patch('urllib.request.urlopen', side_effect=responses) as request:
            result = engine.ask('test', max_attempts=3)
        self.assertIsNone(result.error)
        self.assertIsNone(result.answer_error)
        self.assertEqual(result.rows, rows)
        self.assertEqual(result.answer, 'Recovered answer')
        self.assertEqual(result.model, 'answer-fallback')
        engine.read.assert_called_once()
        selected = [json.loads(call.args[0].data)['model'] for call in request.call_args_list]
        self.assertEqual(selected, [engine.openrouter_model, engine.openrouter_model,
                                    OPENROUTER_FREE_FALLBACKS[0]])
        self.assertTrue(all(response.closed for response in responses))

    def test_exhausted_json_failures_stop_after_one_model_chain(self):
        engine = GraphRAG(None, None, openrouter_key='fake-test-key')
        engine._vocab = {}
        engine.read = Mock()
        models = list(dict.fromkeys((engine.openrouter_model, *OPENROUTER_FREE_FALLBACKS)))
        responses = []
        def bad_response(*args, **kwargs):
            response = io.BytesIO(b'{"PRIVATE_BODY_SENTINEL":')
            responses.append(response)
            return response
        events = []
        with patch('urllib.request.urlopen', side_effect=bad_response) as request:
            result = engine.ask('PRIVATE_QUESTION_SENTINEL', max_attempts=3, on_step=events.append)
        self.assertEqual(result.attempts, 1)
        self.assertEqual(result.error, 'OpenRouter returned an invalid JSON response')
        self.assertEqual(result.provider, 'OpenRouter')
        self.assertEqual(result.model, models[-1])
        self.assertEqual(result.rows, [])
        self.assertEqual(result.cypher, '')
        engine.read.assert_not_called()
        self.assertEqual(request.call_count, len(models))
        self.assertEqual([json.loads(call.args[0].data)['model'] for call in request.call_args_list], models)
        self.assertNotIn('PRIVATE_BODY_SENTINEL', '\n'.join(events))
        self.assertNotIn('PRIVATE_QUESTION_SENTINEL', '\n'.join(events))
        self.assertTrue(all(response.closed for response in responses))

    def test_exhausted_answer_json_failures_preserve_facts(self):
        engine = GraphRAG(None, None, openrouter_key='fake-test-key')
        engine._vocab = {}
        rows = [{'coin': {'id': 1, 'title': 'Fixture'}}]
        engine.read = Mock(return_value=rows)
        models = list(dict.fromkeys((engine.openrouter_model, *OPENROUTER_FREE_FALLBACKS)))
        responses = [io.BytesIO(response_bytes('RETURN 1 AS n', 'query-served'))]
        responses.extend(io.BytesIO(b'{broken JSON') for _ in models)
        with patch('urllib.request.urlopen', side_effect=responses) as request:
            result = engine.ask('test', max_attempts=3)
        self.assertIsNone(result.error)
        self.assertEqual(result.answer_error, 'OpenRouter returned an invalid JSON response')
        self.assertEqual(result.rows, rows)
        self.assertEqual(len(result.coins), 1)
        self.assertEqual(result.answer, '')
        self.assertEqual(result.attempts, 1)
        engine.read.assert_called_once()
        self.assertEqual(request.call_count, len(models) + 1)
        self.assertTrue(all(response.closed for response in responses))

    def test_auth_and_request_http_errors_are_not_reclassified_as_json(self):
        for code in (400, 401, 403):
            with self.subTest(code=code):
                engine = GraphRAG(None, None, openrouter_key='fake-test-key')
                error = urllib.error.HTTPError('https://example.invalid', code, 'test', Message(),
                                               io.BytesIO(b'{"PRIVATE_BODY_SENTINEL":'))
                try:
                    with patch('urllib.request.urlopen', side_effect=error) as request:
                        with self.assertRaises(OpenRouterError) as failure:
                            engine._generate('test')
                    self.assertEqual(failure.exception.code, code)
                    self.assertFalse(failure.exception.retryable)
                    self.assertNotIn('PRIVATE_BODY_SENTINEL', str(failure.exception))
                    request.assert_called_once()
                finally:
                    error.close()

    def test_non_decoding_value_error_is_not_swallowed(self):
        engine = GraphRAG(None, None, openrouter_key='fake-test-key')
        with patch('urllib.request.urlopen', side_effect=ValueError('bad URL configuration')) as request:
            with self.assertRaisesRegex(ValueError, 'bad URL configuration'):
                engine._generate('test')
        request.assert_called_once()


if __name__ == '__main__':
    unittest.main()
