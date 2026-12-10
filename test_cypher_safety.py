"""Regression tests for the conservative Text-to-Cypher safety guard."""
import unittest
from unittest.mock import Mock

from graphrag import GraphRAG, is_read_only


class CypherSafetyTests(unittest.TestCase):
    def test_write_between_quoted_identifiers_is_rejected(self):
        query = (
            "MATCH (n) WITH n AS `a'b` "
            "SET `a'b`.review_probe = 1 RETURN 1 AS result"
        )
        self.assertFalse(is_read_only(query))

    def test_writes_are_visible_after_different_quoted_identifiers(self):
        for name in ("a'b", 'a"b', "a``b'c"):
            for clause in ("SET `{name}`.x = 1", "DETACH DELETE `{name}`"):
                query = f"MATCH (n) WITH n AS `{name}` {clause.format(name=name)} RETURN 1"
                with self.subTest(name=name, clause=clause):
                    self.assertFalse(is_read_only(query))

    def test_comment_quotes_cannot_hide_a_write(self):
        queries = (
            "MATCH (n) // '\nSET n.x = 1 // '\nRETURN n",
            "MATCH (n) /* ' */ SET n.x = 1 /* ' */ RETURN n",
        )
        for query in queries:
            with self.subTest(query=query):
                self.assertFalse(is_read_only(query))

    def test_comments_are_outside_the_supported_query_subset(self):
        for query in ("RETURN 1 // comment", "RETURN 1 /* comment */", "RETURN 1 */"):
            with self.subTest(query=query):
                self.assertFalse(is_read_only(query))

    def test_insert_is_rejected(self):
        self.assertFalse(is_read_only("MATCH (n) INSERT (m:Coin) RETURN m"))

    def test_unclosed_delimiters_fail_closed(self):
        for query in ("RETURN 'unterminated", 'RETURN "unterminated', "RETURN `unterminated"):
            with self.subTest(query=query):
                self.assertFalse(is_read_only(query))

    def test_unicode_escape_sequences_are_not_interpreted_by_the_guard(self):
        for query in (r"RETURN '\u0027'", r"RETURN '\U00000027'", r"RETURN `a\u0060b`"):
            with self.subTest(query=query):
                self.assertFalse(is_read_only(query))

    def test_backslash_escapes_in_identifiers_fail_closed(self):
        self.assertFalse(is_read_only(r"RETURN `a\`b`"))

    def test_multiple_statements_fail_closed(self):
        self.assertFalse(is_read_only("RETURN 1; RETURN 2"))

    def test_non_read_statement_prefix_is_rejected(self):
        for query in ("", "ALTER CURRENT USER SET PASSWORD FROM 'a' TO 'b'", "RENAME USER a TO b"):
            with self.subTest(query=query):
                self.assertFalse(is_read_only(query))

    def test_read_only_identifiers_do_not_turn_into_executable_keywords(self):
        for name in ("a'b", 'a"b', "a``b", "SET DELETE", "name // comment"):
            with self.subTest(name=name):
                self.assertTrue(is_read_only(f"MATCH (n) WITH n AS `{name}` RETURN `{name}`"))

    def test_literal_contents_remain_data(self):
        for query in (
            "RETURN 'SET DELETE CALL; // /* ` and Ольвия' AS value",
            'RETURN "SET DELETE; // /* `" AS value',
            r"RETURN 'it\'s a coin' AS value",
            r'RETURN "say \"coin\"" AS value',
            "OPTIONAL MATCH (n:Coin) RETURN n",
            "WITH 1 AS n RETURN n",
            "UNWIND [1, 2] AS n RETURN n",
        ):
            with self.subTest(query=query):
                self.assertTrue(is_read_only(query))

    def test_rejected_query_never_reaches_the_database(self):
        engine = GraphRAG(Mock(), None)
        engine._vocab = {}
        engine.text_to_cypher = Mock(return_value=(
            "MATCH (n) WITH n AS `a'b` SET `a'b`.x = 1 RETURN 1"
        ))
        engine.read = Mock()
        engine.grounded_answer = Mock()
        result = engine.ask("test", max_attempts=1)
        self.assertIn("not read-only", result.error or "")
        engine.read.assert_not_called()
        engine.grounded_answer.assert_not_called()


if __name__ == "__main__":
    unittest.main()
