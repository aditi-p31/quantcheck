"""Observe Ollama's active window before the first prompt and after each answer using an offline HTTP stand-in."""
import importlib.util
import io
import json
from pathlib import Path
import sys
import unittest
from unittest import mock
from urllib.error import HTTPError
import xml.etree.ElementTree as ET

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "src")]
from test_tools import TASKS, ToolCase, good  # noqa: E402
from llm_quantcheck import endpoint, tools  # noqa: E402

ROOT_URL = "http://127.0.0.1:9876/local"
CHAT = ROOT_URL + "/v1/chat/completions"
PS = ROOT_URL + "/api/ps"
FLAG = "--min-ollama-context"
FLOOR = 64000
ACTIVE = {"name": "small:latest", "context_length": FLOOR}
OTHER = {"name": "private-unrelated-model", "context_length": 131072}


def page(*rows):
    return {"models": list(rows)}


class ContextTests(ToolCase):
    def check(self, pages, *options, minimum=FLOOR, requested="small", reported="small:latest",
              wrong=False, refuse=None, before=None, code=0, folder="out"):
        tasks = [TASKS[name] for name in ("weather", "time", "timer")]
        Path("tasks.jsonl").write_text("".join(json.dumps(t) + "\n" for t in tasks), encoding="utf-8")
        calls, answers = [], iter(tasks)
        windows = iter([page() if before is None else before, *pages])
        listed = False

        def send(server, url, payload=None, timeout=None):
            nonlocal listed
            if url == ROOT_URL + "/v1/models":
                self.assertIsNone(payload)
                self.assertFalse(calls)
                listed = True
                data = {"data": [{"id": requested}]}
            elif url == CHAT:
                calls.append(url)
                task = next(answers)
                self.assertEqual(payload["messages"], task["messages"])
                self.assertEqual(payload["model"], requested)
                self.assertNotIn("options", payload)
                if task["id"] == refuse:
                    error = HTTPError(CHAT, 400, "private-diagnostic", {}, io.BytesIO())
                    error.start = "private-diagnostic"
                    raise error
                message, stop = ({"content": "private-answer"}, "stop") if wrong else good(task)
                data = {"choices": [{"message": dict(message, role="assistant"), "finish_reason": stop}]}
                if reported is not None:
                    data["model"] = reported
            else:
                self.assertEqual(url, PS)
                self.assertTrue(listed)
                self.assertIsNone(payload)
                calls.append(url)
                data = next(windows)
                if isinstance(data, Exception):
                    raise data
                if isinstance(data, bytes):
                    return data, "application/json"
            return json.dumps(data).encode(), "application/json"

        args = (FLAG, minimum) if minimum is not None else ()
        report, junit = folder + ".json", folder + ".xml"
        with mock.patch.object(endpoint.Server, "send", send):
            got, out, err = self.call("--base-url", CHAT, "--model", requested, "--out-dir", folder, "--json", report,
                                      "--junit", junit, "--tasks", "tasks.jsonl", *args, *options, command="tools")
        self.assertEqual(got, code, out + err)
        self.assertNotRegex(out + err + Path(report).read_text() + Path(junit).read_text(),
                            "private-unrelated-model|private-answer|private-diagnostic")
        target, = json.loads(Path(report).read_text())["targets"]
        self.junit = ET.parse(junit).getroot()
        self.requests = calls
        return target, out + err

    def test_no_ollama_traffic_or_metadata_by_default(self):
        target, output = self.check([], minimum=None)
        self.assertEqual(self.requests, [CHAT] * 3)
        self.assertNotIn("ollama_context", target)
        self.assertNotIn("ollama_context", self.saved())
        self.assertNotIn(FLAG, output)

    def test_invalid_minimum_rejected_before_contacting_server(self):
        for value in ("0", "-1", "1.5", "many", "64k", "private-diagnostic", str(2**31)):
            with self.subTest(value=value), mock.patch.object(endpoint.Server, "send") as send:
                code, _, err = self.call("--base-url", CHAT, "--model", "small", FLAG, value, command="tools")
                self.assertEqual(code, 2)
                self.assertIn(FLAG, err)
                self.assertIn("positive whole number", err)
                self.assertNotRegex(err, "64k|private-diagnostic|many")
                send.assert_not_called()

    def test_tracks_only_requested_model_after_every_answer(self):
        pages = [page(OTHER, ACTIVE), page({"model": "small", "context_length": 65536}), page(ACTIVE, OTHER)]
        target, out = self.check(pages)
        self.assertEqual(self.requests, [PS] + [CHAT, PS] * 3)
        expected = {"minimum": FLOOR, "observed": [64000, 65536, 64000]}
        self.assertEqual(target["ollama_context"], expected)
        self.assertEqual(self.saved()["ollama_context"], expected)
        self.assertEqual(target["passed"], 3)
        self.assertIn(FLAG + " 64000", next(line for line in out.splitlines() if "--baseline" in line))
        self.assertNotIn("private-unrelated-model", json.dumps(self.saved()))

    def test_a_smaller_initial_window_can_reload_and_be_used_as_a_baseline(self):
        low = dict(ACTIVE, context_length=4096, digest="a" * 64)
        large = page(dict(ACTIVE, digest=low["digest"]))
        target, _ = self.check([large] * 3, before=page(OTHER, low), folder="old")
        self.assertEqual(self.requests, [PS] + [CHAT, PS] * 3)
        expected = {"minimum": FLOOR, "before": 4096, "observed": [FLOOR] * 3}
        self.assertEqual(target["ollama_context"], expected)
        self.assertEqual(self.saved("old")["ollama_context"], expected)
        target, _ = self.check([large] * 3, "--baseline", "old/" + tools.FILE)
        self.assertEqual(target["newly_failed"], 0)
        self.assertEqual(target["passed"], 3)

    def test_small_initial_window_still_fails_if_small_after_the_first_answer(self):
        low = page(dict(ACTIVE, context_length=4096))
        target, _ = self.check([low], before=low, code=1)
        self.assertEqual(self.requests, [PS, CHAT, PS])
        self.assertEqual(target["ollama_context"], {"minimum": FLOOR, "before": 4096, "observed": [4096]})
        self.assertEqual(target["gates_failed"], ["below_ollama_context"])
        self.assertIsNotNone(self.junit.find(".//failure"))
        self.assertFalse(Path("out", tools.FILE).exists())

    def test_loaded_model_still_needs_a_matching_measurement_after_the_reply(self):
        target, _ = self.check([page(OTHER)], before=page(ACTIVE), code=2)
        self.assertEqual(self.requests, [PS, CHAT, PS])
        self.assertEqual(target["ollama_context"], {"minimum": FLOOR, "before": FLOOR, "observed": []})
        self.assertFalse(Path("out", tools.FILE).exists())

    def test_cold_start_requires_a_usable_initial_model_list(self):
        for i, initial in enumerate(({}, page(ACTIVE, ACTIVE), page({"name": "small"}))):
            with self.subTest(initial=initial):
                target, _ = self.check([], before=initial, code=2, folder="bad%d" % i)
                self.assertEqual(self.requests, [PS])
                self.assertEqual(target["ollama_context"], {"minimum": FLOOR, "observed": []})
        # A different model already loaded tells us nothing about the one we requested.
        target, _ = self.check([page(ACTIVE)] * 3, before=page(OTHER))
        self.assertEqual(self.requests, [PS] + [CHAT, PS] * 3)
        self.assertNotIn("before", target["ollama_context"])

    def test_a_transient_status_error_retries_only_the_reading(self):
        for i, failure in enumerate((HTTPError(PS, 503, "private-diagnostic", {}, io.BytesIO()),
                                     TimeoutError("private-diagnostic"))):
            with self.subTest(failure=failure):
                folder = "retry%d" % i
                target, _ = self.check([page(ACTIVE)] * 2 + [failure, page(ACTIVE)], folder=folder)
                self.assertEqual(self.requests, [PS] + [CHAT, PS] * 3 + [PS])
                self.assertEqual(target["ollama_context"]["observed"], [FLOOR] * 3)
                self.assertEqual(len(self.saved(folder)["rows"]), 3)
                self.assertEqual(target["passed"], 3)

    def test_a_second_status_error_is_unknown_even_on_the_initial_reading(self):
        for initial in (True, False):
            with self.subTest(initial=initial):
                folder = "first" if initial else "last"
                timeout = TimeoutError("private-diagnostic")
                busy = HTTPError(PS, 503, "private-diagnostic", {}, io.BytesIO())
                pages = [busy] if initial else [page(ACTIVE), timeout, busy]
                target, _ = self.check(pages, before=timeout if initial else None, folder=folder, code=2)
                self.assertEqual(self.requests, [PS, PS] if initial else [PS, CHAT, PS, CHAT, PS, PS])
                self.assertEqual(target["ollama_context"]["observed"], [] if initial else [FLOOR])
                self.assertIsNotNone(self.junit.find(".//error"))
                self.assertFalse(Path(folder, tools.FILE).exists())

    def test_copied_tag_cannot_borrow_the_original_models_window(self):
        target, output = self.check([page(OTHER)], before=page(OTHER), code=2)
        self.assertEqual(self.requests, [PS, CHAT, PS])
        self.assertEqual(target["ollama_context"], {"minimum": FLOOR, "observed": []})
        self.assertIn("ollama cp", output)
        self.assertIn("ollama ps", output)

    def test_model_digest_must_match_the_initial_reading(self):
        loaded = page(dict(ACTIVE, digest="a" * 64))
        changed = page(dict(ACTIVE, digest="b" * 64))
        target, _ = self.check([changed], before=loaded, code=2)
        self.assertEqual(self.requests, [PS, CHAT, PS])
        self.assertIn("model changed", target["reason"])
        self.assertFalse(Path("out", tools.FILE).exists())
        target, _ = self.check([loaded] * 3, before=loaded, folder="same")
        self.assertEqual(target["ollama_context"], {"minimum": FLOOR, "before": FLOOR, "observed": [FLOOR] * 3})
        self.assertEqual(self.saved("same")["ollama_context"], target["ollama_context"])

    def test_explicit_latest_also_matches_an_untagged_name(self):
        row = {"name": "small", "model": "small:latest", "context_length": 65536}
        target, _ = self.check([page(row)] * 3, requested="small:latest", reported="small")
        self.assertEqual(target["ollama_context"]["observed"], [65536] * 3)

    @unittest.skipUnless(importlib.util.find_spec("jsonschema"), "install the schema extra")
    def test_schema_and_active_window_checks_can_be_used_together(self):
        target, out = self.check([page(ACTIVE)] * 3, "--validate-schema")
        hint = next(line for line in out.splitlines() if "--baseline" in line)
        self.assertIn(FLAG + " 64000", hint)
        self.assertIn("--validate-schema", hint)
        self.assertIs(self.saved()["validate_schema"], True)
        self.assertIs(json.loads(Path("out.json").read_text())["validate_schema"], True)
        self.assertEqual(self.saved()["ollama_context"], target["ollama_context"])
        self.assertEqual(target["passed"], 3)

    def test_registry_port_is_not_a_model_tag(self):
        requested = "registry.example:5000/team/small"
        tagged = requested + ":latest"
        row = {"name": tagged, "context_length": 81920}
        target, _ = self.check([page(ACTIVE, row)] * 3, requested=requested, reported=tagged)
        self.assertEqual(target["ollama_context"]["observed"], [81920] * 3)

    def test_context_can_fall_on_a_later_answer(self):
        low = page(dict(ACTIVE, context_length=32768), OTHER)
        for i, (pages, expected) in enumerate([([low], [32768]), ([page(ACTIVE), low], [64000, 32768])]):
            with self.subTest(answer=i + 1):
                folder = "low%d" % i
                target, output = self.check(pages, folder=folder, code=1)
                self.assertEqual(self.requests, [PS] + [CHAT, PS] * len(expected))
                self.assertEqual(target["ollama_context"], {"minimum": FLOOR, "observed": expected})
                self.assertEqual(target["gates_failed"], ["below_ollama_context"])
                self.assertIsNotNone(self.junit.find(".//failure"))
                self.assertIsNone(self.junit.find(".//error"))
                self.assertFalse(Path(folder, tools.FILE).exists())
                self.assertNotIn("--baseline", output)

    def test_no_window_is_inferred_for_a_refused_chat(self):
        target, _ = self.check([page(ACTIVE), page(ACTIVE)], "--min-passed", 3, refuse="time", code=1)
        self.assertEqual(self.requests, [PS, CHAT, PS, CHAT, CHAT, PS])
        self.assertEqual(target["ollama_context"]["observed"], [FLOOR, FLOOR])
        self.assertEqual(self.saved()["rows"][1]["problem"], "server_error")

    def test_missing_ambiguous_or_unusable_reading_is_not_zero(self):
        error = HTTPError(PS, 404, "private-diagnostic", {}, io.BytesIO())
        # A chat endpoint might use this word to explain a tool refusal. This error is from /api/ps.
        error.start = "private-diagnostic --jinja"
        bad = [page(), page(OTHER), page(dict(ACTIVE, name="small:other")), page(ACTIVE, ACTIVE),
               page(dict(ACTIVE, model=OTHER["name"])), page(ACTIVE, "private-diagnostic"), b"[]",
               page(dict(ACTIVE, digest="  ")), page(dict(ACTIVE, digest=1234)),
               page({"context_length": 65536}), page({"name": "small"}), {"models": {}},
               b'{"models": [private-diagnostic', error]
        bad += [page(dict(ACTIVE, context_length=x)) for x in (None, False, True, 0, -1, 65536.0, "65536")]
        for i, problem in enumerate(bad):
            with self.subTest(problem=problem):
                folder = "unknown%d" % i
                target, _ = self.check([page(ACTIVE), problem], folder=folder, code=2)
                self.assertEqual(self.requests, [PS] + [CHAT, PS] * 2)
                self.assertEqual(target["ollama_context"], {"minimum": FLOOR, "observed": [64000]})
                self.assertNotIn("below_ollama_context", target["gates_failed"])
                if problem is error:
                    self.assertIn("/api/ps", target["reason"])
                    self.assertNotIn("--jinja", target["reason"])
                self.assertIsNotNone(self.junit.find(".//error"))
                self.assertFalse(Path(folder, tools.FILE).exists())

    def test_a_tag_cannot_silently_change_models_during_the_run(self):
        first = page(dict(ACTIVE, digest="a" * 64))
        last = page(dict(ACTIVE, digest="b" * 64))
        # An omitted digest on the middle reading cannot erase the first one.
        target, out = self.check([first, page(ACTIVE), last], code=2)
        self.assertEqual(self.requests, [PS] + [CHAT, PS] * 3)
        self.assertEqual(target["ollama_context"]["observed"], [FLOOR, FLOOR])
        self.assertIn("model changed", target["reason"])
        self.assertNotRegex(out + json.dumps(target), "a{64}|b{64}")
        self.assertFalse(Path("out", tools.FILE).exists())
        self.check([first] * 3, folder="stable")

    def test_chat_must_identify_the_model_even_if_a_matching_row_exists(self):
        for i, name in enumerate((None, "small:other")):
            with self.subTest(name=name):
                folder = "model%d" % i
                target, _ = self.check([page(ACTIVE)], reported=name, folder=folder, code=2)
                self.assertEqual(self.requests.count(CHAT), 1)
                self.assertEqual(target["ollama_context"]["observed"], [])
                self.assertFalse(Path(folder, tools.FILE).exists())

    def test_baseline_needs_the_same_minimum_and_a_reading_for_each_answer(self):
        self.check([page(ACTIVE)] * 3, folder="old")
        self.check([], minimum=None, folder="unchecked")
        with mock.patch.object(tools, "connect") as connect:
            for minimum, folder in ((FLOOR, "unchecked"), (None, "old"), (FLOOR - 1, "old")):
                with self.subTest(minimum=minimum, folder=folder):
                    code, _, err = self.call("--baseline", folder + "/" + tools.FILE, "--tasks", "tasks.jsonl",
                                             *((FLAG, minimum) if minimum else ()), command="tools")
                    self.assertEqual(code, 2)
                    self.assertIn(FLAG, err)
                    self.assertEqual(err.count("--baseline:"), 1)
            record = self.saved("old")
            for readings in ([FLOOR], [True] * 3, [FLOOR, FLOOR - 1, FLOOR]):
                with self.subTest(readings=readings):
                    record["ollama_context"]["observed"] = readings
                    Path("bad.json").write_text(json.dumps(record), encoding="utf-8")
                    code, _, err = self.call("--baseline", "bad.json", "--tasks", "tasks.jsonl",
                                             FLAG, FLOOR, command="tools")
                    self.assertEqual(code, 2)
                    self.assertEqual(err.count("--baseline:"), 1)
                    self.assertEqual(err.count("Ask the old build again"), 1)
            connect.assert_not_called()
        target, _ = self.check([page(ACTIVE)] * 3, "--baseline", "old/" + tools.FILE, wrong=True, code=1)
        self.assertEqual(target["newly_failed"], 3)
        self.assertEqual(target["gates_failed"], ["new_failure"])

    def test_baseline_replies_must_confirm_the_requested_model(self):
        self.check([page(ACTIVE)] * 3, folder="old")
        for changed in ("request", "missing reply model", "wrong reply model"):
            with self.subTest(changed=changed), mock.patch.object(tools, "connect") as connect:
                record = self.saved("old")
                if changed == "request":
                    record["model_requested"] = OTHER["name"]
                elif changed == "missing reply model":
                    del record["rows"][1]["reply"]["model"]
                else:
                    record["rows"][1]["reply"]["model"] = OTHER["name"]
                Path("bad.json").write_text(json.dumps(record), encoding="utf-8")
                code, _, err = self.call("--baseline", "bad.json", "--tasks", "tasks.jsonl", FLAG, FLOOR, command="tools")
                self.assertEqual(code, 2)
                self.assertEqual(err.count("--baseline:"), 1)
                self.assertIn("requested model", err)
                self.assertNotIn(OTHER["name"], err)
                connect.assert_not_called()

    def test_passing_the_context_check_does_not_override_answer_failures(self):
        target, _ = self.check([page(ACTIVE)] * 3, "--min-passed", 1, wrong=True, code=1)
        self.assertEqual(self.requests, [PS] + [CHAT, PS] * 3)
        self.assertEqual(target["gates_failed"], ["below_minimum"])
        self.assertEqual(target["passed"], 0)
        self.assertEqual(self.saved()["ollama_context"]["observed"], [FLOOR] * 3)
