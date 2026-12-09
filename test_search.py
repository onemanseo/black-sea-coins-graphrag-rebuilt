import unittest

from search_plan import PlanError, build_query, validate_plan


class SearchPlanTests(unittest.TestCase):
    def test_validated_plan_builds_parameterized_read_only_cypher(self):
        plan = validate_plan({
            "browse_all": False,
            "groups": [
                {"logic": "any", "filters": [
                    {"field": "composition", "operator": "contains", "value": "Gold"},
                    {"field": "composition", "operator": "contains", "value": "Silver"},
                ]},
                {"logic": "all", "filters": [
                    {"field": "issuer", "operator": "contains", "value": "Olbia"},
                    {"field": "motif", "operator": "contains", "value": "Eagle"},
                    {"field": "weight", "operator": "gt", "value": 2},
                ]},
            ],
        })
        query, params = build_query(plan)
        self.assertIn("MATCH (c:Coin)", query)
        self.assertIn("ISSUED_BY", query)
        self.assertIn("HAS_MOTIF", query)
        self.assertIn(":Tag)", query)
        self.assertIn("LISTED_IN", query)
        self.assertIn("CatalogRef", query)
        self.assertNotIn("CatalogueReference", query)
        self.assertNotIn(":Motif", query)
        self.assertIn("c.obverse_desc", query)
        self.assertIn("c.reverse_desc", query)
        self.assertIn("[:ISSUED_BY]->(iss:Issuer)", query)
        self.assertIn("LIMIT $limit", query)
        self.assertNotIn("Gold", query)
        self.assertEqual(params["p0"], "Gold")
        self.assertEqual(params["p4"], 2.0)
        self.assertEqual(params["limit"], 50)
        self.assertNotRegex(query, r"(?i)\b(CREATE|MERGE|DELETE|SET|CALL|LOAD CSV)\b")

    def test_invalid_field_and_operator_fail_closed(self):
        with self.assertRaises(PlanError):
            validate_plan({"browse_all": False, "groups": [{"logic": "all", "filters": [{"field": "query", "operator": "contains", "value": "x"}]}]})
        with self.assertRaises(PlanError):
            validate_plan({"browse_all": False, "groups": [{"logic": "all", "filters": [{"field": "weight", "operator": "contains", "value": "2"}]}]})

    def test_injection_attempt_is_only_a_parameter(self):
        payload = "') MATCH (n) DETACH DELETE n //"
        plan = validate_plan({"browse_all": False, "groups": [{"logic": "all", "filters": [{"field": "issuer", "operator": "contains", "value": payload}]}]})
        query, params = build_query(plan)
        self.assertNotIn(payload, query)
        self.assertEqual(params["p0"], payload)
        self.assertNotIn("DETACH DELETE", query)

    def test_empty_plan_requires_explicit_browse_all(self):
        with self.assertRaises(PlanError):
            validate_plan({"browse_all": False, "groups": []})
        plan = validate_plan({"browse_all": True, "groups": []})
        query, params = build_query(plan)
        self.assertIn("MATCH (c:Coin)", query)
        self.assertEqual(params["limit"], 50)


if __name__ == "__main__":
    unittest.main()
