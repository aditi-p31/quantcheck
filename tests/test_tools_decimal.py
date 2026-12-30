"""Exact decimal increments in the optional tool schema check."""
from decimal import localcontext
import importlib.util
from pathlib import Path
import sys
import unittest

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / "src")]
from llm_quantcheck.tool_decimal import multiple_of  # noqa: E402


@unittest.skipUnless(importlib.util.find_spec("jsonschema"), "install the schema extra")
class ToolDecimalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from jsonschema import Draft7Validator, Draft202012Validator, validators

        cls.drafts = [validators.extend(draft, {"multipleOf": multiple_of})
                      for draft in (Draft7Validator, Draft202012Validator)]

    def test_every_cent_up_to_a_hundred(self):
        for draft in self.drafts:
            check = draft({"multipleOf": 0.01}).is_valid
            self.assertTrue(all(check(cents / 100) for cents in range(1, 10001)))
            for amount in (-19.99, 0, 8.2, 0.07):
                self.assertTrue(check(amount))
            for amount in (-0.001, 19.995, 0.07000000000000002):
                self.assertFalse(check(amount))

    def test_no_rounding_or_float_overflow(self):
        with localcontext() as context:
            context.prec = 3
            for draft in self.drafts:
                self.assertTrue(draft({"multipleOf": 0.01}).is_valid(10**309))
                self.assertTrue(draft({"multipleOf": 5}).is_valid(10**400))
                self.assertTrue(draft({"multipleOf": 1e-10}).is_valid(1e300))
                self.assertFalse(draft({"multipleOf": 0.03}).is_valid(10**309))
                self.assertFalse(draft({"multipleOf": 5}).is_valid(10**400 + 1))
                self.assertFalse(draft({"multipleOf": 0.01, "maximum": 100}).is_valid(10**309))

    def test_only_numbers_are_checked_and_failures_are_local(self):
        for draft in self.drafts:
            validator = draft({"multipleOf": 0.5})
            for value in (None, True, False, "0.7", [], {}):
                self.assertTrue(validator.is_valid(value))
            for value in (float("inf"), float("nan"), 1.2):
                error, = validator.iter_errors(value)
                self.assertEqual(error.validator, "multipleOf")
            self.assertTrue(validator.is_valid(1.5))

    def test_quantcheck_uses_decimal_steps_in_both_drafts(self):
        from llm_quantcheck import tool_schema

        for url in ("http://json-schema.org/draft-07/schema#", "https://json-schema.org/draft/2020-12/schema"):
            schema = {"$schema": url, "type": "object", "properties": {"price": {"multipleOf": 0.01}}}
            task = {"id": "sale", "tools": [{"function": {"name": "pay", "parameters": schema}}]}
            compiled = tool_schema.compile_tasks([task])["sale"]["pay"]
            self.assertIsNone(tool_schema.check(compiled, {"price": 19.99}))
            self.assertIsNotNone(tool_schema.check(compiled, {"price": 19.995}))
