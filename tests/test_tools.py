"""quantcheck tools against stand-in servers on this machine. No model, no download, no other address."""
import json
from pathlib import Path
import re
import sys
import unittest
from unittest import mock
import xml.etree.ElementTree as ET

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT / "src")]
from llm_quantcheck import doctor, tools  # noqa: E402
from pack_server import PackServer  # noqa: E402
from test_quick import KEY, QuickCase  # noqa: E402

TASKS = {task["id"]: task for task in tools.Questions().tasks}
CALLING = [name for name, task in TASKS.items() if task["expect"].get("calls")]


def right_calls(task):
    return [(call["name"], call["arguments"]) for call in task["expect"].get("calls", ())]


def sent(calls, content=None):
    """The fields of a message with these calls. Arguments that are a text are sent as they are."""
    return {"content": content, "tool_calls": [{"id": "c%d" % i, "type": "function", "function": {
        "name": name, "arguments": given if isinstance(given, str) else json.dumps(given)}} for i, (name, given) in enumerate(calls)]}


def good(task, _=None):
    if task["expect"].get("calls"):
        return sent(right_calls(task)), "tool_calls"
    return {"content": "It is %s." % task["expect"].get("text", "nice to meet you")}, "stop"


def as_text(form):
    """A server without a parser for tool calls: the model writes the right call and the server leaves it in the text."""
    def answer(task, _):
        calls = [form % json.dumps({"name": name, "arguments": given}) for name, given in right_calls(task)]
        return ({"content": "\n".join(calls)}, "stop") if calls else good(task)
    return answer


def only(name, *calls, content=None, finish="tool_calls"):
    """Right everywhere except in one task."""
    return lambda task, _: (sent(calls, content) if calls else {"content": content}, finish) if task["id"] == name else good(task)


WRONG = {"timer": sent([("set_timer", {"minutes": "5"})]), "heating": sent([("set_heating", '{"degrees": 21.5, "mode": "eco"')]),
         "light-off": {"content": "The light is off now."}}
IN_TEXT = ("weather", "time", "read-file", "shopping", "contact", "two-cities")


def bad_build(task, _):
    """The first example of docs/tools.md."""
    if task["id"] in IN_TEXT:
        return as_text("%s")(task, _)
    return (WRONG[task["id"]], "stop") if task["id"] in WRONG else good(task)


def new_build(task, _):
    """The second example of docs/tools.md."""
    found = {"time": sent([("get_weather", {"city": "Tokyo"})]), "two-cities": sent([("get_weather", {"city": "Paris"})])}
    return (found[task["id"]], "tool_calls") if task["id"] in found else good(task)


class ToolServer(PackServer):
    """"refuse" is (HTTP status, message) for every question, or for the tasks in "for_ids"."""

    def __init__(self, models, refuse=None, for_ids=None, **more):
        super().__init__(models, **more)
        self.tasks = {task["messages"][-1]["content"]: (task, None) for task in TASKS.values()}
        self.refuse, self.for_ids = refuse, for_ids or list(TASKS)

    def answer(self, request, body):
        if body and self.refuse and self.tasks[body["messages"][-1]["content"]][0]["id"] in self.for_ids:
            self.bodies.append(body)
            return request.reply(self.refuse[0], {"error": {"message": self.refuse[1]}})
        return super().answer(request, body)


class ToolCase(QuickCase):
    def serve(self, models, **more):
        server = ToolServer(models, **more)
        self.addCleanup(server.close)
        return server

    def run_tools(self, model, *more, code=0, out_dir="out", **server):
        self.server = self.serve({"my-model": model}, **server)
        got, out, err = self.call("--base-url", self.server.url, "--model", "my-model", "--out-dir", out_dir, *more, command="tools")
        self.assertEqual(got, code, out + err)
        return out if code != 2 else err

    def saved(self, folder="out"):
        return json.loads(Path(folder, tools.FILE).read_text(encoding="ascii"))


class QuestionTests(unittest.TestCase):
    def test_the_bundled_file(self):
        self.assertEqual(len(TASKS), 14)
        for task in TASKS.values():
            self.assertIsNone(tools.judge(task, {"choices": [{"message": good(task)[0]}]}), task["id"])
            for tool in task["tools"]:
                self.assertEqual(set(tool["function"]["parameters"]["required"]), set(tool["function"]["parameters"]["properties"]))
        self.assertGreaterEqual({len(task["tools"]) for task in TASKS.values()}, {1, 2, 4})

    def judge(self, name, message, finish="stop"):
        return tools.judge(TASKS[name], {"choices": [{"message": message, "finish_reason": finish}]})

    def test_harmless_differences_are_right(self):
        contact = '{ "address" : {"country": "portugal", "city": " LISBON "},\n "name": "Ana  Silva"}'
        for name, message in (
                ("weather", sent([("get_weather", {"city": " oslo "})])), ("contact", sent([("add_contact", contact)])),
                ("timer", sent([("set_timer", '{"minutes": 5.0}')])),
                ("heating", sent([("set_heating", '{"mode": "eco", "degrees": 21.50}')])),
                ("weather", {"tool_calls": [{"function": {"name": "get_weather", "arguments": {"city": "Oslo"}}}]}),
                ("weather", sent([("get_weather", {"city": "Oslo"})], "Let me look that up.")),
                ("weather", sent([("get_weather", {"city": "Oslo"})], "")),
                ("two-cities", sent([("get_weather", {"city": "Rome"}), ("get_weather", {"city": "Paris"})])),
                ("hello", {"content": "Hello! I can use get_weather if you name a city.", "tool_calls": []}),
                ("hello", {"content": "<think>No tool, not get_weather({\"city\": 1}).</think>Hello!", "tool_calls": None}),
                ("use-number", {"content": "It is **23.0\u00b0C** in Oslo."}), ("use-number", {"content": [{"type": "text", "text": "23"}]}),
                ("use-title", {"content": "\"THE SILVER\nKITE\""})):
            with self.subTest(name=name, message=message):
                self.assertIsNone(self.judge(name, message))

    def test_what_the_screen_calls_them(self):
        reply = {"choices": [{"message": WRONG["heating"]}]}
        self.assertEqual(tools.did(reply), 'set_heating {"degrees": 21.5, "mode": "eco"')
        self.assertEqual(tools.did({"choices": [{"message": good(TASKS["light-off"])[0]}]}), 'set_light(room="kitchen", on=false)')
        self.assertEqual(tools.problem_words({"problem": "wrong_value", "detail": "city"}), "wrong city")
        self.assertLessEqual(set(tools.DETAILS), set(tools.PROBLEMS))
        self.assertLessEqual(max(map(len, tools.PROBLEMS.values())), tools.PROBLEM)

    def test_every_problem(self):
        for name, message, finish, problem in (
                ("weather", {"content": "I cannot look that up."}, "stop", "no_call"),
                ("weather", {"content": None}, "stop", "no_call"),
                ("weather", {"content": "8" * 99}, "length", "cut_off"),
                ("weather", {"content": 'get_weather(city="Oslo")'}, "stop", "call_as_text"),
                ("weather", {"content": '```json\n{"name": "weather", "parameters": {}}\n```'}, "stop", "call_as_text"),
                ("weather", {"content": "<\uff5ctool\u2581calls\u2581begin\uff5c>get_weather"}, "stop", "call_as_text"),
                ("weather", sent([("get_weather", '{"city": "Oslo"')]), "stop", "broken_json"),
                ("weather", sent([("get_weather", '{"city": "Oslo"')]), "length", "cut_off"),
                ("weather", sent([("get_weather", '["Oslo"]')]), "stop", "broken_json"),
                ("weather", sent([("get_weather", "")]), "stop", "missing_field"),
                ("weather", sent([("get_weather", {"city": "Oslo", "day": "now"})]), "stop", "unknown_field"),
                ("weather", sent([("get_weather", {"city": "Bergen"})]), "stop", "wrong_value"),
                ("weather", sent([("get_weather", {"city": ["Oslo"]})]), "stop", "wrong_type"),
                ("weather", sent([("get_weather", {"city": "Oslo"})] * 2), "stop", "extra_call"),
                ("weather", {"tool_calls": [None]}, "stop", "wrong_function"),
                ("time", sent([("get_weather", {"city": "Tokyo"})]), "stop", "wrong_function"),
                ("timer", sent([("set_timer", {"minutes": "5"})]), "stop", "number_as_text"),
                ("timer", sent([("set_timer", {"minutes": True})]), "stop", "wrong_type"),
                ("heating", sent([("set_heating", {"degrees": 21.5, "mode": "ECO"})]), "stop", "wrong_value"),
                ("shopping", sent([("add_items", {"items": "milk, eggs, bread"})]), "stop", "wrong_type"),
                ("shopping", sent([("add_items", {"items": ["milk", "eggs"]})]), "stop", "wrong_value"),
                ("contact", sent([("add_contact", {"name": "Ana Silva", "address": {"city": "Lisbon"}})]), "stop", "missing_field"),
                ("light-off", sent([("set_light", {"room": "kitchen", "on": "false"})]), "stop", "wrong_type"),
                ("light-off", sent([("set_light", {"room": "kitchen", "on": 0})]), "stop", "wrong_type"),
                ("hello", sent([("get_weather", {"city": "Oslo"})]), "stop", "call_not_needed"),
                ("hello", {"content": " "}, "stop", "no_text"),
                ("two-cities", sent([("get_weather", {"city": "Paris"})]), "stop", "too_few_calls"),
                ("two-cities", sent([("get_weather", {"city": "Paris"}), ("get_weather", {"city": "Oslo"})]), "stop", "wrong_value"),
                ("use-number", {"content": "It is 230 degrees, or 23.5."}, "stop", "result_not_used"),
                ("next-step", sent([("find_customer", {"name": "Ana Silva"})]), "stop", "wrong_function")):
            with self.subTest(name=name, message=message):
                self.assertEqual(self.judge(name, message, finish)[0], problem)


class RunTests(ToolCase):
    def test_a_model_that_calls_tools(self):
        out = self.run_tools(good)
        self.assertTrue(out.startswith("my-model: 14 of 14 tool calls were right.\nThese are easy questions."), out)
        self.assertIn("--baseline out/tools.private.json", out)
        body = self.server.bodies[0]
        self.assertEqual((len(self.server.bodies), body["temperature"], body["seed"], body["stream"]), (14, 0, 42, False))
        self.assertEqual((body["tools"], body["messages"]), (TASKS["weather"]["tools"], TASKS["weather"]["messages"]))
        data = self.saved()
        self.assertEqual((data["right"], data["models_reported"], data["tasks_sha256"]), (14, ["my-model"], tools.Questions().sha256))
        self.assertEqual(data["rows"][0]["request"], body)
        if sys.platform != "win32":
            self.assertEqual(Path("out", tools.FILE).stat().st_mode & 0o77, 0)

    def test_calls_written_as_text(self):
        for number, form in enumerate(("<tool_call>%s</tool_call>", "%s")):
            out = self.run_tools(as_text(form), out_dir=str(number))
            self.assertIn("my-model: 4 of 14 tool calls were right.\n", out)
            self.assertIn("What is the weather in Oslo?", out)
            self.assertIn("  and 5 more\n\n10 calls were written as text. The chat template of this file or the tool\nparser", out)
            self.assertLessEqual(max(map(len, out.splitlines()[:14])), 79)

    def test_the_table_names_each_problem_once_before_it_repeats_one(self):
        wrong = {"weather": "nothing", "time": "nothing", "read-file": "nothing", "timer": "nothing", "heating": "nothing",
                 "light-off": None}
        out = self.run_tools(lambda task, _: (sent([("switch\x1b[2J", {})]) if wrong[task["id"]] is None else {"content": "No."}, "stop")
                             if task["id"] in wrong else good(task))
        self.assertIn("wrong function", out)
        self.assertNotIn("\x1b", out)
        self.assertIn("  and 1 more", out)

    def test_limits_and_files_for_ci(self):
        model = only("timer", ("set_timer", {"minutes": "5"}))
        out = self.run_tools(model, "--min-passed", 14, "--json", "r.json", "--junit", "r.xml", code=1)
        self.assertIn("13 of 14 tool calls were right. FLAGGED, at least 14 must be right.", out)
        self.assertIn("number sent as text", out)
        self.assertIn("OK, at least 13 must be right.", self.run_tools(model, "--min-passed", 13, out_dir="b"))
        data, case = json.loads(Path("r.json").read_text()), ET.parse("r.xml").getroot().find(".//failure")
        self.assertEqual((data["command"], data["exit_code"], data["targets"][0]["failures"][0]["codes"]), ("tools", 1, ["number_as_text"]))
        self.assertEqual(case.get("type"), "number_as_text")
        for name in ("r.json", "r.xml"):
            self.assertNotRegex(Path(name).read_text(), "Set a timer|set_timer|minutes")
        self.assertIn("from 1 to 14", self.run_tools(good, "--min-passed", 15, code=2, out_dir="c"))
        self.assertEqual(self.server.chats(), 0)

    def test_a_baseline(self):
        self.run_tools(only("cats", content=""), out_dir="old")
        ask = ("--baseline", "old/" + tools.FILE)
        out = self.run_tools(only("time", ("get_weather", {"city": "Tokyo"})), *ask, code=1)
        self.assertTrue(out.startswith("my-model: 13 of 14 tool calls were right, 13 in the baseline. FLAGGED, 1 that was right there is "
                                       "wrong now.\n\n  Question that passed before"), out)
        self.assertIn("OK, nothing that was right there is wrong now.", self.run_tools(only("cats", content=""), *ask, out_dir="b"))
        self.assertIn("1 was wrong in the baseline too", self.run_tools(lambda task, _: ({"content": ""}, "stop") if task["id"] in (
            "cats", "time") else good(task), *ask, code=1, out_dir="c"))
        for change, words in (({"schema": "x"}, "give the tools.private.json"), ({"tasks_sha256": "x"}, "other questions"),
                              ({"rows": []}, "not complete"), ({"rows": [dict(r, reply=None) for r in self.saved("old")["rows"]]}, "nothing to compare")):
            Path("bad.json").write_text(json.dumps(dict(self.saved("old"), **change)))
            self.assertIn(words, self.run_tools(good, "--baseline", "bad.json", code=2, out_dir="d"))
            self.assertEqual(self.server.chats(), 0)

    def test_own_tasks_show_only_their_ids(self):
        own = dict(TASKS["timer"], id="mine", expect={"calls": [{"name": "set_timer", "arguments": {"minutes": 7}}]})
        Path("own.jsonl").write_text(json.dumps(own) + "\n")
        out = self.run_tools(good, "--tasks", "own.jsonl")
        self.assertRegex(out, r"0 of 1 tool calls were right\.\n\n  Task  Problem\n  mine  wrong value\n")
        self.assertNotRegex(out, "timer|minutes")
        self.assertIn("minutes", self.run_tools(good, "--tasks", "own.jsonl", "--show-answers", out_dir="b"))
        for change, words in (({"id": "a b"}, "id takes"), ({"tools": [{"name": "x"}]}, "OpenAI format"), ({"messages": []}, "chat messages"),
                              ({"expect": {"calls": [{"name": "other", "arguments": {}}]}}, "expect takes"), ({"more": 1}, "the fields id")):
            Path("own.jsonl").write_text("\n" + json.dumps(dict(own, **change)) + "\n")
            self.assertRegex(self.run_tools(good, "--tasks", "own.jsonl", code=2, out_dir="c"), "--tasks: line 2: .*" + words)

    def test_show_answers(self):
        out = self.run_tools(only("weather", content="No.", finish="stop"), "--show-answers")
        self.assertIn("  weather: no call\n      question: 'What is the weather in Oslo?'\n      model:    'No.'\n", out)


class ServerTests(ToolCase):
    def test_a_server_that_refuses_tools(self):
        for number, (status, message, words) in enumerate((
                (400, "registry/m does not support tools", "has no place for tools"), (500, "tools param requires --jinja flag", "with --jinja"),
                (400, '"auto" tool choice requires --enable-auto-tool-choice', "Start vLLM"), (400, "secret text", "refused question 1 of 14 (HTTP 400)"),
                (500, "secret text", "answered none of the first 3 questions (HTTP 500)"))):
            err = self.run_tools(good, "--json", "%d.json" % number, code=2, refuse=(status, message))
            self.assertIn(words, err)
            self.assertNotIn("secret", err)
            self.assertFalse(Path("out").exists())
            self.assertEqual(json.loads(Path("%d.json" % number).read_text())["exit_code"], 2)

    def test_one_question_without_an_answer(self):
        out = self.run_tools(good, refuse=(500, "cannot parse"), for_ids=["timer"])
        self.assertIn("13 of 14", out)
        self.assertIn("(no answer)         no answer, HTTP 500", out)
        self.assertIsNone(self.saved()["rows"][3]["reply"])

    def test_the_key_goes_only_to_the_named_server(self):
        self.run_tools(good, "--key-env", "QC_TEST_KEY", key=KEY)
        self.no_key_in_files()
        self.assertIn("--key-env needs --base-url", self.call("--model", "m", "--key-env", "QC_TEST_KEY", command="tools")[2])
        self.assertIn("repeats the key", self.run_tools(only("cats", content=KEY), "--key-env", "QC_TEST_KEY", key=KEY, code=2, out_dir="b"))
        code, _, err = self.call("--base-url", "http://192.0.2.1/v1", "--model", "m", command="tools")
        self.assertEqual(code, 2)
        self.assertIn("quantcheck tools: no result. --base-url uses http to another machine", err)

    def test_the_server_search_of_quick(self):
        self.assertNotIn("--gguf", self.call("--model", "m", command="tools")[2])
        server = self.serve({"my-model": good})
        self.ports(server)
        code, out, err = self.call("--list", command="tools")
        self.assertEqual((code, out), (0, "%s\tmy-model\n" % server.url))
        self.assertIn("quantcheck tools: found a server", err)
        self.assertNotIn("quick", err)
        self.assertEqual(self.call("--model", "other", command="tools")[0], 2)
        code, out, _ = self.call("--model", "my-model", command="tools")
        self.assertEqual(code, 0)
        self.assertRegex(out, r"All answers: quantcheck-tools-\d{8}T\d{6}Z/tools\.private\.json\n")
        self.assertIn("quantcheck tools --list", doctor.NEEDS["tools"])

    def test_no_file_is_replaced(self):
        self.run_tools(good)
        before = Path("out", tools.FILE).read_bytes()
        self.assertIn("already holds a run", self.run_tools(good, code=2))
        self.assertIn("already exists", self.run_tools(good, "--json", "out/" + tools.FILE, code=2, out_dir="b"))
        self.assertEqual((Path("out", tools.FILE).read_bytes(), self.server.chats()), (before, 0))

    def test_a_stop_leaves_no_folder(self):
        with mock.patch.object(tools.endpoint.Server, "send", side_effect=KeyboardInterrupt):
            self.assertEqual(self.call("--base-url", "http://127.0.0.1:9/v1", "--model", "m", "--out-dir", "out", command="tools")[0], 130)
        self.assertFalse(Path("out").exists())


class GuideTests(ToolCase):
    def test_the_examples_are_what_the_command_prints(self):
        page = (ROOT / "docs/tools.md").read_text(encoding="utf-8")
        server = self.serve({"my-model": bad_build, "old-build": good, "new-build": new_build})
        self.ports(server)
        first, second = [part.split("```", 1)[0] for part in page.split("```text\n")[1:]]
        code, out, _ = self.call("--model", "my-model", command="tools")
        self.assertEqual((code, re.sub(r"\d{8}T\d{6}Z", "TIME", out)), (0, first))
        self.assertEqual(self.call("--model", "old-build", "--out-dir", "old", command="tools")[0], 0)
        code, out, _ = self.call("--model", "new-build", "--baseline", "old/" + tools.FILE, "--out-dir", "new", command="tools")
        self.assertEqual((code, out), (1, second))
        own = page.split("```json\n", 1)[1].split("```", 1)[0]
        Path("own.jsonl").write_text(own, encoding="utf-8")
        self.assertEqual(len(tools.Questions("own.jsonl").tasks), 1)

    def test_the_guide_is_short(self):
        text = re.sub(r"(?ms)^```.*?^```", "", (ROOT / "docs/tools.md").read_text(encoding="utf-8"))
        self.assertLessEqual(len(text.split()), 300)


if __name__ == "__main__":
    unittest.main()
