"""Does a model on a running server still call tools properly? 14 easy questions with tools, one short screen of output.

The questions are in tool_tasks.jsonl. The checks are in judge() and nowhere else.
"""
import contextlib
import datetime
import json
import math
import os
from pathlib import Path
import re
import shlex
import sys
import textwrap
import time
import types
from urllib.error import HTTPError

from llm_quantcheck import __version__, card, cli, endpoint, ollama_context, outcome, quick, short, signs, tool_schema
from llm_quantcheck.cli import note
from llm_quantcheck.outcome import Stop

DATA = cli.PACKAGE / "tool_tasks.jsonl"
FILE, SCHEMA = "tools.private.json", "quantcheck.tools.v1"
NOTICE = ("Private: it holds every question and every reply. The names of the models are what the server said. The model file was "
          "not seen.")
GUIDE = "https://github.com/aditi-p31/quantcheck/blob/main/docs/tools.md"
SEED, MAX_TOKENS = 42, 1024  # enough for a model that thinks before a call, and an end for one that repeats itself
ROWS, QUESTION, DID, PROBLEM = 5, 28, 22, 23  # rows and columns of the table
NO_ANSWER = (400, 422, 500)  # the server could not answer this one question. Any other HTTP error ends the run
GIVE_UP = 3  # so many of them before the first answer end the run too
ID = re.compile("[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
PROBLEMS = {
    **tool_schema.PROBLEMS,
    "invalid_call": "invalid tool call",
    "call_as_text": "wrote the call as text", "no_call": "no call", "cut_off": "cut off", "no_text": "no text",
    "wrong_function": "wrong function", "broken_json": "broken JSON arguments", "missing_field": "a field is missing",
    "unknown_field": "unknown field", "wrong_type": "wrong type", "number_as_text": "number sent as text",
    "wrong_value": "wrong value", "too_few_calls": "too few calls", "extra_call": "extra call",
    "call_not_needed": "call not needed", "result_not_used": "tool result not used", "server_error": "no answer",
    "text_mismatch": "exact wording differs",
    "filtered": "stopped by a filter", "no_finish_reason": "no finish reason", "repeated_field": "a field is there twice",
    "repeated_id": "one id for two calls", "failed_reply": "error in the reply", "refused": "refused to answer",
    "incomplete": "answer not complete", "lost_call": "the call is missing"}
# The same with the name of the field or a number.
DETAILS = {"missing_field": "%s is missing", "unknown_field": "unknown field: %s", "wrong_type": "wrong type: %s",
           "wrong_value": "wrong %s", "too_few_calls": "only %s calls", "server_error": "no answer, HTTP %s",
           "repeated_field": "%s is there twice", "extra_call": "extra call in the %s"}
# How an answer can end. Only the normal ends can be right. Another finish reason than these gives no result.
CALLED = ("tool_calls", "function_call")
NORMAL = ("stop", *CALLED)
ENDS = {"length": "cut_off", "max_tokens": "cut_off", "content_filter": "filtered", None: "no_finish_reason"}
COMPLETE = ("none", "200", "completed", "succeeded", "success", "ok")  # the status of a whole reply, as in the text screen
# A thinking block in a form that signs.py does not have.
THINKING = re.compile(r"(?s)\s*<thinking>.*?(?:</thinking>|\Z)")
# A call that the server left in the text: a marker of a chat format, or JSON with a name and arguments.
MARKS = re.compile(r"<\|?/?tool_?calls?|<function[=_]|<\|python_tag\|>|\[TOOL_CALLS\]|functools\[|<\uff5ctool|to=functions\.", re.I)
JSON_CALL = re.compile(r"(?s)(?=.*\"(?:name|function)\"\s*:)(?=.*\"(?:arguments|parameters)\"\s*:)")
# What servers say if they cannot take tools at all, and what helps.
NO_TOOLS = (("--jinja", "Start llama-server with --jinja."),
            ("enable-auto-tool-choice", "Start vLLM with --enable-auto-tool-choice and the --tool-call-parser of this model."),
            ("does not support tools", "The chat template of this model has no place for tools."))


# ---------------------------------------------------------------- the questions

def wrong_task(task):
    """Why a line of a task file cannot be used, or None."""
    if set(task) != {"id", "messages", "tools", "expect"}:
        return "a task has the fields id, messages, tools and expect"
    if not (isinstance(task["id"], str) and ID.fullmatch(task["id"])):
        return "id takes 1 to 64 letters, digits, dots, hyphens and underscores"
    messages, expect = task["messages"], task["expect"]
    if not (isinstance(messages, list) and messages and all(isinstance(m, dict) and isinstance(m.get("role"), str) for m in messages)):
        return "messages takes a list of chat messages"
    try:
        known = [t["function"]["name"] for t in task["tools"] if isinstance(t["function"].get("parameters", {}), dict)]
        if not known or len(known) != len(task["tools"]) or not all(isinstance(name, str) and name for name in known):
            raise ValueError
    except (KeyError, TypeError, AttributeError, ValueError):
        return "tools takes a list of functions in the OpenAI format"
    for key in ("text", "exact"):
        if isinstance(expect, dict) and set(expect) == {key} and isinstance(expect[key], str) and expect[key].strip():
            return None
    if isinstance(expect, dict) and set(expect) == {"calls"} and isinstance(expect["calls"], list) and all(
            isinstance(c, dict) and set(c) == {"name", "arguments"} and c["name"] in known and isinstance(c["arguments"], dict)
            for c in expect["calls"]):
        return None
    return 'expect takes {"calls": [{"name": ..., "arguments": {...}}]} with names from tools, {"text": "..."} or {"exact": "..."}'


class Questions:
    """The bundled questions or an own file. It has the names that outcome.results() reads."""

    def __init__(self, path=None, validate_schema=False):
        data = card.read(str(path or DATA), "--tasks")
        self.pack, self.version = (None, None) if path else ("tools", 1)
        self.sha256, self.tasks = card.sha256(data), []
        for number, line in enumerate(card.decode(data, "--tasks").split("\n"), 1):
            if not line.strip():
                continue
            try:
                task = card.parse(line)
                problem = wrong_task(task)
            except card.Refused as exc:
                problem = str(exc)
            if not problem and task["id"] in [t["id"] for t in self.tasks]:
                problem = "this id is there twice"
            if problem:
                raise Stop("--tasks: line %d: %s. Guide: %s" % (number, problem, GUIDE))
            self.tasks.append(task)
        if not self.tasks:
            raise Stop("--tasks: there is no task in this file. Guide: %s" % GUIDE)
        self.count_tasks = not self.pack and any(not task["expect"].get("calls") for task in self.tasks)
        self.validators = tool_schema.compile_tasks(self.tasks) if validate_schema else {}

    def name(self, number):
        return self.tasks[number]["id"]

    def asked(self, name):
        """The question in this task. It is the last message of the user."""
        messages = next(task["messages"] for task in self.tasks if task["id"] == name)
        found = [text_of(m.get("content")) for m in messages if m["role"] == "user"] or [""]
        return ("After a tool result: " if messages[-1]["role"] == "tool" else "") + found[-1]


def text_of(content):
    """The text of a message. It can also be null or a list of parts."""
    if isinstance(content, list):
        content = "".join(p["text"] for p in content if isinstance(p, dict) and isinstance(p.get("text"), str))
    return content if isinstance(content, str) else ""


# ---------------------------------------------------------------- the checks

def calls_of(message):
    """The name and the arguments of each call, as the server sent them."""
    calls = message.get("tool_calls")
    found = [c.get("function") if isinstance(c, dict) else None for c in calls] if isinstance(calls, list) else []
    return [(f.get("name"), f.get("arguments")) if isinstance(f, dict) else (None, None) for f in found]


def old_call(message):
    """The call in function_call, the field before tool_calls, or None. Some servers send this field empty."""
    call = message.get("function_call")
    return call if isinstance(call, dict) and any(call.values()) else None


class Twice(ValueError):
    """A key that one JSON object has twice. Which of the two values counts is up to the reader."""


def once(pairs):
    names = [name for name, _ in pairs]
    for place, name in enumerate(names):
        if name in names[:place]:
            raise Twice(name)
    return dict(pairs)


def arguments_of(value):
    """(object, None) or (None, problem). The API has a JSON text there, but some servers send the object itself."""
    if value is None or isinstance(value, str) and not value.strip():
        return {}, None
    try:
        if isinstance(value, str):
            value = json.loads(value, object_pairs_hook=once)
        json.dumps(value, allow_nan=False)  # Reject overflows even for servers returning an object.
    except Twice as exc:
        return None, ("repeated_field", str(exc))
    except (TypeError, ValueError, RecursionError):
        value = None
    return (value, None) if isinstance(value, dict) else (None, ("broken_json", None))


def compare(expected, got, schema, field=None, compiled=None):
    """None if the value is right, else (problem, field). Case and spaces of a text do not count, and 5.0 is 5."""
    branches = tuple(compiled.branches(schema)) if compiled else ()
    schema = schema if isinstance(schema, dict) else {}
    if isinstance(expected, dict):
        if not isinstance(got, dict):
            return "wrong_type", field
        known = schema["properties"] if isinstance(schema.get("properties"), dict) else {}
        missing = [key for key in expected if key not in got]
        if missing:
            return "missing_field", missing[0]
        named = known
        if compiled:
            # A wildcard can constrain a requested key. It never authorizes an invented one.
            named = {key for node in branches for key in node.get("properties", {})}
            known = {key: tuple(tool_schema.fields(branches, key)) for key in expected}
        found = [compare(value, got[key], known.get(key), key, compiled) for key, value in expected.items()]
        found += [("unknown_field", key) for key in got if key not in named and key not in expected]
        return next(filter(None, found), None)
    if isinstance(expected, list):
        if not isinstance(got, list):
            return "wrong_type", field
        if len(got) != len(expected):
            return "wrong_value", field
        for i, (e, g) in enumerate(zip(expected, got)):
            child = tuple(tool_schema.item(branches, i)) if compiled else schema.get("items")
            problem = compare(e, g, child, field, compiled)
            if problem:
                return problem
        return None
    number = isinstance(expected, (int, float)) and not isinstance(expected, bool)
    if number and isinstance(got, str):
        return "number_as_text", field
    if number and (isinstance(got, bool) or not isinstance(got, (int, float))) or not number and type(got) is not type(expected):
        return "wrong_type", field
    if isinstance(expected, str):
        exact = (any(expected in node.get("enum", ()) or expected == node.get("const") for node in branches)
                 if compiled else "enum" in schema)
        if not exact:
            expected, got = plain(expected), plain(got)
    return None if got == expected else ("wrong_value", field)


def plain(text):
    return " ".join(text.split()).casefold()


def wrong_call(expected, got, task, validators=None):
    name, arguments = got
    if name != expected["name"]:
        return "wrong_function", None
    arguments, problem = arguments_of(arguments)
    if problem:
        return problem
    schema = next(t["function"].get("parameters") for t in task["tools"] if t["function"]["name"] == name)
    return compare(expected["arguments"], arguments, schema, compiled=validators and validators[name])


def is_call_text(text, task):
    names = "|".join(re.escape(t["function"]["name"]) for t in task["tools"])
    return bool(MARKS.search(text) or JSON_CALL.match(text) or re.search(r"(?<!\w)(?:%s)(?:\((?!\))|\s*\{)" % names, text))


def calls_in_text(text):
    """The name and the arguments of each call in the text that is written as JSON."""
    found, decoder = [], json.JSONDecoder()
    for start in re.finditer(r"\{", text):
        with contextlib.suppress(ValueError, RecursionError):
            call = decoder.raw_decode(text, start.start())[0]
            name = call.get("name", call.get("function"))
            if isinstance(name, str) and ("arguments" in call or "parameters" in call):
                found.append((name, call.get("arguments", call.get("parameters"))))
    return found


def more_in_text(text, task, known):
    """True if the text has a call that is not one of the known calls. Some servers leave a copy of a call in the text."""
    names, mark = [name for name, _ in known], MARKS.search(text)
    others = [re.escape(t["function"]["name"]) for t in task["tools"] if t["function"]["name"] not in names]
    return any((name, arguments_of(given)[0]) not in known for name, given in calls_in_text(text)) or bool(
        mark and others and re.search(r"(?<!\w)(?:%s)(?!\w)" % "|".join(others), text[mark.start():]))


# A minus after a letter, a digit or a unit is a hyphen or a range, as in 20-23, Dec-23 or 2026-12-23. Thai, Chinese and
# Japanese have no space before a number, so a minus after their letters is a minus. \u5ea6 is their word for degrees.
UNITS = r"%\u00b0\u2103\u2109\u5ea6)\]"
SIGN = r"(?<![^\W_\u0e00-\u0eff\u3040-\u9fff])(?<![\d%s-])-(?=\d)" % UNITS
DASH = r"[\u2010-\u2013\u2212\u207b\ufe63\uff0d](?=\d)"  # other characters for a hyphen or a minus
SPACED = r"(?<![\d%s] )(?<!\u00b0[cf] )\u2212 (?=\d)" % UNITS  # a real minus and a space, but not the range 20 \u2212 23


def signed(text):
    """The text with \u2212 for the minus of a number, and - for a hyphen before a digit."""
    return re.sub(SIGN, "\u2212", re.sub(DASH, "-", re.sub(SPACED, "-", plain(text))))


def holds(text, wanted):
    """True if the text has these words. A number must not be a part of another number, and -23 is not 23."""
    text, wanted = signed(text), signed(wanted)
    # A decimal may end in extra zeros. Neither part of 1e+23 is a standalone 23.
    if re.fullmatch(r"[+\u2212]?\d+(?:\.\d+)?", wanted):
        whole, _, fraction = wanted.partition(".")
        fraction = fraction.rstrip("0")
        number = re.escape(whole) + (r"\." + fraction + "0*" if fraction else r"(?:\.0+)?")
        before = r"(?<!\d)(?<!\d,)(?<!\.)(?<!\u2212)(?<!\de)(?<!\de[+\u2212-])" if whole[0].isdigit() else r"(?<!\de)"
        return bool(re.search(before + number + r"(?![.,]?\d|e[+\u2212-]?\d)", text))
    before = "" if wanted[0] == "\u2212" else r"(?<!\d)(?<!\d[.,])" + (r"(?<!\u2212)" if wanted[0].isdigit() else "")
    return bool(re.search(r"%s%s(?:\.0+)?(?![.,]?\d)" % (before, re.escape(wanted)), text))


def assign(fits):
    """Give each expected call a call of its own, so that the order does not count. "fits" has a row for each expected call.

    Returns ({number of the call: number of the expected call}, numbers of the expected calls without one).
    """
    taken = {}

    def find(expected, tried):
        for got, right in enumerate(fits[expected]):
            if right and got not in tried:
                tried.add(got)
                if got not in taken or find(taken[got], tried):  # the other expected call can take another one
                    taken[got] = expected
                    return True
        return False

    return taken, [expected for expected in range(len(fits)) if not find(expected, set())]


def answer_of(text):
    """The text after the thinking blocks at its start. A block without an end has no answer after it."""
    first = True
    while True:
        other, block = THINKING.match(text), signs.thinking(text)
        if not other and (not block or block[0] == signs.NO_START and not first):
            return text
        text, first = text[other.end() if other else block[1] or len(text):], False


def ending(reply):
    """Why the reply cannot be right even if its answer is, or None."""
    choice = reply["choices"][0]
    parts = (reply, choice, choice["message"])
    if any(part.get("error") for part in parts):
        return "failed_reply"
    if any(part.get("refusal") for part in parts):
        return "refused"
    if reply.get("incomplete_details") or str(reply.get("status")).lower() not in COMPLETE:
        return "incomplete"
    return ENDS.get(choice.get("finish_reason"))


def judge(task, reply, validators=None, checked=None):
    """None if the model did the right thing, else (problem, field). "reply" is None if the server gave no answer."""
    if reply is None:
        return "server_error", None
    choice = reply["choices"][0]
    message, wanted = choice["message"], task["expect"]
    calls, old, text, ended = calls_of(message), old_call(message), answer_of(text_of(message.get("content"))), ending(reply)
    if (message.get("tool_calls") or old) and not wanted.get("calls"):
        return "call_not_needed", None
    if not isinstance(message.get("tool_calls"), (list, type(None))) or not isinstance(message.get("function_call"), (dict, type(None))):
        return "invalid_call", None
    if not calls:
        if is_call_text(text, task):
            return "call_as_text", None
        if ended:
            return ended, None
        if wanted.get("calls"):
            return "no_call", None
        if choice.get("finish_reason") in CALLED:  # the server saw a call and did not send it
            return "lost_call", None
        if not text.strip():
            return "no_text", None
        if "exact" in wanted:
            return None if text.strip() == wanted["exact"].strip() else ("text_mismatch", None)
        return None if "calls" in wanted or holds(text, wanted["text"]) else ("result_not_used", None)
    taken, missed = assign([[not wrong_call(expected, got, task, validators) for got in calls] for expected in wanted["calls"]])
    left = [got for number, got in enumerate(calls) if number not in taken]
    if missed and left:
        expected = wanted["calls"][missed[0]]
        problem = wrong_call(expected, next((g for g in left if g[0] == expected["name"]), left[0]), task, validators)
        return (ended, None) if ended and problem[0] == "broken_json" else problem
    if missed:
        return "too_few_calls", "%d of %d" % (len(calls), len(wanted["calls"]))
    known = [(name, arguments_of(given)[0]) for name, given in calls]
    if left or old and (old.get("name"), arguments_of(old.get("arguments"))[0]) not in known:  # the same call in both fields is fine
        return "extra_call", None
    if more_in_text(text, task, known):
        return "extra_call", "text"
    if ended:
        return ended, None
    # Some local servers omit IDs and types. A supplied ID must identify one function call.
    if any(call.get("type", "function") != "function" for call in message["tool_calls"]):
        return "invalid_call", None
    if validators:
        for name, arguments in known:
            if checked is not None:
                checked.add(task["id"])
            problem = tool_schema.check(validators[name], arguments)
            if problem:
                return problem
    ids = [call["id"] for call in message["tool_calls"] if "id" in call]
    if any(not isinstance(key, str) or not key.strip() for key in ids):
        return "invalid_call", None
    return ("repeated_id", None) if any(name in ids[:place] for place, name in enumerate(ids)) else None


def same_model(reply, place, seen, expected=None):
    """(model name, system fingerprint) in the replies so far, None before the first. No result can come from two models or
    servers, or from an end that is not known here.
    """
    if reply is None:
        return seen
    choices = reply.get("choices") if isinstance(reply, dict) else None
    choice = choices[0] if isinstance(choices, list) and len(choices) == 1 else None
    message = choice.get("message") if isinstance(choice, dict) else None
    if not isinstance(message, dict) or message.get("role") != "assistant":
        raise Stop("expected a single assistant reply to %s. Check the server's chat format." % place)
    finish = choice.get("finish_reason")
    new, build = reply.get("model"), reply.get("system_fingerprint")
    if (new is not None and (not isinstance(new, str) or not new.strip())) or not isinstance(build, (str, type(None))):
        raise Stop("the reply to %s has an invalid model name or system fingerprint." % place)
    if expected is not None and new != expected:
        raise Stop("the reply to %s does not match --reported-model. Check the model at --base-url." % place)
    new, build = new or "", build or None
    name, first = seen or (new, build)
    if name and new and new != name:
        words = "the replies name more than one model: %s, then %s at %s. One result must be about one model."
        raise Stop(words % (*(outcome.names([n], private=True) for n in (name, new)), place),
                   new=words % (ascii(name), ascii(new), place))
    if build != first:
        raise Stop("the system fingerprint in the replies changed from %s to %s at %s. One result must be about one server."
                   % (ascii(first)[:60], ascii(build)[:60], place))
    if finish not in (*NORMAL, *ENDS):
        raise Stop("the reply to %s has the finish reason %s, which this command does not know. So nothing shows that the answer "
                   "is complete." % (place, ascii(finish)[:60]))
    return name or new, first


# ---------------------------------------------------------------- the requests

class Said(outcome.Tee):
    """stderr in the words of this command. The server search of quick and the requests of endpoint write there too."""

    def write(self, text):
        return super().write(text.replace("quantcheck quick: ", outcome.ENDPOINT))


def our_words(text):
    """A line of quick or endpoint without the options that this command does not have."""
    for part in (" For a model file, use --gguf.", " A longer --timeout can help."):
        text = text.replace(part, "")
    return outcome.in_our_words(text, "--base-url")


def parse_reply(text):
    """Keep an overflow in direct arguments local to the bad task, even in the saved JSON."""
    overflow = False

    def number(raw):
        nonlocal overflow
        value = float(raw)
        if not math.isfinite(value):
            overflow = True
        return value

    reply = card.parse(text, parse_float=number)
    if overflow:
        # Save invalid object arguments as malformed argument text, as in the OpenAI wire format.
        # A recorded comparison must still reject them. Never turn them into a missing or zero field.
        for choice in reply.get("choices") or []:
            message = choice.get("message") if isinstance(choice, dict) else None
            if not isinstance(message, dict):
                continue
            calls = message.get("tool_calls")
            for c in calls if isinstance(calls, list) else ():
                function = c.get("function") if isinstance(c, dict) else None
                if isinstance(function, dict) and "arguments" in function:
                    try:
                        json.dumps(function["arguments"], allow_nan=False)
                    except ValueError:
                        function["arguments"] = json.dumps(function["arguments"])
        json.dumps(reply, allow_nan=False)  # An overflow elsewhere still makes the reply unusable.
    return reply


def ask(server, payload, place, first):
    """(reply, None), or (None, HTTP status) if the server could not answer this one question."""
    status = []
    original = server.send

    def send(*args):
        status.clear()
        try:
            return original(*args)
        except HTTPError as exc:
            for words, help_text in NO_TOOLS:
                if words in exc.start:
                    raise Stop("the server does not take tools for this model (HTTP %d). %s" % (exc.code, help_text)) from None
            status.append(exc.code)
            raise
    server.send = send
    try:
        body, _ = server.ask(payload, place)
    except endpoint.EndpointError:
        if not status or status[0] not in NO_ANSWER:
            raise
        if first and status[0] != 500:
            raise Stop("the server refused %s (HTTP %d). It may not take tools for this model. Its log can say why."
                       % (place, status[0])) from None
        return None, status[0]
    finally:
        server.send = original
    try:
        reply = parse_reply(body.decode("utf-8"))
    except (ValueError, TypeError, RecursionError, card.Refused):
        raise Stop("the reply to %s is not a chat completion. Check --base-url." % place) from None
    if server.leaks(reply):
        raise Stop("the reply to %s repeats the key, so nothing was saved." % place)
    return reply, None


def ask_all(server, args, questions, target, checked):
    """One row for each question, with the request and the reply, and the model name in the replies."""
    tasks = questions.tasks
    context, digest = target.get("ollama_context"), None
    if context is not None:
        note("quantcheck tools: checking the active Ollama context")
        digest = ollama_context.record(server, args.model, None, context, None)
    note("quantcheck tools: " + short.asking(target["label"], questions) + "\n")
    rows, answered, seen, spoke = [], False, None, time.monotonic()
    for number, task in enumerate(tasks, 1):
        if time.monotonic() - spoke >= endpoint.PROGRESS:
            spoke = time.monotonic()
            note("quantcheck tools: %d of %d answers" % (number - 1, len(tasks)))
        payload = {"model": args.model, "messages": task["messages"], "tools": task["tools"], "temperature": 0, "seed": SEED,
                   "max_tokens": MAX_TOKENS, "stream": False}
        place = "question %d of %d" % (number, len(tasks))
        reply, status = ask(server, payload, place, not answered)
        answered = answered or reply is not None
        seen = same_model(reply, place, seen, args.reported_model)
        if context is not None and reply is not None:
            digest = ollama_context.record(server, args.model, reply, context, digest)
        if not answered and number >= min(GIVE_UP, len(tasks)):
            raise Stop("the server answered none of the first %d questions (HTTP %d). Its log can say why." % (number, status))
        problem, field = judge(task, reply, questions.validators.get(task["id"]), checked) or (None, None)
        rows.append({"id": task["id"], "right": problem is None, "problem": problem, "detail": status or field,
                     "request": payload, "reply": reply})
    return rows, seen[0]


def read_baseline(path, questions, minimum_context=None):
    """An earlier run: which questions were right, its replies, the model name it asked for and the one in its replies.

    The replies are checked again, so both runs have the same checks.
    """
    data, raw = {}, card.read(path, "--baseline")
    with contextlib.suppress(card.Refused):
        data = card.parse(card.decode(raw, "--baseline"))
    if data.get("schema") != SCHEMA:
        raise Stop("--baseline: give the %s of an earlier quantcheck tools." % FILE)
    if data.get("validate_schema") and not questions.validators:
        raise Stop("--baseline: this run used --validate-schema. Use it again to check both runs.")
    if data.get("tasks_sha256") != questions.sha256:
        raise Stop("--baseline: this file is about other questions. Ask the old build again with the same questions and this "
                   "version of quantcheck.")
    try:
        rows = data["rows"]
        if [row["id"] for row in rows] != [task["id"] for task in questions.tasks]:
            raise ValueError
        ollama_context.check_baseline(data, minimum_context)
        seen = None
        for number, row in enumerate(rows, 1):
            seen = same_model(row["reply"], "question %d" % number, seen)
        if seen and data.get("models_reported") != ([seen[0]] if seen[0] else []):
            raise Stop("the reported model names disagree with the saved replies.")
        right = [judge(task, row["reply"], questions.validators.get(task["id"])) is None
                 for task, row in zip(questions.tasks, rows)]
    except Stop as exc:
        raise Stop("--baseline: %s Ask the old build again." % exc) from None
    except (KeyError, IndexError, TypeError, AttributeError, ValueError):
        raise Stop("--baseline: this file is not complete. Ask the old build again.") from None
    if not any(right):
        if questions.count_tasks:
            raise Stop("--baseline: no task passed there, so there is nothing to compare with.")
        raise Stop("--baseline: no tool call was right there, so there is nothing to compare with.")
    return types.SimpleNamespace(right=right, replies=[row["reply"] for row in rows], asked=data.get("model_requested"), name=seen[0])


def check_compared(rows, name, asked, old):
    """Stop if the replies show that nothing new was compared with the baseline."""
    replies = [row["reply"] for row in rows]
    if replies == old.replies and len({str(reply.get("id")) for reply in replies if reply}) > 1:  # the rule of outcome.replayed()
        raise Stop("%s. With --baseline this run would test nothing. Ask again without the cache or the proxy." % outcome.COPIED)
    if name and name == old.name and old.asked and old.asked != asked:
        words = ("the baseline asked for model %s and this run for %s, but the replies of both name %s. So nothing shows that two "
                 "builds were compared. If the build behind this name was replaced, ask for the same --model in both runs.")
        names = old.asked, asked, name
        raise Stop(words % tuple(outcome.names([n], private=True) for n in names), new=words % tuple(map(ascii, names)))


# ---------------------------------------------------------------- the screen

def did(reply):
    """What the model did, in one line: its calls, or else its text."""
    if reply is None:
        return "(no answer)"
    message = reply["choices"][0]["message"]
    calls, old = [], old_call(message)
    for name, given in calls_of(message) + ([("function_call %s" % old.get("name"), old.get("arguments"))] if old else []):
        fields, _ = arguments_of(given)
        calls.append("%s %s" % (name, given) if fields is None else
                     "%s(%s)" % (name, ", ".join("%s=%s" % (key, json.dumps(value)) for key, value in fields.items())))
    return ", ".join(calls) or text_of(message.get("content")).strip() or "(no text)"


def problem_words(row, own=False, show=False):
    """Only show private field names for custom tasks with --show-answers."""
    name, detail = row["problem"], row["detail"]
    if own and name == "result_not_used":  # A custom text check need not follow a tool result.
        return "required text missing"
    return DETAILS[name] % detail if name in DETAILS and detail and (not own or show) else PROBLEMS[name]


def table(questions, wrong, compared):
    """At most ROWS wrong answers, one of each problem first."""
    seen = [row["problem"] for row in wrong]
    order = sorted(range(len(wrong)), key=lambda i: seen[:i].count(seen[i]))
    chosen = [wrong[i] for i in sorted(order[:ROWS])]
    head = " that passed before" if compared else ""
    if questions.pack:
        rows = [("Question" + head, "What the model did", "Problem")] + [
            (textwrap.shorten(questions.asked(row["id"]), QUESTION, placeholder=" ..."), short.cut(did(row["reply"]), DID),
             short.cut(problem_words(row), PROBLEM)) for row in chosen]
    else:
        rows = [("Task" + head, "Problem")] + [(row["id"], problem_words(row, True)) for row in chosen]
    more = len(wrong) - len(chosen)
    return short.table(rows) + (["  and %d more" % more] if more else [])


def whole_answers(questions, wrong):
    lines = []
    for row in wrong:
        lines += ["  %s: %s" % (row["id"], ascii(problem_words(row, own=not questions.pack, show=True))[1:-1]),
                  "      question: " + ascii(questions.asked(row["id"])), "      model:    " + ascii(did(row["reply"]))]
    return lines


def compare_command(args, path):
    words = ["quantcheck", "tools", *(["--base-url", short.address(args.base_url)] if args.base_url else [])]
    words += ["--key-env", shlex.quote(args.key_env)] if args.key_env else []
    words += ["--tasks", "TASKS.jsonl"] if args.tasks else []
    words += ["--validate-schema"] if args.validate_schema else []
    if args.min_ollama_context:
        words += ["--min-ollama-context", str(args.min_ollama_context)]
    words += ["--allow-http"] if args.allow_http else []
    return " ".join([*words, "--model", "OTHER-MODEL", "--baseline", shlex.quote(path)])


def headline(target, before, args, count_tasks=False):
    new, limits, gates = target["newly_failed"], {}, target["gates_failed"]
    unit = "tool calls were right"
    if count_tasks:
        unit = "task passed" if target["tasks"] == 1 else "tasks passed"
    line = "%s: %d of %d %s" % (target["label"], target["passed"], target["tasks"], unit)
    line += ", %d in the baseline" % sum(before) if before else ""
    if args.min_passed is not None:
        limits["below_minimum"] = "at least %d must be right" % args.min_passed
    if before:
        limits["new_failure"] = "nothing that was right there is wrong now" if not new else "1 that was right there is wrong now" \
            if new == 1 else "%d that were right there are wrong now" % new
    if limits:
        line += ". %s, %s" % ("FLAGGED" if gates else "OK", " and ".join(
            words for gate, words in limits.items() if gate in gates or not gates))
    return line + "."


def hints(questions, rows):
    """What several wrong answers have in common."""
    count, lines = [row["problem"] for row in rows].count, []
    number = count("call_as_text")
    if number:
        lines += short.wrapped("%s written as text. The chat template of this file or the tool parser of the server may be missing."
                               % ("1 call was" if number == 1 else "%d calls were" % number))
    number = count("cut_off")
    if number:
        lines.append("%s cut off at %d tokens." % ("1 answer was" if number == 1 else "%d answers were" % number, MAX_TOKENS))
    if count("no_call") == sum(bool(task["expect"].get("calls")) for task in questions.tasks) > 0:
        lines += short.wrapped("The model made no call at all. The server may ignore tools, or this model was not made for them.")
    return lines


def screen(questions, rows, target, before, args, path, name):
    wrong = [row for row in rows if not row["right"]]
    new = [row for row, right in zip(rows, before or []) if right and not row["right"]]
    lines, old = [headline(target, before, args, questions.count_tasks)], len(wrong) - len(new)
    if args.validate_schema:
        lines.append("Argument schemas checked in %d of %d tasks." % (target["schema_tasks_checked"], len(rows)))
        if target.get("schema_format_unchecked"):
            lines.append("Formats were not checked. Format and content annotations are informational.")
    if args.min_ollama_context:
        readings = target["ollama_context"]["observed"]
        lines.append("Ollama context after %d %s: lowest %d tokens, required %d."
                     % (len(readings), "reply" if len(readings) == 1 else "replies", min(readings), args.min_ollama_context))
    if args.min_ollama_context or args.validate_schema:
        lines.append("Tool execution and workflow completion were not tested.")
    if name and name != args.model:
        lines += short.wrapped("Asked for model %s, the replies name %s." % (ascii(args.model), ascii(name)))
    if name and target["replies_without_model"]:
        lines.append("%d of %d replies name no model." % (target["replies_without_model"], len(rows)))
    if wrong:
        lines += ["", *(whole_answers(questions, wrong) if args.show_answers else table(questions, new or wrong, bool(new)))]
        lines += ["  %d %s wrong in the baseline too." % (old, "was" if old == 1 else "were")] if before and old else []
    else:
        lines.append("These are easy questions. Test the model with your own tools too." if questions.pack else
                     "The result says nothing beyond your own tasks.")
    found = hints(questions, rows)
    lines += [*([""] if found else []), *found, "", "All answers: " + shlex.quote(path)]
    if wrong and not args.show_answers:
        lines.append("Add %s--show-answers to read whole answers." % ("a new --out-dir and " if args.out_dir else ""))
    if target["passed"] and not before:
        lines += ["", "Compare another build with this one:", "  " + compare_command(args, path)]
    return lines


# ---------------------------------------------------------------- the command

def build_parser():
    parser = outcome.Parser(
        prog="quantcheck tools", allow_abbrev=False,
        description="Check if a model on a running OpenAI-compatible server still calls tools (functions) properly. It asks 14 easy "
                    "questions and shows what went wrong: no call, a call written as text, a wrong function or wrong arguments. "
                    "No tool is run.",
        epilog="Without --base-url, only servers at the default ports of this machine are asked. Exit codes: 0 done, 1 below "
               "--min-passed or worse than --baseline, 2 no result. Guide: " + GUIDE)
    parser.set_defaults(key_header=None, timeout=endpoint.TIMEOUT, include_answers=False, min_system_passed=None, max_newly_failed=None)
    parser.add_argument("--model", metavar="NAME", help="model name on the server")
    parser.add_argument("--reported-model", metavar="NAME", help="require this exact model name in every reply")
    parser.add_argument("--list", action="store_true", help="print the models that the server reports, and stop")
    parser.add_argument("--base-url", metavar="URL", help="address of the server, for example http://127.0.0.1:11434/v1")
    parser.add_argument("--key-env", metavar="NAME", help="name of the environment variable that holds the API key")
    parser.add_argument("--allow-http", action="store_true",
                        help="allow http to another machine. The key and the questions can then be read on the way")
    parser.add_argument("--baseline", metavar="FILE",
                        help="%s of an earlier run. Exit 1 if something is wrong that was right there" % FILE)
    parser.add_argument("--min-passed", type=endpoint.positive(int), metavar="N", help="exit 1 below this count (default: no limit)")
    parser.add_argument("--tasks", metavar="FILE", help="your own tools and questions, see the guide")
    parser.add_argument("--validate-schema", action="store_true",
                        help="also check each call against its argument schema (requires llm-quantcheck[schema])")
    parser.add_argument("--min-ollama-context", type=ollama_context.positive, metavar="N",
                        help="check the Ollama context after each reply. Exit 1 below N tokens, 2 if unknown")
    parser.add_argument("--show-answers", action="store_true", help="print each wrong answer as a whole")
    parser.add_argument("--out-dir", metavar="DIR", help="folder for %s (default: a new quantcheck-tools-TIME)" % FILE)
    parser.add_argument("--json", metavar="FILE", help="new JSON summary for CI, without questions and answers")
    parser.add_argument("--junit", metavar="FILE", help="new JUnit XML for CI, without questions and answers")
    return parser


def connect(args, root):
    """The server, after a look at its model list."""
    url, listed = quick.find_server(args, root)
    quick.choose_model(args.model, listed)
    server, chat, local = endpoint.connect(root, url, args.key_env, args.timeout, args.allow_http)
    if server.leaks(args.reported_model):
        raise Stop("the key is part of another option. Give it only in the variable of --key-env.")
    if not local:
        proxy = endpoint.read_proxy(chat)
        note("quantcheck tools: %s is not this machine. The questions are sent there%s" % (
            server.host, " through the proxy " + proxy if proxy else ""))
    return server


def check(args, root, installed):
    begun, questions = endpoint.now(), Questions(args.tasks, args.validate_schema)
    if args.reported_model is not None and not args.reported_model.strip():
        raise Stop("--reported-model needs a nonempty model name.")
    outcome.check_minimum(args.min_passed, questions)
    outcome.new_files({"--junit": args.junit, "--json": args.json}, root, installed, (), args.out_dir, (FILE,))
    old = read_baseline(args.baseline, questions, args.min_ollama_context) if args.baseline is not None else None
    before = old and old.right
    if args.out_dir and os.path.lexists(os.path.join(args.out_dir, FILE)):
        raise Stop("--out-dir already holds a run. Give a new folder.")
    name = datetime.datetime.now(datetime.timezone.utc).strftime("quantcheck-tools-%Y%m%dT%H%M%SZ")
    free = (n for n in (name, *("%s-%d" % (name, i) for i in range(2, 100))) if not os.path.lexists(n))  # runs in one second
    place = types.SimpleNamespace(out_dir=args.out_dir or next(free))
    quick.make_folder(place, root, installed, look=True)
    label = outcome.shown(args.model) or card.NO_NAME
    target = {"label": label, "requested_model": label, "model": None, "replies_without_model": None, "state": "no_answer",
              "reason": "", "tasks": None, "passed": None, "newly_failed": None, "result": None, "gates_failed": [], "failures": []}
    if args.min_ollama_context:
        target["ollama_context"] = {"minimum": args.min_ollama_context, "observed": []}
    checked = set()
    if any(check.format_annotation for group in questions.validators.values() for check in group.values()):
        target["schema_format_unchecked"] = True

    def finish(code):
        if args.validate_schema:
            target["schema_tasks_checked"] = len(checked)
        outcome.write_results(outcome.results(args, "tools", questions, args.min_passed, outcome.STORED if before else None,
                                              [target], code, (begun, endpoint.now())))
        return code

    folder, made = None, False
    try:
        server = connect(args, root)
        folder, made = quick.make_folder(place, root, installed)
        rows, name = ask_all(server, args, questions, target, checked)
        if args.validate_schema:
            target["schema_tasks_checked"] = len(checked)
        if old:
            check_compared(rows, name, args.model, old)
        passed = sum(row["right"] for row in rows)
        path = Path(folder, FILE)
        outcome.write(path, quick.as_json({
            "schema": SCHEMA, "notice": NOTICE, "quantcheck": __version__, "started_utc": begun, "finished_utc": endpoint.now(),
            **({"validate_schema": True, "schema_tasks_checked": len(checked)} if args.validate_schema else {}),
            **({"schema_format_unchecked": True} if target.get("schema_format_unchecked") else {}),
            **({"ollama_context": target["ollama_context"]} if args.min_ollama_context else {}),
            "url": server.url, "model_requested": args.model, "models_reported": [name] if name else [],
            "tasks_sha256": questions.sha256, "questions": len(rows), "right": passed, "rows": rows}))
    except ollama_context.TooSmall as exc:
        target.update(state="context_too_small", reason=str(exc), result="flagged", gates_failed=["below_ollama_context"])
        note("quantcheck tools: " + str(exc))
        return finish(1)
    except (Stop, endpoint.EndpointError, card.Refused) as exc:
        target["reason"] = outcome.plain(our_words(str(exc)))
        note("quantcheck tools: no result. " + our_words(getattr(exc, "new", None) or str(exc)))
        return finish(2)
    finally:
        if made and not os.listdir(folder):
            os.rmdir(folder)
    was = before or [None] * len(rows)
    failures = [{"number": number, "task": row["id"], "codes": [row["problem"]], "newly_failed": right, "written_to_find": []}
                for number, (row, right) in enumerate(zip(rows, was), 1) if not row["right"]]
    new = sum(f["newly_failed"] for f in failures) if before else None
    gates = ["below_minimum"] if args.min_passed is not None and passed < args.min_passed else []
    gates += ["new_failure"] if new else []
    target.update(model=outcome.names([name], private=True) if name else None, state="answered", tasks=len(rows), passed=passed,
                  replies_without_model=sum(bool(row["reply"]) and not row["reply"].get("model") for row in rows),
                  newly_failed=new, gates_failed=gates, failures=failures,
                  result="flagged" if gates else "measured" if args.min_passed is None and not before else "within_limits")
    print("\n".join(screen(questions, rows, target, before, args, path.as_posix(), name)))
    sys.stdout.flush()
    return finish(int(bool(gates)))


def main(argv, root, installed):
    args = build_parser().parse_args(argv)
    if args.list and (args.validate_schema or args.min_ollama_context):
        return cli.fail("--list cannot check tool schemas or an active context. Give --model instead.")
    if root is None:
        return cli.fail("the bundled scripts are missing. Reinstall the package.")
    with contextlib.redirect_stderr(Said(sys.stderr, "--base-url", short="quantcheck tools")):
        try:
            return quick.list_models(args, root) if args.list else check(args, root, installed)
        except (Stop, endpoint.EndpointError, card.Refused) as exc:
            note("quantcheck tools: " + our_words(str(exc)))
        except OSError as exc:
            note("quantcheck tools: " + outcome.cannot_write(exc))
        except KeyboardInterrupt:
            note("quantcheck tools: stopped.")
            return 130
    return 2
