"""quantcheck tools against stand-in servers on this machine. No model, no download, no other address."""
import copy
import itertools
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
READ = ("read_file", {"name": "notes.txt"})
DELETE = {"name": "delete_file", "arguments": '{"name": "notes.txt"}'}
OLD_CALL = {"content": "23", "function_call": {"name": "get_weather", "arguments": '{"city": "Oslo"}'}}
IN_TEXT = ("weather", "time", "read-file", "shopping", "contact", "two-cities")


def one_id(message):
    for call in message["tool_calls"]:
        call["id"] = "c0"
    return message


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
    """"refuse" is (HTTP status, message) for every question, or for the tasks in "for_ids".

    "change" gets the id of the task and the whole reply, and can change the reply.
    """

    def __init__(self, models, refuse=None, for_ids=None, change=None, **more):
        super().__init__(models, **more)
        self.tasks = {task["messages"][-1]["content"]: (task, None) for task in TASKS.values()}
        self.refuse, self.for_ids, self.change = refuse, for_ids or list(TASKS), change

    def answer(self, request, body):
        if body and self.refuse and self.tasks[body["messages"][-1]["content"]][0]["id"] in self.for_ids:
            self.bodies.append(body)
            return request.reply(self.refuse[0], {"error": {"message": self.refuse[1]}})
        if body and self.change:
            name, send = self.tasks[body["messages"][-1]["content"]][0]["id"], request.reply

            def reply(code, data=None):
                self.change(name, data)
                send(code, data)
            request.reply = reply
        return super().answer(request, body)


def model_name(name, *ids):
    """The replies to these tasks, or to all of them, name this model."""
    return lambda task, reply: reply.update(model=name) if not ids or task in ids else None


def with_fields(place, *ids, **fields):
    """The replies to these tasks have these fields too, in the reply itself, its "choice" or its "message"."""
    def change(task, reply):
        choice = reply["choices"][0]
        if task in ids:
            {"reply": reply, "choice": choice, "message": choice["message"]}[place].update(fields)
    return change


def numbered(task, reply):
    """Each reply has an id of its own, but a second run gets the same ones, as from a cache."""
    reply.update(id="chatcmpl-" + task, created=1)


def ends(finish, *ids):
    """These replies are right and have this finish reason."""
    return lambda task, reply: reply["choices"][0].update(finish_reason=finish) if task in ids else None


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
            message, finish = good(task)
            self.assertIsNone(tools.judge(task, {"choices": [{"message": message, "finish_reason": finish}]}), task["id"])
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
                ("use-title", {"content": "\"THE SILVER\nKITE\""}),
                ("weather", dict(good(TASKS["weather"])[0], function_call=None)),
                ("read-file", dict(sent([READ]), function_call=dict(DELETE, name="read_file"))),
                ("read-file", sent([READ], '<tool_call>{"name": "read_file", "arguments": {"name": "notes.txt"}}</tool_call>')),
                ("read-file", sent([READ], "I use read_file(name) and not delete_file. {\"name\": \"notes.txt\"}</tool_call>")),
                ("hello", {"content": "Hello!", "function_call": {"name": "", "arguments": ""}})):
            with self.subTest(name=name, message=message):
                self.assertIsNone(self.judge(name, message))

    def test_malformed_call_metadata_cannot_pass(self):
        for field, value in (("id", 7), ("id", ""), ("id", " "), ("id", None), ("type", "other")):
            message = good(TASKS["timer"])[0]
            message["tool_calls"][0][field] = value
            self.assertEqual(self.judge("timer", message), ("invalid_call", None))
        self.assertEqual(self.judge("hello", {"content": "Hello", "tool_calls": {}}), ("invalid_call", None))
        self.assertEqual(self.judge("hello", {"content": "Hello", "function_call": "foo"}), ("invalid_call", None))
        for value in ("NaN", "Infinity", "1e309"):
            self.assertEqual(tools.arguments_of('{"x":%s}' % value), (None, ("broken_json", None)))

    def test_numeric_parts_of_another_value_do_not_count(self):
        for number in ("-.23", "23.5", "1e23", "1E+23", "1e-23", "23e4", "23.0e-3"):
            self.assertFalse(tools.holds("It is " + number, "23"), number)
        self.assertTrue(tools.holds("It is \u221223.500 degrees.", "-23.5"))
        self.assertTrue(tools.holds("It is 23 degrees.", "23.00"))

    def test_what_the_screen_calls_them(self):
        reply = {"choices": [{"message": WRONG["heating"]}]}
        self.assertEqual(tools.did(reply), 'set_heating {"degrees": 21.5, "mode": "eco"')
        self.assertEqual(tools.did({"choices": [{"message": good(TASKS["light-off"])[0]}]}), 'set_light(room="kitchen", on=false)')
        self.assertEqual(tools.did({"choices": [{"message": OLD_CALL}]}), 'function_call get_weather(city="Oslo")')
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
                ("next-step", sent([("find_customer", {"name": "Ana Silva"})]), "stop", "wrong_function"),
                ("weather", sent([("get_weather", '{"city": "Paris", "city": "Oslo"}')]), "stop", "repeated_field"),
                ("contact", sent([("add_contact", '{"name": "Ana Silva", "address": {"city": "Porto", "city": "Lisbon", '
                                                  '"country": "Portugal"}}')]), "stop", "repeated_field"),
                ("two-cities", one_id(good(TASKS["two-cities"])[0]), "tool_calls", "repeated_id"),
                ("hello", OLD_CALL, "function_call", "call_not_needed"), ("use-number", OLD_CALL, "stop", "call_not_needed"),
                ("hello", {"content": "Hello!", "tool_calls": sent([("get_weather", {})])["tool_calls"][0]}, "stop", "call_not_needed"),
                ("read-file", dict(sent([READ]), function_call=DELETE), "tool_calls", "extra_call"),
                ("read-file", sent([READ], "<tool_call>%s</tool_call>" % json.dumps(DELETE)), "tool_calls", "extra_call"),
                ("read-file", sent([READ], json.dumps({"type": "function", "function": DELETE})), "tool_calls", "extra_call"),
                ("read-file", sent([READ], "<function=delete_file><parameter=name>notes.txt"), "tool_calls", "extra_call"),
                ("read-file", sent([READ], '{"name": "read_file", "arguments": {"name": "all.txt"}}'), "tool_calls", "extra_call"),
                ("hello", {"content": "Hello!", "tool_calls": []}, "tool_calls", "lost_call"),
                ("use-number", {"content": "23", "refusal": "I cannot help."}, "stop", "refused"),
                ("weather", OLD_CALL, "function_call", "no_call")):
            with self.subTest(name=name, message=message):
                self.assertEqual(self.judge(name, message, finish)[0], problem)

    def test_a_right_answer_that_did_not_end_normally(self):
        for name in ("weather", "two-cities", "hello", "use-number"):
            for finish, problem in (("length", "cut_off"), ("max_tokens", "cut_off"), ("content_filter", "filtered"),
                                    (None, "no_finish_reason"), ("stop", None), ("tool_calls", None), ("function_call", None)):
                with self.subTest(name=name, finish=finish):
                    if name in ("hello", "use-number") and finish in ("tool_calls", "function_call"):
                        problem = "lost_call"  # there is no call in this reply
                    self.assertEqual(self.judge(name, good(TASKS[name])[0], finish), problem and (problem, None))

    def test_the_sign_of_a_number(self):
        for wanted, right, wrong in (
                ("23", ("It is +23 \u00b0C.", "between 20-23 degrees", "20\u201323", "20\u00b0C-23\u00b0C", "20%-23%", "20 - 23", "Read on 2026-12-23.",
                        "Dec-23", "It is warm--23 degrees.", "- 23 degrees", "Not -23 but 23.", "20\u201123", "Dec\u201023", "20 \u2212 23",
                        "20 \u00b0C \u2212 23 \u00b0C", "20\u2103-23\u2103", "20\u5ea6-23\u5ea6", "\u73fe\u572823\u2103", "\u05db-23",
                        "\u0e52\u0e50-23"),
                 ("-23", "It is -23 \u00b0C.", "It is \u221223 \u00b0C.", "It is \u201323 \u00b0C.", "**-23**", "(-23)", "Oslo:-23.0", "-23.5 or 230",
                  "It is \u201123.", "It is \u201023.", "It is \u207b23.", "It is \u2212 23.", "It is \u2212\u202f23.", "_-23 \u00b0C_",
                  "\u5965\u65af\u9646\u73b0\u5728\u662f-23\u2103\u3002", "\u30aa\u30b9\u30ed\u306f\u73fe\u5728\uff0d23\u2103\u3067\u3059")),
                ("-5", ("-5", "It is \u22125 \u00b0C.", "**-5.0**", "10,-5", "from -9 to -5", "It is \u20115.", "It is \u2212 5.", "_-5_",
                        "\u6c14\u6e29\u662f-5\u2103\u3002", "\u6c17\u6e29\u306f-5\u2103\u3067\u3059", "\u0e04\u0e37\u0e2d-5"),
                 ("5", "0-5", "-50", "-5.5", "2026-10-5", "T-5", "0\u5ea6-5\u5ea6", "0 \u2212 5")),
                ("\u22125", ("It is -5.",), ("It is 5.",)), ("Silver Kite", ("It is called -Silver Kite-.",), ())):
            task = dict(TASKS["use-number"], expect={"text": wanted})
            for texts, problem in ((right, None), (wrong, ("result_not_used", None))):
                for text in texts:
                    with self.subTest(wanted=wanted, text=text):
                        self.assertEqual(tools.judge(task, {"choices": [{"message": {"content": text}, "finish_reason": "stop"}]}), problem)

    def test_a_number_in_the_thinking_is_no_answer(self):
        for block in ("<think>23</think>", "<think>\n\n</think>\n\n<think>23</think>", "<think></think>[THINK]23[/THINK]",
                      "<thinking>23</thinking>", "<think></think>\n<thinking>23</thinking>", "23</think>"):
            for answer, problem in (("It is 30.", ("result_not_used", None)), ("", ("no_text", None)), ("It is 23.", None),
                                    ("It is 23, not <think>30</think>.", None)):
                with self.subTest(block=block, answer=answer):
                    self.assertEqual(self.judge("use-number", {"content": block + answer}), problem)
        for text in ("<think></think><think>23", "<thinking>23"):
            self.assertEqual(self.judge("use-number", {"content": text}), ("no_text", None))
        self.assertIsNone(self.judge("use-number", {"content": "<think></think>It is 23.</think>"}))

    def test_exact_requires_one_nonempty_string(self):
        for wanted in ("", " \n", False, None, 23, [], {}, ["hello"]):
            with self.subTest(value=wanted):
                self.assertIn("exact", tools.wrong_task(dict(TASKS["hello"], expect={"exact": wanted})))
        for extra in ({"text": "Which city?"}, {"calls": []}, {"calls": [{"name": "get_weather", "arguments": {}}]}):
            self.assertIn("exact", tools.wrong_task(dict(TASKS["hello"], expect=dict(extra, exact="Which city?"))))
        self.assertIsNone(tools.wrong_task(dict(TASKS["hello"], expect={"exact": "Which city?"})))

    def test_exact_checks_the_visible_reply_without_a_call(self):
        phrase = "Which city?"
        task = dict(TASKS["hello"], expect={"exact": "  " + phrase + "\n"})
        for text, code in (
                (" \nWhich city?\t", None), ("<think>why?</think>\nWhich city?", None),
                ([{"type": "text", "text": "Which "}, {"type": "text", "text": "city?"}], None),
                (phrase + " Oslo is sunny.", "text_mismatch"), ("OK. " + phrase, "text_mismatch"),
                ("which city?", "text_mismatch"), ("Which  city?", "text_mismatch"), ("Which city", "text_mismatch"),
                ("<think>Which city?</think>", "no_text"), (None, "no_text"), ("  ", "no_text"),
                ('get_weather({"city":"Oslo"})', "call_as_text")):
            with self.subTest(text=text):
                reply = {"choices": [{"message": {"content": text}, "finish_reason": "stop"}]}
                self.assertEqual(tools.judge(task, reply), (code, None) if code else None)
        answer = {"content": phrase}
        for message, finish, problem in (
                (sent([("get_weather", {"city": "Oslo"})], phrase), "stop", "call_not_needed"),
                (dict(OLD_CALL, content=phrase), "function_call", "call_not_needed"),
                (dict(answer, refusal="refused"), "stop", "refused"), (answer, "length", "cut_off"),
                (answer, "content_filter", "filtered"), (answer, None, "no_finish_reason"), (answer, "tool_calls", "lost_call")):
            reply = {"choices": [{"message": message, "finish_reason": finish}]}
            self.assertEqual(tools.judge(task, reply), (problem, None))

    def test_exact_keeps_case_spacing_and_unicode_distinctions(self):
        task = dict(TASKS["hello"], expect={"exact": "Café  東京\n23"})
        for text in ("Cafe\u0301  東京\n23", "Café  東京\n23.0", "Café  東京 23", "CAFÉ  東京\n23", "\tCafé  東京\n23 "):
            with self.subTest(text=text):
                reply = {"choices": [{"message": {"content": text}, "finish_reason": "stop"}]}
                self.assertIsNone(tools.judge(dict(task, expect={"text": "東京"}), reply))
                self.assertEqual(tools.judge(task, reply) is None, text.strip() == task["expect"]["exact"])

    def test_the_order_of_calls_never_counts(self):
        def judge(expected, got):
            task = dict(TASKS["two-cities"], expect={"calls": [{"name": "get_weather", "arguments": a} for a in expected]})
            return tools.judge(task, {"choices": [{"message": sent([("get_weather", g) for g in got]), "finish_reason": "stop"}]})

        paris, rome, oslo = ({"city": city} for city in ("Paris", "Rome", "Oslo"))
        for expected, got, problem in (([{}, paris], [paris, rome], None), ([{}, {}, paris], [paris, rome, oslo], None),
                                       ([{}, paris, rome], [paris, rome, oslo], None), ([paris, paris], [paris, paris], None),
                                       ([{}, paris], [oslo, rome], "wrong_value"), ([{}, paris], [paris], "too_few_calls"),
                                       ([{}, paris], [paris, rome, oslo], "extra_call"), ([paris, paris], [paris, rome], "wrong_value")):
            for one in itertools.permutations(expected):
                for other in itertools.permutations(got):
                    with self.subTest(expected=one, got=other):
                        self.assertEqual((judge(one, other) or (None,))[0], problem)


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

    def test_exact_reported_name_is_optional_and_fails_closed(self):
        self.run_tools(good, "--reported-model", "build-42", change=model_name("build-42"))
        for i, actual in enumerate((None, "another-build")):
            folder = "bad%d" % i
            err = self.run_tools(good, "--reported-model", "my-model", "--json", folder + ".json",
                                 "--junit", folder + ".xml", code=2, out_dir=folder, change=model_name(actual, "time"))
            self.assertIn("does not match --reported-model", err)
            self.assertEqual(self.server.chats(), 2)
            self.assertFalse(Path(folder).exists())
            self.assertIsNone(json.loads(Path(folder + ".json").read_text())["targets"][0]["passed"])
            self.assertNotIn("another-build", err + Path(folder + ".json").read_text() + Path(folder + ".xml").read_text())
        self.assertIn("nonempty", self.run_tools(good, "--reported-model", " ", code=2))
        self.assertEqual(self.server.chats(), 0)
        self.assertIn("key is part", self.run_tools(good, "--reported-model", KEY, "--key-env", "QC_TEST_KEY",
                                                    key=KEY, code=2, out_dir="secret"))
        self.assertEqual(self.server.chats(), 0)
        self.no_key_in_files()

    def test_ambiguous_or_malformed_replies_cannot_be_scored(self):
        for change in (lambda _, r: r["choices"].append(r["choices"][0]), with_fields("message", "weather", role="user"),
                       model_name(" "), model_name(42), with_fields("reply", "weather", system_fingerprint=[])):
            err = self.run_tools(good, code=2, change=change)
            self.assertIn("question 1", err)
            self.assertEqual(self.server.chats(), 1)
            self.assertFalse(Path("out").exists())

    def test_baseline_metadata_must_match_its_replies(self):
        self.run_tools(good, out_dir="old")
        data = self.saved("old")
        data["models_reported"] = ["other-build"]
        Path("bad.json").write_text(json.dumps(data))
        err = self.run_tools(good, "--baseline", "bad.json", code=2)
        self.assertIn("disagree", err)
        self.assertEqual(self.server.chats(), 0)

    def test_replies_that_name_two_models(self):
        err = self.run_tools(good, "--min-passed", 14, "--json", "r.json", code=2, change=model_name("/home/ana/other-model", "time"))
        self.assertIn("quantcheck tools: no result. the replies name more than one model: 'my-model', then '/home/ana/other-model' at "
                      "question 2 of 14.", err)
        self.assertFalse(Path("out").exists())
        data = json.loads(Path("r.json").read_text())
        self.assertEqual((data["exit_code"], data["targets"][0]["state"], data["targets"][0]["model"]), (2, "no_answer", None))
        self.assertIn("my-model, then other-model at question 2", data["targets"][0]["reason"])

    def test_replies_from_two_servers(self):
        ids = list(TASKS)
        for number, build in enumerate(("b4000", None)):
            def change(task, reply, build=build):
                reply.update(system_fingerprint="b9000" if ids.index(task) < 7 else build)
            err = self.run_tools(good, "--min-passed", 14, "--json", "%d.json" % number, code=2, change=change)
            words = "the system fingerprint in the replies changed from 'b9000' to %s at question 8 of 14." % ascii(build)
            self.assertIn(words, err)
            self.assertIn(words, json.loads(Path("%d.json" % number).read_text())["targets"][0]["reason"])
        self.run_tools(good, "--min-passed", 14, change=lambda task, reply: reply.update(system_fingerprint="b9000"))

    def test_replies_without_a_model_name(self):
        out = self.run_tools(good, "--min-passed", 14, "--json", "r.json", change=model_name(None, "time", "cats"))
        self.assertIn("OK, at least 14 must be right.\n2 of 14 replies name no model.\n", out)
        target = json.loads(Path("r.json").read_text())["targets"][0]
        self.assertEqual((target["model"], target["replies_without_model"]), ("my-model", 2))
        self.assertNotIn("name no model", self.run_tools(good, out_dir="b"))
        self.assertNotIn("name no model", self.run_tools(good, out_dir="c", change=model_name(None)))

    def test_a_right_answer_in_a_reply_that_failed(self):
        for number, (place, fields, words) in enumerate((
                ("reply", {"error": {"message": "upstream failed"}}, "error in the reply"), ("choice", {"error": {"code": 502}}, "error in the reply"),
                ("message", {"refusal": "I cannot help."}, "refused to answer"), ("reply", {"status": "incomplete"}, "answer not complete"),
                ("reply", {"incomplete_details": {"reason": "max_output_tokens"}}, "answer not complete"))):
            for name in ("time", "use-number"):
                out = self.run_tools(good, "--min-passed", 14, code=1, out_dir="%s%d" % (name, number), change=with_fields(place, name, **fields))
                self.assertIn("13 of 14 tool calls were right. FLAGGED", out)
                self.assertIn(words + "\n", out)
        for number, (place, fields) in enumerate((("reply", {"error": None, "status": "completed", "incomplete_details": None}),
                                                  ("message", {"refusal": None}), ("reply", {"status": 200}))):
            self.run_tools(good, "--min-passed", 14, out_dir="ok%d" % number, change=with_fields(place, *TASKS, **fields))

    def test_a_second_call_in_the_text(self):
        out = self.run_tools(only("read-file", READ, content="<tool_call>%s</tool_call>" % json.dumps(DELETE)), "--min-passed", 14, "--json",
                             "r.json", code=1)
        self.assertIn('read_file(name="not...  extra call in the text\n', out)
        self.assertEqual(json.loads(Path("r.json").read_text())["targets"][0]["failures"][0]["codes"], ["extra_call"])

    def test_one_other_name_in_all_replies(self):
        out = self.run_tools(good, "--min-passed", 14, "--json", "r.json", change=model_name("team/real-model"))
        self.assertIn("OK, at least 14 must be right.\nAsked for model 'my-model', the replies name 'team/real-model'.\n", out)
        target = json.loads(Path("r.json").read_text())["targets"][0]
        self.assertEqual((target["requested_model"], target["model"]), ("my-model", "team/real-model"))
        self.assertEqual(self.saved()["models_reported"], ["team/real-model"])
        self.assertNotIn("Asked for", self.run_tools(good, "--json", "b.json", out_dir="b", change=model_name(None)))
        self.assertIsNone(json.loads(Path("b.json").read_text())["targets"][0]["model"])

    def test_right_calls_that_did_not_end_normally(self):
        for number, (finish, words) in enumerate((("length", "cut off"), ("content_filter", "stopped by a filter"), (None, "no finish reason"))):
            out = self.run_tools(good, "--min-passed", 14, code=1, out_dir=str(number), change=ends(finish, "time"))
            self.assertIn("13 of 14 tool calls were right. FLAGGED", out)
            self.assertIn('  What time is it in Tokyo?  get_time(city="Tokyo")  %s\n' % words, out)
        self.assertIn("1 answer was cut off at 1024 tokens.", self.run_tools(good, out_dir="b", change=ends("length", "time")))
        err = self.run_tools(good, "--min-passed", 14, code=2, out_dir="c", change=ends("abort", "time"))
        self.assertIn("the reply to question 2 of 14 has the finish reason 'abort', which this command does not know.", err)
        self.assertFalse(Path("c").exists())

    def test_a_baseline_that_cannot_be_used(self):
        self.run_tools(good, out_dir="old")
        for change, words in ((model_name("other-model"), "--baseline: the replies name more than one model: my-model, then other-model at "
                               "question 2."), (ends("abort", "time"), "--baseline: the reply to question 2 has the finish reason 'abort'"),
                              (with_fields("reply", "time", system_fingerprint="b1"), "--baseline: the system fingerprint in the replies changed")):
            data = copy.deepcopy(self.saved("old"))
            change("time", data["rows"][1]["reply"])
            Path("bad.json").write_text(json.dumps(data))
            self.assertIn(words, self.run_tools(good, "--baseline", "bad.json", code=2, out_dir="b"))
            self.assertEqual(self.server.chats(), 0)

    def test_a_cache_that_sends_the_replies_of_the_baseline(self):
        ask = ("--baseline", "old/" + tools.FILE)
        self.run_tools(good, out_dir="old", change=numbered)
        err = self.run_tools(good, *ask, "--json", "r.json", code=2, out_dir="a", change=numbered)
        self.assertIn("no result. all answers are byte for byte those behind the baseline, with the same reply ids", err)
        self.assertIn("With --baseline this run would test nothing.", json.loads(Path("r.json").read_text())["targets"][0]["reason"])
        self.assertFalse(Path("a").exists())
        again = itertools.count()
        self.run_tools(good, *ask, out_dir="b", change=lambda task, reply: reply.update(id="new-%d" % next(again), created=1))
        self.run_tools(only("time", content=""), *ask, code=1, out_dir="c", change=numbered)
        self.run_tools(good, out_dir="old2")  # one id for all replies shows nothing
        self.run_tools(good, "--baseline", "old2/" + tools.FILE, out_dir="d")

    def test_a_baseline_from_the_same_model_under_another_name(self):
        def run(model, out, name, *more):
            server = self.serve({"old-build": good, "new-build": good}, change=model_name(name) if name else None)
            return self.call("--base-url", server.url, "--model", model, "--out-dir", out, *more, command="tools")
        self.assertEqual(run("old-build", "old", "/home/ana/old.gguf")[0], 0)
        ask = ("--baseline", "old/" + tools.FILE, "--json")
        code, _, err = run("new-build", "a", "/home/ana/old.gguf", *ask, "a.json")
        self.assertEqual(code, 2)
        self.assertIn("the baseline asked for model 'old-build' and this run for 'new-build', but the replies of both name "
                      "'/home/ana/old.gguf'.", err)
        reason = json.loads(Path("a.json").read_text())["targets"][0]["reason"]
        self.assertIn("the replies of both name old.gguf.", reason)
        self.assertNotIn("ana", reason)
        self.assertEqual(run("old-build", "b", "/home/ana/old.gguf", *ask, "b.json")[0], 0)  # the file behind one name can be a new one
        self.assertEqual(run("new-build", "c", "/home/ana/new.gguf", *ask, "c.json")[0], 0)
        self.assertEqual(run("new-build", "d", None, *ask, "d.json")[0], 0)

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


class CustomReplyTests(ToolCase):
    def tasks(self, *tasks):
        Path("custom.jsonl").write_text("".join(json.dumps(t) + "\n" for t in tasks), encoding="utf-8")
        return "--tasks", "custom.jsonl"

    def test_exact_and_contains_disagree_on_an_added_claim(self):
        phrase = "Which city?"
        args = self.tasks(dict(TASKS["hello"], expect={"exact": phrase}), dict(TASKS["cats"], expect={"text": phrase}),
                          TASKS["weather"], TASKS["timer"])

        def changed(task, _):
            if task["id"] in ("hello", "cats"):
                return {"content": phrase + " Oslo is sunny."}, "stop"
            return good(task)

        out = self.run_tools(changed, *args, "--min-passed", 4, "--json", "r.json", "--junit", "r.xml", code=1)
        self.assertIn("my-model: 3 of 4 tasks passed. FLAGGED", out)
        self.assertIn("exact wording differs", out)
        self.assertNotIn(phrase, out)
        target, = json.loads(Path("r.json").read_text())["targets"]
        self.assertEqual((target["passed"], target["failures"][0]["codes"]), (3, ["text_mismatch"]))
        self.assertEqual(ET.parse("r.xml").getroot().find(".//failure").get("type"), "text_mismatch")
        for name in ("r.json", "r.xml"):
            self.assertNotRegex(Path(name).read_text(), "Which city|sunny|Say hello")
        self.assertTrue(all("expect" not in request for request in self.server.bodies))
        self.assertEqual([row["right"] for row in self.saved()["rows"]], [False, True, True, True])

    def test_exact_is_rechecked_in_a_baseline(self):
        args = self.tasks(dict(TASKS["hello"], expect={"exact": "Which city?"}))
        prior = self.run_tools(only("hello", content="Which city?", finish="stop"), *args, out_dir="old")
        self.assertIn("1 of 1 task passed.", prior)
        record = self.saved("old")
        record["rows"][0]["right"] = False
        Path("old.json").write_text(json.dumps(record))
        wrong = only("hello", content="Which city? Oslo is sunny.", finish="stop")
        out = self.run_tools(wrong, *args, "--baseline", "old.json", "--json", "r.json", "--show-answers", code=1)
        self.assertIn("0 of 1 task passed, 1 in the baseline. FLAGGED", out)
        self.assertIn("hello: exact wording differs", out)
        self.assertIn("Oslo is sunny.", out)
        self.assertEqual(json.loads(Path("r.json").read_text())["targets"][0]["newly_failed"], 1)
        err = self.run_tools(good, *args, "--baseline", "out/" + tools.FILE, code=2, out_dir="bad")
        self.assertIn("no task passed", err)
        self.assertEqual(self.server.chats(), 0)

    def test_missing_phrase_without_a_tool_result_keeps_its_code(self):
        args = self.tasks(dict(TASKS["hello"], expect={"text": "Which city?"}), TASKS["cats"])
        for extra, name in (([], "brief"), (["--show-answers"], "full")):
            out = self.run_tools(good, *args, *extra, out_dir=name)
            self.assertIn("1 of 2 tasks passed", out)
            self.assertIn("required text missing", out)
            self.assertNotIn("tool result not used", out)
            self.assertEqual(self.saved(name)["rows"][0]["problem"], "result_not_used")
        out = self.run_tools(only("use-number", content="I am unsure.", finish="stop"), out_dir="bundled")
        self.assertIn("tool result not used", out)

    def test_no_call_can_still_give_an_unrelated_reply(self):
        args = self.tasks(TASKS["hello"])
        out = self.run_tools(only("hello", content="Unrelated.", finish="stop"), *args)
        self.assertIn("1 of 1 task passed.", out)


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
        self.assertLessEqual(len(text.split()), 360)


if __name__ == "__main__":
    unittest.main()
