"""Validated query plans and a fixed, parameterized read-only Cypher builder."""
from __future__ import annotations

import math
from typing import Any


MAX_RESULTS = 50
MAX_FILTERS = 16
MAX_GROUPS = 8

STRING_FIELDS = {
    "issuer": "EXISTS { MATCH (c)-[:ISSUED_BY]->(n:Issuer) WHERE {condition} }",
    "mint": "EXISTS { MATCH (c)-[:MINTED_AT]->(n:Mint) WHERE {condition} }",
    "ruler": "EXISTS { MATCH (c)-[:STRUCK_UNDER]->(n:Ruler) WHERE {condition} }",
    "dynasty": "EXISTS { MATCH (c)-[:STRUCK_UNDER]->(:Ruler)-[:BELONGS_TO_DYNASTY]->(n:Dynasty) WHERE {condition} }",
    "motif": "EXISTS { MATCH (c)-[:HAS_MOTIF]->(n:Tag) WHERE {condition} }",
    "catalogue": "EXISTS { MATCH (c)-[:LISTED_IN]->(n:CatalogRef) WHERE {condition} }",
    "composition": "{condition}",
    "description": "{condition}",
}
NUMERIC_FIELDS = {"min_year", "max_year", "weight", "size"}
STRING_OPERATORS = {"contains", "eq"}
NUMERIC_OPERATORS = {"eq", "lt", "lte", "gt", "gte"}
OPERATOR_SQL = {"eq": "=", "lt": "<", "lte": "<=", "gt": ">", "gte": ">="}


class PlanError(ValueError):
    """The model response is not a safe and supported search plan."""


def validate_plan(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise PlanError("Search plan must be a JSON object")
    if set(raw) - {"browse_all", "groups"}:
        raise PlanError("Search plan contains unsupported top-level properties")
    browse_all = raw.get("browse_all")
    groups = raw.get("groups")
    if not isinstance(browse_all, bool) or not isinstance(groups, list):
        raise PlanError("Plan must include boolean browse_all and array groups")
    if len(groups) > MAX_GROUPS:
        raise PlanError("Too many filter groups")
    clean_groups = []
    count = 0
    for group in groups:
        if not isinstance(group, dict) or set(group) - {"logic", "filters"}:
            raise PlanError("Each filter group must be an object with only logic and filters")
        if not isinstance(group.get("logic"), str) or group["logic"] not in {"all", "any"}:
            raise PlanError("Each group must use logic 'all' or 'any'")
        filters = group.get("filters")
        if not isinstance(filters, list) or not filters:
            raise PlanError("Filter groups cannot be empty")
        clean_filters = []
        for item in filters:
            if not isinstance(item, dict) or set(item) - {"field", "operator", "value"}:
                raise PlanError("Each filter must contain only field, operator, and value")
            field = item.get("field")
            operator = item.get("operator")
            value = item.get("value")
            if not isinstance(field, str) or not isinstance(operator, str):
                raise PlanError("Filter field and operator must be strings")
            count += 1
            if count > MAX_FILTERS:
                raise PlanError("Too many filters")
            if field in STRING_FIELDS:
                if operator not in STRING_OPERATORS or not isinstance(value, str):
                    raise PlanError(f"Unsupported filter for {field}")
                value = value.strip()
                if not value or len(value) > 120:
                    raise PlanError("Text filter must contain 1–120 characters")
            elif field in NUMERIC_FIELDS:
                if operator not in NUMERIC_OPERATORS or isinstance(value, bool):
                    raise PlanError(f"Unsupported numeric filter for {field}")
                try:
                    value = float(value)
                except (TypeError, ValueError):
                    raise PlanError(f"{field} filter must be numeric") from None
                if not math.isfinite(value) or abs(value) > 1_000_000:
                    raise PlanError(f"{field} filter is outside the supported range")
                if field in {"min_year", "max_year"} and not value.is_integer():
                    raise PlanError("Year filters must be whole years")
                if field in {"min_year", "max_year"}:
                    value = int(value)
            else:
                raise PlanError(f"Unsupported field: {field!r}")
            clean_filters.append({"field": field, "operator": operator, "value": value})
        clean_groups.append({"logic": group["logic"], "filters": clean_filters})
    if not clean_groups and not browse_all:
        raise PlanError("The plan needs a filter or explicit browse_all=true")
    if clean_groups and browse_all:
        raise PlanError("browse_all must be false when filters are present")
    return {"browse_all": browse_all, "groups": clean_groups}


def _string_condition(field: str, operator: str, param: str) -> str:
    if field in {"composition", "description"}:
        property_expr = (
            "c.composition" if field == "composition"
            else "coalesce(c.obverse_desc, '') + ' ' + coalesce(c.reverse_desc, '')"
        )
        lhs = f"toLower(coalesce({property_expr}, ''))"
        rhs = f"toLower(${param})"
        return f"{lhs} CONTAINS {rhs}" if operator == "contains" else f"{lhs} = {rhs}"
    pattern = STRING_FIELDS[field]
    lhs = "toLower(coalesce(n.name, ''))" if field != "catalogue" else "toLower(coalesce(n.uid, ''))"
    rhs = f"toLower(${param})"
    comparison = f"{lhs} CONTAINS {rhs}" if operator == "contains" else f"{lhs} = {rhs}"
    return pattern.replace("{condition}", comparison)


def build_query(raw_plan: Any) -> tuple[str, dict[str, Any]]:
    plan = validate_plan(raw_plan)
    params: dict[str, Any] = {"limit": MAX_RESULTS}
    groups_sql = []
    n = 0
    for group in plan["groups"]:
        conditions = []
        for item in group["filters"]:
            parameter = f"p{n}"
            n += 1
            field, operator, value = item["field"], item["operator"], item["value"]
            params[parameter] = value
            if field in STRING_FIELDS:
                condition = _string_condition(field, operator, parameter)
            else:
                condition = f"c.{field} {OPERATOR_SQL[operator]} ${parameter}"
            conditions.append(condition)
        joiner = " AND " if group["logic"] == "all" else " OR "
        groups_sql.append("(" + joiner.join(conditions) + ")")
    where_sql = " AND ".join(groups_sql) if groups_sql else "true"
    query = f"""MATCH (c:Coin)
WHERE {where_sql}
RETURN c.id AS id, c.title AS title, c.url AS url,
       head([(c)-[:ISSUED_BY]->(iss:Issuer) | iss.name]) AS issuer,
       c.min_year AS min_year, c.max_year AS max_year,
       c.composition AS composition, c.weight AS weight, c.size AS size,
       [(c)-[:HAS_MOTIF]->(tag:Tag) | tag.name] AS tags,
       [(c)-[:LISTED_IN]->(ref:CatalogRef) | ref.uid] AS references,
       c.obverse_desc AS obverse_description,
       c.reverse_desc AS reverse_description,
       c.obverse_img AS obverse_image, c.reverse_img AS reverse_image,
       c.obverse_copyright AS obverse_copyright,
       c.reverse_copyright AS reverse_copyright,
       [(c)-[:MINTED_AT]->(m:Mint) | m.name] AS mints,
       [(c)-[:STRUCK_UNDER]->(r:Ruler) | r.name] AS rulers,
       [(c)-[:STRUCK_UNDER]->(:Ruler)-[:BELONGS_TO_DYNASTY]->(d:Dynasty) | d.name] AS dynasties
ORDER BY c.min_year, c.id
LIMIT $limit"""
    return query, params
