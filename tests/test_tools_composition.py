"""Partial tool expectations and full argument validation must agree on composed schemas."""
import importlib.util
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from llm_quantcheck import tool_schema, tools  # noqa: E402

TEXT = {"type": "string"}
INTERVAL = {"type": "string", "enum": ["1m", "1h", "1M"]}
ADDRESS = {"type": "object", "required": ["city"], "properties": {"city": TEXT, "zip": TEXT}}


def judge(schema, expected, given):
    function = {"name": "schedule", "parameters": schema}
    task = {"id": "case", "tools": [{"type": "function", "function": function}],
            "expect": {"calls": [{"name": "schedule", "arguments": expected}]}}
    call = {"type": "function", "function": {"name": "schedule", "arguments": json.dumps(given)}}
    reply = {"choices": [{"finish_reason": "tool_calls", "message": {"role": "assistant", "tool_calls": [call]}}]}
    checks = tool_schema.compile_tasks([task])["case"]
    problem = tools.judge(task, reply, checks)
    return problem[0] if problem else None


@unittest.skipUnless(importlib.util.find_spec("jsonschema"), "install the schema extra")
class CompositionTests(unittest.TestCase):
    def test_open_ended_schema_cannot_authorize_invented_fields(self):
        for rules in ({"additionalProperties": True}, {"additionalProperties": {}},
                      {"additionalProperties": {"type": "boolean"}}, {"patternProperties": {"^extra": {}}}):
            schema = {"properties": {"city": TEXT}, **rules}
            expected = {"city": "Oslo"}
            with self.subTest(rules=rules):
                self.assertIsNone(judge(schema, expected, expected))
                self.assertEqual(judge(schema, expected, dict(expected, extra=True)), "unknown_field")
        for policy in ({"additionalProperties": TEXT}, {"patternProperties": {".*": TEXT}}):
            expected = {"labels": {"x": "known"}}
            actual = {"labels": {"x": "known", "y": "new"}}
            self.assertEqual(judge({"properties": {"labels": policy}}, expected, actual), "unknown_field")

    def test_mixed_enum_and_free_text_is_exact_only_for_enumerated_values(self):
        for choice in ({"enum": ["auto"]}, {"const": "auto"}):
            schema = {"properties": {"place": {"anyOf": [choice, TEXT]}}}
            self.assertIsNone(judge(schema, {"place": "New York"}, {"place": "new york"}))
            self.assertEqual(judge(schema, {"place": "auto"}, {"place": "AUTO"}), "wrong_value")

    def test_one_month_is_not_one_minute_even_when_both_are_allowed(self):
        ref = {"$ref": "#/$defs/Interval"}
        for field in ({"anyOf": [ref, {"type": "null"}]}, {"allOf": [ref]},
                      {"oneOf": [{"const": "1m"}, {"const": "1M"}]}):
            with self.subTest(field=field):
                schema = {"$defs": {"Interval": INTERVAL}, "properties": {"period": field}}
                self.assertEqual(judge(schema, {"period": "1m"}, {"period": "1M"}), "wrong_value")
                self.assertIsNone(judge(schema, {"period": "1m"}, {"period": "1m"}))

    def test_mapping_values_use_the_enum_in_additional_properties(self):
        mapping = {"type": "object", "additionalProperties": {"$ref": "#/$defs/Interval"}}
        schema = {"$defs": {"Interval": INTERVAL}, "properties": {"periods": mapping}}
        expected = {"periods": {"job": "1m"}}
        self.assertIsNone(judge(schema, expected, expected))
        self.assertEqual(judge(schema, expected, {"periods": {"job": "1M"}}), "wrong_value")

    def test_tuple_enum_is_exact_but_adjacent_free_text_ignores_case(self):
        pair = [INTERVAL, TEXT]
        schemas = [{"properties": {"pair": {"type": "array", "prefixItems": pair}}},
                   {"$schema": "http://json-schema.org/draft-07/schema#",
                    "properties": {"pair": {"type": "array", "items": pair}}}]
        for schema in schemas:
            with self.subTest(draft=schema.get("$schema")):
                expected = {"pair": ["1m", "Oslo"]}
                self.assertIsNone(judge(schema, expected, {"pair": ["1m", "OSLO"]}))
                self.assertEqual(judge(schema, expected, {"pair": ["1M", "OSLO"]}), "wrong_value")

    def test_address_field_declared_in_a_branch_is_known(self):
        ref = {"$ref": "#/$defs/Address"}
        for field in ({"anyOf": [ref, {"type": "null"}]}, {"allOf": [ref]},
                      {"oneOf": [ref, {"type": "object", "required": ["latitude"]}]}):
            with self.subTest(field=field):
                schema = {"$defs": {"Address": ADDRESS}, "properties": {"address": field}}
                expected = {"address": {"city": "Oslo"}}
                answer = {"address": {"city": "Oslo", "zip": "0150"}}
                self.assertIsNone(judge(schema, expected, answer))
                answer["address"]["invented"] = True
                self.assertEqual(judge(schema, expected, answer), "unknown_field")

    def test_root_union_and_intersection_preserve_partial_matching(self):
        schemas = [{"oneOf": [ADDRESS, {"type": "object", "required": ["latitude"]}]},
                   {"allOf": [{"properties": {"city": TEXT}}, {"properties": {"zip": TEXT}}]}]
        for schema in schemas:
            with self.subTest(schema=schema):
                self.assertIsNone(judge(schema, {"city": "Oslo"}, {"city": "Oslo", "zip": "0150"}))

    def test_literal_ref_in_expected_data_is_never_treated_as_a_schema_pointer(self):
        schema = {"properties": {"document": {"type": "object"}}}
        for value in ("users", "#/definitions/Pet", {"collection": "users"}):
            with self.subTest(value=value):
                expected = {"document": {"owner": {"$ref": value}}}
                self.assertIsNone(judge(schema, expected, expected))
