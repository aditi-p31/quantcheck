"""Check the optional tool argument validator with offline chat completions."""
import importlib.util
import json
from pathlib import Path
import sys
import unittest
from unittest import mock
import xml.etree.ElementTree as ET

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "src")]
from test_tools import ToolCase, sent  # noqa: E402
from llm_quantcheck import endpoint, tools  # noqa: E402

WITH_SCHEMA = unittest.skipUnless(importlib.util.find_spec("jsonschema"), "install the schema extra")
FUNCTION = "private_handoff"
TOPIC = {"topic": "billing"}
VALID = dict(TOPIC, customer_summary="Private request to waive a fee.")


def handoff(name="case"):
    # The topic is fixed, but the model should write the summary in its own words.
    schema = {"type": "object", "required": ["topic", "customer_summary"], "properties": {
        "topic": {"type": "string", "enum": ["billing", "other"]},
        "customer_summary": {"type": "string", "minLength": 5}}}
    return {"id": name, "messages": [{"role": "user", "content": "Private prompt"}],
            "tools": [{"type": "function", "function": {"name": FUNCTION, "parameters": schema}}],
            "expect": {"calls": [{"name": FUNCTION, "arguments": TOPIC}]}}


class SchemaTests(ToolCase):
    def check(self, tasks, replies, *options, folder="out", code=0):
        Path("tasks.jsonl").write_text("".join(json.dumps(t) + "\n" for t in tasks), encoding="utf-8")
        answered = []

        def send(server, url, payload=None, timeout=None):
            if payload is None:
                return b'{"data":[{"id":"test"}]}', "application/json"
            i = len(answered)
            self.assertEqual(payload["tools"], tasks[i]["tools"])
            self.assertNotIn("expect", payload)
            answered.append(payload)
            message = (dict(sent([(FUNCTION, args) for args in replies[i]]), role="assistant") if replies[i]
                       else {"role": "assistant", "content": "Done"})
            reply = {"model": "test", "choices": [{"message": message, "finish_reason": "tool_calls" if replies[i] else "stop"}]}
            return json.dumps(reply).encode(), "application/json"

        with mock.patch.object(endpoint.Server, "send", send):
            got, out, err = self.call("--base-url", "http://127.0.0.1:9876/v1", "--model", "test", "--tasks",
                                      "tasks.jsonl", "--out-dir", folder, *options, command="tools")
        self.assertEqual(got, code, out + err)
        self.assertEqual(len(answered), len(replies))
        return out + err

    def test_default_partial_matching_needs_no_dependency(self):
        with mock.patch.dict(sys.modules, {"jsonschema": None}):
            out = self.check([handoff()], [[TOPIC]], "--min-passed", 1, "--json", "r.json")
        self.assertTrue(self.saved()["rows"][0]["right"])
        self.assertNotIn("--validate-schema", out)
        self.assertNotIn("validate_schema", self.saved())
        self.assertNotIn("validate_schema", json.loads(Path("r.json").read_text()))

    def test_missing_dependency_never_silently_relaxes_the_check(self):
        with mock.patch.dict(sys.modules, {"jsonschema": None}), mock.patch.object(tools, "connect") as connect:
            out = self.check([handoff()], [], "--validate-schema", code=2)
        connect.assert_not_called()
        self.assertIn("llm-quantcheck[schema]", out)
        self.assertFalse(Path("out").exists())

    @WITH_SCHEMA
    def test_example_support_calls_need_the_team_and_a_nonblank_summary(self):
        path = HERE.parent / "examples/tools/support.jsonl"
        questions = tools.Questions(path, validate_schema=True)
        lookup, review = questions.tasks

        def judge(task, name, args):
            message = dict(sent([(name, args)]), role="assistant")
            reply = {"choices": [{"message": message, "finish_reason": "tool_calls"}]}
            result = tools.judge(task, reply, questions.validators[task["id"]])
            return result[0] if result else None

        self.assertIsNone(judge(lookup, "look_up_policy", {"topic": "returns"}))
        args = {"team": "billing"}
        self.assertEqual(judge(review, "prepare_review", args), "schema_required")
        for summary, problem in (("Hi", "schema_minLength"), ("    \t  ", "schema_pattern"),
                                 ("x" * 301, "schema_maxLength"), ("Review the inspection fee.", None)):
            with self.subTest(summary=summary):
                self.assertEqual(judge(review, "prepare_review", dict(args, summary=summary)), problem)
        self.assertEqual(judge(review, "prepare_review", {"team": "support", "summary": "Review the inspection fee."}),
                         "wrong_value")

    @WITH_SCHEMA
    def test_required_type_length_and_topic_are_independent_and_private(self):
        answers = [VALID, TOPIC, dict(TOPIC, customer_summary=42), dict(TOPIC, customer_summary="Hi"),
                   dict(VALID, topic="other")]
        output = self.check([handoff("case%d" % i) for i in range(len(answers))], [[a] for a in answers],
                            "--validate-schema", "--min-passed", len(answers), "--json", "r.json", "--junit", "r.xml", code=1)
        self.assertIn("--validate-schema", next(line for line in output.splitlines() if "--baseline" in line))
        problems = ["schema_required", "schema_type", "schema_minLength", "wrong_value"]
        self.assertEqual([r["problem"] for r in self.saved()["rows"]], [None] + problems)
        report = json.loads(Path("r.json").read_text())
        self.assertIs(report["validate_schema"], True)
        self.assertIs(self.saved()["validate_schema"], True)
        target, = report["targets"]
        self.assertEqual(target["passed"], 1)
        self.assertEqual(target["schema_tasks_checked"], 4)
        self.assertEqual([f["codes"] for f in target["failures"]], [[p] for p in problems])
        self.assertEqual([f.get("type") for f in ET.parse("r.xml").iter("failure")], problems)
        for text in (output, Path("r.json").read_text(), Path("r.xml").read_text()):
            self.assertNotRegex(text, "customer_summary|private_handoff|Private prompt|Private request|billing")

    @WITH_SCHEMA
    def test_draft7_dependencies_and_referenced_fields(self):
        tasks = [handoff("a"), handoff("b")]
        for task in tasks:
            func = task["tools"][0]["function"]
            schema = func["parameters"]
            schema["required"] = ["topic"]
            schema["dependencies"] = {"topic": ["customer_summary"]}
            func["parameters"] = {"$schema": "http://json-schema.org/draft-07/schema#",
                                  "definitions": {"params": schema}, "$ref": "#/definitions/params"}
        self.check(tasks, [[VALID], [TOPIC]], "--validate-schema", "--min-passed", 2, code=1)
        self.assertEqual([r["problem"] for r in self.saved()["rows"]], [None, "schema_invalid"])

    @WITH_SCHEMA
    def test_mixed_draft7_dependencies_check_each_schema_in_both_orders(self):
        for i in range(2):
            task = handoff()
            params = task["tools"][0]["function"]["parameters"]
            params["$schema"] = "http://json-schema.org/draft-07/schema#"
            params["dependencies"] = dict([("topic", {"required": ["customer_summary"]}),
                                            ("customer_summary", ["topic"])][::1 if i else -1])
            self.check([task], [[VALID]], "--validate-schema", folder="pass%d" % i)
            params["dependencies"]["topic"] = {"requried": ["customer_summary"]}
            self.check([task], [], "--validate-schema", code=2, folder="stop%d" % i)

    @WITH_SCHEMA
    def test_unusable_regular_expressions_stop_before_connecting(self):
        for pattern in (r"^.{1,4294967296}$", r"^\p{L}$"):
            task = handoff()
            task["tools"][0]["function"]["parameters"]["properties"]["customer_summary"]["pattern"] = pattern
            output = self.check([task], [], "--validate-schema", code=2)
            self.assertIn("regular expressions", output)
            self.assertNotIn(pattern, output)

    @WITH_SCHEMA
    def test_content_annotations_and_openapi_keywords(self):
        task = handoff()
        field = task["tools"][0]["function"]["parameters"]["properties"]["customer_summary"]
        field.update(contentMediaType="image/png", contentEncoding="base64", contentSchema={"type": "string"})
        out = self.check([task], [[VALID]], "--validate-schema", "--min-passed", 1)
        self.assertIn("content annotations", out)
        field["nullable"] = True
        self.assertIn("OpenAPI", self.check([task], [], "--validate-schema", code=2, folder="bad"))

    @WITH_SCHEMA
    def test_unknown_keywords_are_not_silently_ignored(self):
        for key in ("minLenght", "requried", "dependencies", "sensitive-value"):
            task = handoff()
            task["tools"][0]["function"]["parameters"]["properties"]["customer_summary"][key] = (
                {"a": ["b"]} if key == "dependencies" else 5)
            with self.subTest(key=key), mock.patch.object(tools, "connect") as connect:
                output = self.check([task], [], "--validate-schema", code=2)
                self.assertIn("keyword", output)
                self.assertNotIn(key, output)
                connect.assert_not_called()

    @WITH_SCHEMA
    def test_check_keywords_even_when_a_reference_points_into_an_annotation(self):
        task = handoff()
        task["tools"][0]["function"]["parameters"] = {
            "$ref": "#/default/parameters", "default": {"parameters": {"requried": ["customer_summary"]}}}
        with mock.patch.object(tools, "connect") as connect:
            out = self.check([task], [], "--validate-schema", code=2)
            self.assertIn("keyword", out)
            connect.assert_not_called()

    @WITH_SCHEMA
    def test_draft_2020_fields_beside_a_reference_keep_the_referenced_fields(self):
        task = handoff()
        func = task["tools"][0]["function"]
        func["parameters"] = {"$defs": {"params": func["parameters"]}, "$ref": "#/$defs/params",
                              "properties": {"order": {"type": "integer"}}}
        self.check([task], [[dict(VALID, order=12)]], "--validate-schema", "--min-passed", 1)

    @WITH_SCHEMA
    def test_format_annotation_and_local_reference(self):
        task = handoff()
        func = task["tools"][0]["function"]
        func["parameters"]["properties"]["customer_summary"]["format"] = "email"
        func["parameters"] = {"$defs": {"params": func["parameters"]}, "$ref": "#/$defs/params"}
        output = self.check([task], [[VALID]], "--validate-schema", "--min-passed", 1, "--json", "r.json")
        target, = json.loads(Path("r.json").read_text())["targets"]
        self.assertTrue(target["schema_format_unchecked"])
        self.assertEqual(target["schema_tasks_checked"], 1)
        self.assertIn("Formats were not checked", output)
        self.assertNotIn("email", output)

    @WITH_SCHEMA
    def test_zero_coverage_for_text_only(self):
        task = dict(handoff(), expect={"exact": "Done"})
        output = self.check([task], [[]], "--validate-schema", "--min-passed", 1, "--json", "r.json")
        self.assertEqual(self.saved()["schema_tasks_checked"], 0)
        self.assertIn("0 of 1 tasks", output)
        self.assertEqual(json.loads(Path("r.json").read_text())["targets"][0]["schema_tasks_checked"], 0)

    def test_overflow_in_direct_or_string_arguments(self):
        for arg in ({"x": float("inf")}, '{"x":1e9999}'):
            self.assertEqual(tools.arguments_of(arg), (None, ("broken_json", None)))
        with self.assertRaises(tools.card.Refused):
            tools.card.parse('{"x": 1e9999}')
        reply = {"choices": [{"finish_reason": "tool_calls", "message": sent([(FUNCTION, TOPIC)])}]}
        fn = reply["choices"][0]["message"]["tool_calls"][0]["function"]
        fn["arguments"] = dict(TOPIC, customer_summary="huge")
        parsed = tools.parse_reply(json.dumps(reply).replace('"huge"', '1e9999'))
        saved = tools.card.parse(json.dumps(parsed, allow_nan=False))
        self.assertEqual(tools.judge(handoff(), saved)[0], "broken_json")

    @WITH_SCHEMA
    def test_check_every_call_including_the_second_one(self):
        task = handoff()
        task["expect"]["calls"].append({"name": FUNCTION, "arguments": {"topic": "other"}})
        self.check([task], [[dict(VALID, topic="other"), TOPIC]], "--validate-schema", "--min-passed", 1, code=1)
        self.assertEqual(self.saved()["rows"][0]["problem"], "schema_required")

    @WITH_SCHEMA
    def test_local_reference_checks_nested_items_with_partial_expectations(self):
        def task(name):
            item = handoff(name)
            schema = item["tools"][0]["function"]["parameters"]
            schema["$defs"] = {"line": {"type": "object", "properties": {"quantity": {"type": "integer", "minimum": 1}}}}
            schema["properties"]["lines"] = {"type": "array", "items": {"$ref": "#/$defs/line"}}
            return item

        replies = [[dict(VALID, lines=[{"quantity": 1}, {"quantity": quantity}])] for quantity in (3, 0)]
        self.check([task("valid"), task("invalid")], replies, "--validate-schema", "--min-passed", 2, code=1)
        self.assertEqual([r["problem"] for r in self.saved()["rows"]], [None, "schema_minimum"])

    @WITH_SCHEMA
    def test_rescore_old_partial_baseline_before_counting_new_losses(self):
        tasks = [handoff("already-incomplete"), handoff("regression")]
        self.check(tasks, [[TOPIC], [VALID]], "--min-passed", 2, folder="old")
        self.assertEqual(self.saved("old")["right"], 2)
        self.check(tasks, [[TOPIC], [TOPIC]], "--validate-schema", "--baseline", "old/" + tools.FILE,
                   "--json", "r.json", code=1)
        target, = json.loads(Path("r.json").read_text())["targets"]
        self.assertEqual((target["passed"], target["newly_failed"]), (0, 1))
        self.assertEqual([f["task"] for f in target["failures"] if f["newly_failed"]], ["regression"])

    @WITH_SCHEMA
    def test_strict_baseline_cannot_be_reused_with_weaker_grading(self):
        self.check([handoff()], [[VALID]], "--validate-schema", folder="old")
        baseline = ("--baseline", "old/" + tools.FILE)
        with mock.patch.object(tools, "connect") as connect:
            out = self.check([handoff()], [], *baseline, code=2)
        connect.assert_not_called()
        self.assertIn("--baseline", out)
        self.assertIn("--validate-schema", out)
        self.assertFalse(Path("out").exists())
        self.check([handoff()], [[TOPIC]], *baseline, "--validate-schema", code=1)
        self.assertEqual(self.saved()["rows"][0]["problem"], "schema_required")

    @WITH_SCHEMA
    def test_validate_entire_file_and_reject_remote_references_before_connecting(self):
        for invalid in ({"minLength": -1}, {"$ref": "#/$defs/missing"}, {"$ref": "https://invalid.example/private.json"}):
            with self.subTest(invalid=invalid):
                broken = handoff("broken")
                broken["tools"][0]["function"]["parameters"]["properties"]["customer_summary"] = invalid
                with mock.patch.object(tools, "connect") as connect, mock.patch("socket.getaddrinfo") as dns:
                    out = self.check([handoff(), broken], [], "--validate-schema", code=2)
                connect.assert_not_called()
                dns.assert_not_called()
                self.assertIn("task 2, tool 1", out)
                self.assertNotRegex(out, "private.json|customer_summary|private_handoff|Private prompt")
                self.assertFalse(Path("out").exists())
