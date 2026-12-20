"""Run with python3 -B -m unittest discover -s tests -p test_text_checks.py."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "harness"))
import compare_fp16  # noqa: E402
import text_checks as tc  # noqa: E402

EXAMPLES = ROOT / "examples" / "text" / "tasks.jsonl"


def result(answer, finish="stop", **checks):
    return tc.grade({"checks": checks}, answer, finish)


class SuiteTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "tasks.jsonl"
        self.task = {"id": "one", "prompt": " Reply\nnow ", "checks": {"exact": "done"}}

    def write(self, *rows):
        self.path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")

    def reject(self, *rows):
        self.write(*rows)
        with self.assertRaises(ValueError):
            tc.load_tasks(self.path)

    def test_preserve_content_and_optionals(self):
        second = dict(self.task, id="二", system="Réponds\nen français.", tag="Étiquette")
        self.write(self.task, second)
        self.path.write_bytes(b"\xef\xbb\xbf" + self.path.read_bytes())
        self.assertEqual(tc.load_tasks(self.path),
                         [dict(self.task, tag=None, system=None), second])

    def test_unreadable_and_empty(self):
        with self.assertRaises(ValueError):
            tc.load_tasks(self.path)
        for data in (b"", b" \n", b"\xff\n", b"[]", b"# note\n", b"{bad json}"):
            with self.subTest(data=data), self.assertRaises(ValueError):
                self.path.write_bytes(data)
                tc.load_tasks(self.path)

    def test_reject_entire_file_on_invalid_record(self):
        for tail in (b"\n", b"null\n", b"{}\n", b"no"):
            self.write(self.task)
            self.path.write_bytes(self.path.read_bytes() + tail)
            with self.assertRaisesRegex(ValueError, "line 2"):
                tc.load_tasks(self.path)
        self.reject(self.task, self.task)

    def test_duplicate_json_keys_at_any_level(self):
        for extra in ('"id":"two","checks":{"exact":"a"}',
                      '"checks":{"exact":"a","exact":"b"}',
                      '"checks":{"json_equals":{"x":1,"x":2}}'):
            self.path.write_text('{"id":"one","prompt":"go",' + extra + "}")
            with self.assertRaises(ValueError):
                tc.load_tasks(self.path)

    def test_bad_metadata(self):
        for field in ("id", "prompt", "checks"):
            self.reject({k: v for k, v in self.task.items() if k != field})
        for field, invalid in {
            "id": ["", "  ", " leading", "a\nb", 0, True, None],
            "prompt": ["", "  ", "\x00", "\ud800", "\u200b", 1, None, []],
            "tag": ["", "\t", "a\nb", 8],
            "system": ["", "  ", "\x00", "\udfff", False, []],
            "extra": ["a"],
        }.items():
            for value in invalid:
                with self.subTest(field=field, value=value):
                    self.reject(dict(self.task, **{field: value}))

    def test_malformed_rules_do_not_pass_by_default(self):
        for checks in (None, {}, [], {"regex": ".*"}, {"exact": ""}, {"exact": " padded"},
                       {"exact": False}, {"json_equals": 2}, {"json_equals": {}},
                       {"json_equals": []}, {"json_equals": {"x": float("nan")}},
                       {"contains": "abc"}, {"contains": []}, {"excludes": [" ", "ok"]},
                       {"contains": [1]}, {"contains": ["duplicate", "duplicate"]},
                       {"contains": ["April 5"], "excludes": ["April"]},
                       {"exact": "A", "contains": ["B"]}, {"exact": "A", "excludes": ["A"]},
                       {"exact": "A", "json_equals": {"x": 1}},
                       {"max_words": 3, "bullet_count": 2},
                       {"line_count": 3, "bullet_count": 1},
                       {"json_equals": [1], "bullet_count": 1}):
            with self.subTest(checks=checks):
                task = dict(self.task, checks=checks)
                self.reject(task)
                with self.assertRaises(ValueError):
                    tc.grade(task, "example", "stop")

    def test_count_rules_need_strict_positive_integer(self):
        for name in ("line_count", "bullet_count", "max_words"):
            for value in (True, False, 1.0, "2", 0, -1, None):
                with self.subTest(name=name, value=value):
                    self.reject(dict(self.task, checks={name: value}))

    def test_raw_one_of_is_a_standalone_list_of_distinct_valid_replies(self):
        for value in (None, False, [], "one", {}, [""], [" \t"], ["\0"], ["\ud800"],
                      ["one", "one"], ["one", False], [["one"]], ["one", {}]):
            with self.subTest(value=value):
                self.reject(dict(self.task, checks={"raw_one_of": value}))
                with self.assertRaises(ValueError):
                    result("one", raw_one_of=value)
        self.reject(dict(self.task, checks={"raw_one_of": ["one"], "exact": "one"}))

    def test_private_errors(self):
        secret = "SENSITIVE-RECORD"
        self.write(dict(self.task, id=secret, prompt=secret, checks={secret: secret}))
        with self.assertRaises(ValueError) as ctx:
            tc.load_tasks(self.path)
        self.assertNotIn(secret, str(ctx.exception))

    def test_programmatic_non_json_objects_rejected(self):
        for expected in ({1: "value"}, {"x": (1,)}, [{"x": float("inf")}], {"x": object()}):
            with self.assertRaises(ValueError):
                result("{}", json_equals=expected)


class GradingTests(unittest.TestCase):
    def test_raw_one_of_keeps_whitespace_case_and_unicode(self):
        allowed = ["Été", "July", "July\n", " 8 "]
        for reply in allowed:
            self.assertTrue(result(reply, raw_one_of=allowed)["passed"])
            self.assertEqual(result(reply, "length", raw_one_of=allowed)["failed"], ["truncated"])
        for reply in ("Été\u00a0", "E\u0301té", "july", "July\r\n", "\tJuly", "8", "July?"):
            self.assertEqual(result(reply, raw_one_of=allowed)["failed"], ["raw_one_of"])

    def test_exact_preserves_internal_whitespace_case_and_unicode(self):
        self.assertTrue(result("  \nÉté ☀\t", exact="Été ☀")["passed"])
        for answer in ("été ☀", "Été  ☀", "E\u0301té ☀", "Été ☀.", "Here: Été ☀"):
            self.assertEqual(result(answer, exact="Été ☀")["failed"], ["exact"])

    def test_invalid_empty_and_truncated_completion(self):
        for answer in (None, 1, False, {}, ["ok"], "ok\0", "\udc00"):
            self.assertEqual(result(answer, exact="ok")["failed"], ["invalid_answer"])
        for answer in ("", " \r\n\t", "\u200b"):
            self.assertEqual(result(answer, exact="ok")["failed"], ["empty_answer"])
        for finish in ("length", "max_tokens"):
            self.assertEqual(result("ok", finish, exact="ok"),
                             {"passed": False, "failed": ["truncated"]})
        for finish in ("", None, False, "tool_calls", "error", "cancelled"):
            self.assertEqual(result("ok", finish, exact="ok")["failed"], ["invalid_finish"])
        self.assertEqual(result("", "length", exact="ok")["failed"], ["truncated", "empty_answer"])

    def test_combined_failures_are_fixed_and_ordered(self):
        private = "SENSITIVE"
        r = result(private + " message\nsecond line", "length", excludes=[private],
                   contains=["required", "message"], line_count=1, max_words=2)
        self.assertEqual(r, {"passed": False,
                            "failed": ["truncated", "contains", "excludes", "line_count", "max_words"]})
        self.assertNotIn(private, json.dumps(r))

    def test_terms_are_literal_case_sensitive_substrings(self):
        checks = dict(contains=["[x]", "a.*", "day"], excludes=["Sun", "Fri"])
        self.assertTrue(result("[x] a.* Monday", **checks)["passed"])
        self.assertEqual(result("x abc Friday", **checks)["failed"], ["contains", "excludes"])
        self.assertTrue(result("[x] a.* sunday", **checks)["passed"])

    def test_line_count_and_bullets(self):
        self.assertTrue(result("- one\r\n- two\n", line_count=2, bullet_count=2)["passed"])
        for text in ("1. one\n2. two", "- one\n- ", "- one\n\n- two", "- one\n - two", "-one\n-two"):
            self.assertEqual(result(text, bullet_count=2)["failed"], ["bullet_count"])
        self.assertEqual(result("A\n  \nB", line_count=3)["failed"], ["line_count"])
        self.assertTrue(result("\n A\nB\n", line_count=2)["passed"])

    def test_words_use_whitespace_and_include_bullet_markers(self):
        self.assertTrue(result("A\tB  C\n東京駅", max_words=4)["passed"])
        self.assertFalse(result("A\tB  C\n東京駅", max_words=3)["passed"])
        self.assertFalse(result("- A\n- B C", bullet_count=2, max_words=4)["passed"])

    def test_json_object_order_and_formatting(self):
        expected = {"label": "Série", "payload": [True, 1, 2.5, None, {"value": []}]}
        actual = dict(reversed(list(expected.items())))
        self.assertTrue(result(json.dumps(actual, indent=2), json_equals=expected)["passed"])
        self.assertTrue(result('[1,{"x":false}]', json_equals=[1, {"x": False}])["passed"])

    def test_json_preserves_types_and_order_recursively(self):
        for changed in ("true", "1.0", '"1"', "0", "null", "[]"):
            self.assertEqual(result('{"a":[' + changed + ']}', json_equals={"a": [1]})["failed"],
                             ["json_equals"])
        for changed in ('[1,2,3]', '[2,1]', '[1]', '{}', 'true'):
            self.assertEqual(result(changed, json_equals=[1, 2])["failed"], ["json_equals"])

    def test_json_strict_syntax_and_numeric_precision(self):
        bad = ['[NaN]', '[Infinity]', '[-Infinity]', '[1e500]', '[1e-500]',
               '[0.10000000000000000000001]', '[1.0] trailing', '~json\n[1]\n~',
               '[1,]', '[1][2]', '{"a":{"a":1,"a":2}}', '[1] // note', r'["\ud800"]',
               "[" * 65 + "]" * 65, "[" * 2000 + "]" * 2000]
        for text in bad:
            with self.subTest(case=text[:50]):
                self.assertEqual(result(text, json_equals=[0.1])["failed"], ["invalid_json"])
        self.assertTrue(result("[0.100]", json_equals=[0.1])["passed"])


class BundledTasks(unittest.TestCase):
    def test_wrong_meaning_or_item_names_cannot_pass_as_literal_matches(self):
        tasks = {t["id"]: t for t in tc.load_tasks(EXAMPLES)}
        for task, answer in (("public-notice", "North Gate stays closed at 16:30."),
                             ("public-notice", "False. North Gate reopens at 16:30."),
                             ("packing-list", "- compasses\n- maps\n- torches"),
                             ("packing-list", "- torch\n- map\n- compass")):
            with self.subTest(task=task, answer=answer):
                self.assertIn("exact", tc.grade(tasks[task], answer, "stop")["failed"])

    def test_all_references_and_prompt_loader_compatibility(self):
        refs = {
            "support-queue": "BILLING",
            "latest-update": "RUNNING",
            "cart-total": "13.80",
            "es-corrected-code": "Tx-0084B",
            "ja-platform": "7番線",
            "ticket-fields": '{"copies":6,"rush":false,"ticket":"0042"}',
            "catalog-missing": '{"translator":null,"title":"Harbor Notes","year":2019}',
            "restock-order": '["tape","ink"]',
            "de-booking": '{"naechte":4,"fruehstueck":true,"stadt":"Bremen"}',
            "fr-meeting": '{"fin":"10:35","ville":"Lyon"}',
            "merge-counts": '{"totals":{"blue":10,"red":6}}',
            "public-notice": "North Gate reopens at 16:30.",
            "packing-list": "- compass\n- map\n- torch",
            "es-handoff": "Turno Tarde\nPuerta B12",
            "deduplicate": "oak\nElm\npine",
            "quoted-label": "RETURNS",
        }
        tasks = tc.load_tasks(EXAMPLES)
        self.assertEqual(len(tasks), 16)
        self.assertEqual(set(refs), {t["id"] for t in tasks})
        # The original suite stays unchanged. The rule guide adds a strict route.
        guide = EXAMPLES.with_name("CONTRACT.md").read_text(encoding="utf-8")
        examples = guide.split("```jsonl\n", 1)[1].split("```", 1)[0]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "guide.jsonl"
            path.write_text(examples, encoding="utf-8")
            custom = tc.load_tasks(path)
        self.assertEqual({c for t in tasks + custom for c in t["checks"]}, set(tc.CHECK_NAMES))
        route, = (task for task in custom if task["id"] == "route")
        for answer in ("RETURNS", "RMA"):
            self.assertTrue(tc.grade(route, answer, "stop")["passed"])
        self.assertFalse(tc.grade(route, "RETURNS\n", "stop")["passed"])
        prompts = compare_fp16.load_prompts(EXAMPLES)
        self.assertEqual(len(prompts), len(tasks))
        for task, prompt in zip(tasks, prompts):
            with self.subTest(task=task["id"]):
                for key in ("prompt", "system", "tag", "id"):
                    self.assertEqual(task[key], prompt[key])
                reference = refs[task["id"]]
                self.assertTrue(tc.grade(task, reference, "stop")["passed"])
                self.assertEqual(tc.grade(task, reference, "length")["failed"], ["truncated"])
                wrong = tc.grade(task, "unrelated reply", "stop")
                self.assertFalse(wrong["passed"])
                self.assertTrue(set(wrong["failed"]) <= set(tc.FAILURE_CODES))


if __name__ == "__main__":
    unittest.main()
