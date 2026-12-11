"""Deterministic request-isolation QA; no live LLM or database needed."""
import gc
import threading
import unittest
import weakref
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import Mock

from graphrag import GraphRAG, OpenRouterError, VOCAB_QUERIES


def owner_from_prompt(prompt):
    return prompt.rpartition('Question: ')[2].split('\n', 1)[0]


def query_rows(query, **params):
    return [{'owner': query.split("'")[1]}]


def provider_reply(prompt, system, model=None):
    owner = owner_from_prompt(prompt)
    text = f"RETURN '{owner}' AS owner" if system is None else f'answer-{owner}'
    return text, f'served-{owner}'


def interleave(engine, a_waiting, b_finished, events):
    def run_b():
        try:
            return engine.ask('B', on_step=events['B'].append)
        finally:
            b_finished.set()
    with ThreadPoolExecutor(max_workers=2) as pool:
        a = pool.submit(engine.ask, 'A', on_step=events['A'].append)
        try:
            if not a_waiting.wait(5):
                raise AssertionError('A did not reach the deterministic barrier')
            b = pool.submit(run_b)
            result_b = b.result(timeout=10)
            result_a = a.result(timeout=10)
        finally:
            b_finished.set()
    return result_a, result_b


class RequestIsolationTests(unittest.TestCase):
    def engine(self):
        engine = GraphRAG(None, None, openrouter_key='fake-test-key')
        engine._vocab = {}
        engine._openrouter_call = Mock(side_effect=provider_reply)
        engine.read = Mock(side_effect=query_rows)
        return engine

    def test_interleaved_provider_events_stay_with_their_request(self):
        a_waiting, b_finished = threading.Event(), threading.Event()
        events = {'A': [], 'B': []}
        engine = self.engine()
        def provider(prompt, system, model=None):
            if owner_from_prompt(prompt) == 'A' and system is None:
                a_waiting.set()
                if not b_finished.wait(5):
                    raise RuntimeError('test scheduling deadline')
            return provider_reply(prompt, system, model)
        engine._openrouter_call = Mock(side_effect=provider)
        a, b = interleave(engine, a_waiting, b_finished, events)
        for owner, result in (('A', a), ('B', b)):
            self.assertIsNone(result.error)
            self.assertEqual(result.rows, [{'owner': owner}])
            self.assertEqual(result.answer, f'answer-{owner}')
            self.assertEqual(result.model, f'served-{owner}')
            self.assertTrue(any(f'responding (served-{owner})' in item for item in events[owner]))
        self.assertFalse(any('served-A' in item for item in events['B']))
        self.assertFalse(any('served-B' in item for item in events['A']))

    def test_database_failure_keeps_the_failing_requests_provider_metadata(self):
        a_waiting, b_finished = threading.Event(), threading.Event()
        events = {'A': [], 'B': []}
        engine = self.engine()
        def read(query, **params):
            if "'A'" in query:
                a_waiting.set()
                if not b_finished.wait(5):
                    raise RuntimeError('test scheduling deadline')
                raise RuntimeError('Neo.ClientError.Security.Forbidden')
            return query_rows(query)
        engine.read = Mock(side_effect=read)
        a, b = interleave(engine, a_waiting, b_finished, events)
        self.assertIn('Forbidden', a.error or '')
        self.assertEqual(a.attempts, 1)
        self.assertEqual(a.rows, [])
        self.assertEqual(a.model, 'served-A')
        self.assertEqual(a.provider, 'OpenRouter')
        self.assertIsNone(b.error)
        self.assertEqual(b.model, 'served-B')
        self.assertEqual(b.answer, 'answer-B')

    def test_fallback_reason_does_not_get_cleared_by_another_request(self):
        a_waiting, b_finished = threading.Event(), threading.Event()
        events = {'A': [], 'B': []}
        engine = self.engine()
        engine.client = object()
        def gemini(prompt, system):
            owner = owner_from_prompt(prompt)
            if owner == 'A':
                raise RuntimeError('429 RESOURCE_EXHAUSTED')
            return f"RETURN '{owner}' AS owner" if system is None else f'answer-{owner}'
        def openrouter(prompt, system, model=None):
            if system is None:
                a_waiting.set()
                if not b_finished.wait(5):
                    raise RuntimeError('test scheduling deadline')
            return provider_reply(prompt, system, model)
        engine._call = Mock(side_effect=gemini)
        engine._openrouter_call = Mock(side_effect=openrouter)
        def read(query, **params):
            if "'A'" in query:
                raise RuntimeError('Neo.ClientError.Security.Forbidden')
            return query_rows(query)
        engine.read = Mock(side_effect=read)
        a, b = interleave(engine, a_waiting, b_finished, events)
        self.assertIn('Forbidden', a.error or '')
        self.assertIsNone(b.error)
        self.assertEqual(a.fallback_reason, 'gemini_quota')
        self.assertEqual(a.provider, 'OpenRouter')
        self.assertEqual(b.fallback_reason, '')
        self.assertEqual(b.provider, 'Gemini')

    def test_gemini_fallback_model_is_request_local(self):
        a_waiting, b_finished = threading.Event(), threading.Event()
        events = {'A': [], 'B': []}
        client = Mock()
        initial = 'gemini-primary-flash'
        fallback = 'gemini-3.5-flash'
        observed_b = []
        def generate(*, model, contents, config):
            owner = owner_from_prompt(contents)
            is_query = 'Retrieved records (' not in contents
            if owner == 'A' and is_query:
                if model == initial:
                    raise RuntimeError('404 NOT_FOUND model unavailable')
                a_waiting.set()
                if not b_finished.wait(5):
                    raise RuntimeError('test scheduling deadline')
            if owner == 'B':
                observed_b.append(model)
            text = f"RETURN '{owner}' AS owner" if is_query else f'answer-{owner}'
            return SimpleNamespace(text=text)
        client.models.generate_content.side_effect = generate
        client.models.list.return_value = [SimpleNamespace(name=f'models/{fallback}')]
        engine = GraphRAG(None, client, model=initial)
        engine._vocab = {}
        engine.read = Mock(side_effect=query_rows)
        a, b = interleave(engine, a_waiting, b_finished, events)
        self.assertIsNone(a.error)
        self.assertIsNone(b.error)
        self.assertEqual(a.model, fallback)
        self.assertEqual(b.model, initial)
        self.assertEqual(observed_b, [initial, initial])
        self.assertEqual(engine.model, initial)

    def test_cached_engine_does_not_retain_completed_request_callbacks(self):
        class Listener:
            def __call__(self, message):
                pass
        engine = self.engine()
        initial_callback = engine.on_provider_step
        listener = Listener()
        reference = weakref.ref(listener)
        self.assertIsNone(engine.ask('A', on_step=listener).error)
        del listener
        gc.collect()
        self.assertIsNone(reference())
        self.assertIs(engine.on_provider_step, initial_callback)
        self.assertEqual(engine.last_provider, '')
        self.assertEqual(engine.last_model, '')
        self.assertEqual(engine.last_attempted_provider, '')
        self.assertEqual(engine.last_attempted_model, '')
        self.assertEqual(engine.last_fallback_reason, '')

    def test_failed_requests_do_not_leave_callbacks_or_diagnostics_on_the_cache(self):
        class Listener:
            def __call__(self, message):
                pass
        def fail(prompt, system, model=None):
            raise OpenRouterError(401)
        engine = self.engine()
        engine._openrouter_call = Mock(side_effect=fail)
        initial_callback = engine.on_provider_step
        listener = Listener()
        reference = weakref.ref(listener)
        result = engine.ask('A', on_step=listener)
        self.assertEqual(result.error, 'OpenRouter HTTP 401')
        self.assertEqual(result.provider, 'OpenRouter')
        self.assertEqual(result.attempts, 1)
        del listener
        gc.collect()
        self.assertIsNone(reference())
        self.assertIs(engine.on_provider_step, initial_callback)
        self.assertEqual(engine.last_provider, '')
        self.assertEqual(engine.last_attempted_provider, '')
        self.assertEqual(engine.last_attempted_model, '')

    def test_reentrant_ask_does_not_overwrite_outer_callback_or_result(self):
        engine = self.engine()
        events = {'A': [], 'B': []}
        nested_results = []
        def provider(prompt, system, model=None):
            if owner_from_prompt(prompt) == 'A' and system is None:
                nested_results.append(engine.ask('B', on_step=events['B'].append))
            return provider_reply(prompt, system, model)
        engine._openrouter_call = Mock(side_effect=provider)
        outer = engine.ask('A', on_step=events['A'].append)
        self.assertEqual(len(nested_results), 1)
        self.assertEqual(outer.answer, 'answer-A')
        self.assertEqual(nested_results[0].answer, 'answer-B')
        self.assertTrue(any('served-A' in item for item in events['A']))
        self.assertFalse(any('served-A' in item for item in events['B']))
        self.assertFalse(any('served-B' in item for item in events['A']))

    def test_a_callback_failure_does_not_poison_later_requests(self):
        engine = self.engine()
        original = engine.on_provider_step
        def fail(_message):
            raise ValueError('listener failed')
        with self.assertRaisesRegex(ValueError, 'listener failed'):
            engine.ask('A', on_step=fail)
        self.assertIs(engine.on_provider_step, original)
        healthy = engine.ask('B')
        self.assertIsNone(healthy.error)
        self.assertEqual(healthy.answer, 'answer-B')

    def test_vocabulary_cache_is_reused_by_later_request_workers(self):
        engine = self.engine()
        engine._vocab = None
        def read(query, **params):
            return [{'v': 'cached value'}] if '_row_limit' in params else query_rows(query)
        engine.read = Mock(side_effect=read)
        first = engine.ask('A')
        second = engine.ask('B')
        self.assertIsNone(first.error)
        self.assertIsNone(second.error)
        self.assertIsNotNone(engine._vocab)
        vocab_calls = [call for call in engine.read.call_args_list if '_row_limit' in call.kwargs]
        self.assertEqual(len(vocab_calls), len(VOCAB_QUERIES))

    def test_overlapping_cold_workers_keep_callbacks_and_cache_separate(self):
        engine = self.engine()
        engine._vocab = None
        original_vocabulary = engine.vocabulary
        loader_barrier = threading.Barrier(2, timeout=5)
        provider_barrier = threading.Barrier(2, timeout=5)
        def load_vocabulary():
            loader_barrier.wait()
            return original_vocabulary()
        def read(query, **params):
            return [{'v': 'shared catalogue value'}] if '_row_limit' in params else query_rows(query)
        def provider(prompt, system, model=None):
            provider_barrier.wait()
            return provider_reply(prompt, system, model)
        engine.vocabulary = Mock(side_effect=load_vocabulary)
        engine.read = Mock(side_effect=read)
        engine._openrouter_call = Mock(side_effect=provider)
        events = {'A': [], 'B': []}
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = {owner: pool.submit(engine.ask, owner, on_step=events[owner].append)
                       for owner in events}
            for owner, future in futures.items():
                result = future.result(timeout=10)
                self.assertIsNone(result.error)
                self.assertEqual(result.rows, [{'owner': owner}])
                self.assertEqual(result.answer, f'answer-{owner}')
                responses = [item for item in events[owner] if 'responding (' in item]
                self.assertEqual(len(responses), 2)
                self.assertTrue(all(f'(served-{owner})' in item for item in responses))
        self.assertEqual(set(engine._vocab or {}), set(VOCAB_QUERIES))
        self.assertEqual(engine.last_provider, '')

    def test_provider_callback_failure_does_not_modify_cached_diagnostics(self):
        engine = self.engine()
        original_callback = engine.on_provider_step
        seen = []
        def fail_after_provider_response(message):
            seen.append(message)
            if 'responding (served-A)' in message:
                raise ValueError('provider progress listener failed')
        failed = engine.ask('A', max_attempts=1, on_step=fail_after_provider_response)
        self.assertIn('provider progress listener failed', failed.error or '')
        self.assertTrue(any('Trying OpenRouter' in message for message in seen))
        self.assertEqual(failed.provider, 'OpenRouter')
        self.assertEqual(failed.model, 'served-A')
        self.assertEqual(failed.rows, [])
        engine.read.assert_not_called()
        self.assertIs(engine.on_provider_step, original_callback)
        self.assertEqual(engine.last_provider, '')
        self.assertEqual(engine.last_model, '')
        healthy = engine.ask('B')
        self.assertIsNone(healthy.error)
        self.assertEqual(healthy.answer, 'answer-B')

    def test_repeated_parallel_batches_keep_rows_answers_and_events_isolated(self):
        engine = self.engine()
        workers = 12
        barrier = threading.Barrier(workers, timeout=5)
        def provider(prompt, system, model=None):
            barrier.wait()
            return provider_reply(prompt, system, model)
        engine._openrouter_call = Mock(side_effect=provider)
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for batch in range(50):
                owners = [f'R{batch}_U{index}' for index in range(workers)]
                events = {owner: [] for owner in owners}
                futures = {owner: pool.submit(engine.ask, owner, on_step=events[owner].append)
                           for owner in owners}
                for owner, future in futures.items():
                    result = future.result(timeout=10)
                    self.assertIsNone(result.error)
                    self.assertEqual(result.rows, [{'owner': owner}])
                    self.assertEqual(result.answer, f'answer-{owner}')
                    self.assertEqual(result.model, f'served-{owner}')
                    responses = [item for item in events[owner] if 'responding (' in item]
                    self.assertEqual(len(responses), 2)
                    self.assertTrue(all(f'(served-{owner})' in item for item in responses))


if __name__ == '__main__':
    unittest.main()
