"""Answers from a running endpoint, checked against a stand-in server on this machine. No test uses the network."""
import contextlib
import hashlib
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from llm_quantcheck import cli, doctor, endpoint  # noqa: E402

KEY = "test-value-for-the-stand-in-endpoint"
TASKS = [
    {"id": "queue", "system": "Reply with one queue name.", "prompt": "Route a failed refund.", "checks": {"exact": "BILLING"}},
    {"id": "code", "prompt": "Nenne nur den Code Tx-0084B. Gr\u00fc\u00dfe", "checks": {"exact": "Tx-0084B"}},
    {"id": "sum", "prompt": "Give only the sum of 2 and 5.", "checks": {"exact": "7"}},
]
ANSWERS = {"Route a failed refund.": "BILLING", "Nenne nur den Code Tx-0084B. Gr\u00fc\u00dfe": "Tx-0084B\n",
           "Give only the sum of 2 and 5.": "eight"}
SLOW = 0.4


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def reply(self, code, data=b"", headers=(), length=None):
        body = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.send_response(code)
        for name, value in headers:
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body) if length is None else length))
        self.end_headers()
        self.wfile.write(body)

    def handle_any(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        seen = {"method": self.command, "path": self.path, "key": self.headers.get("Authorization"),
                "body": json.loads(body) if body else None}
        self.server.seen.append(seen)
        # A client that leaves early is ConnectionAbortedError on Windows and a broken pipe or a reset elsewhere.
        with contextlib.suppress(ConnectionError):
            self.server.answer(self, seen)

    do_GET = do_POST = handle_any


class StandIn:
    """An OpenAI-compatible server. special[n] replaces the n-th chat reply, counted from 1."""

    def __init__(self, answer=None):
        self.model, self.pages, self.special, self.prefix, self.count = "served-q4", {}, {}, "", 0
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.server.seen, self.server.answer = [], answer or self.answer
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        self.origin = "http://127.0.0.1:%d" % self.server.server_port
        self.url = self.origin + "/v1"

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def completion(self, prompt, **choice):
        return {"object": "chat.completion", "id": "chatcmpl-1", "created": 1, "model": self.model,
                "choices": [dict({"index": 0, "message": {"role": "assistant", "content": ANSWERS[prompt]},
                                  "finish_reason": "stop"}, **choice)],
                "usage": {"prompt_tokens": 9, "completion_tokens": 3, "total_tokens": 12}}

    def answer(self, request, seen):
        if seen["method"] == "GET":
            page = self.pages.get(seen["path"])
            return request.reply(404) if page is None else request.reply(200, page)
        if seen["path"] != self.prefix + "/v1/chat/completions":
            return request.reply(404)
        self.count += 1
        prompt = seen["body"]["messages"][-1]["content"]
        special = self.special.get(self.count)
        if special:
            return special(request, prompt)
        return request.reply(200, self.completion(prompt))

    def chats(self):
        return [r for r in self.server.seen if r["method"] == "POST"]


class EndpointCase(unittest.TestCase):
    def setUp(self):
        self.fake = self.serve()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.work = Path(folder.name).resolve()
        self.tasks = self.work / "tasks.jsonl"
        self.tasks.write_text("".join(json.dumps(t) + "\n" for t in TASKS), encoding="utf-8")
        self.answers = self.work / "answers.jsonl"
        self.partial, self.record = (self.work / ("answers.jsonl" + s) for s in (".partial", ".run.json"))
        env = {k: v for k, v in os.environ.items() if not k.lower().endswith("_proxy")}
        env.update(NO_PROXY="*", QC_TEST_KEY=KEY)
        for patch in (mock.patch.dict(os.environ, env, clear=True), mock.patch.object(endpoint, "PAUSE", 0)):
            patch.start()
            self.addCleanup(patch.stop)

    def serve(self, answer=None):
        fake = StandIn(answer)
        self.addCleanup(fake.close)
        return fake

    def call(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main([str(a) for a in args])
            except SystemExit as stop:
                code = stop.code
        self.assertNotIn(KEY, out.getvalue() + err.getvalue())
        self.assertNotIn("Traceback", err.getvalue())
        return code, out.getvalue(), err.getvalue()

    def ask(self, *more, url=None, model="served-q4", answers=None):
        return self.call("endpoint", "--tasks", self.tasks, "--url", url or self.fake.url, "--model", model,
                         "--save-answers", answers or self.answers, *more)

    def refused(self, *more, **known):
        """The last stderr line of a run that must exit 2, print nothing on stdout and leave no finished file."""
        code, out, err = self.ask(*more, **known)
        self.assertEqual((code, out), (2, ""), err)
        self.assertFalse(self.answers.exists())
        self.assertFalse(self.record.exists())
        self.assertEqual([line for line in err.splitlines() if not line.startswith("quantcheck endpoint: ")], [])
        return err.splitlines()[-1]

    def files(self):
        return {p.name: p.read_bytes() for p in self.work.rglob("*") if p.is_file()}


class CleanRunTests(EndpointCase):
    def test_result_equals_the_same_answers_given_as_a_file(self):
        code, out, err = self.ask()
        self.assertEqual(code, 0, err)
        flat = self.work / "flat.jsonl"
        flat.write_text("".join(json.dumps({"id": t["id"], "prompt": t["prompt"], "system": t.get("system"),
                                            "answer": ANSWERS[t["prompt"]], "finish_reason": "stop"}) + "\n"
                                for t in TASKS), encoding="utf-8")
        self.assertEqual(self.call("text", "--tasks", self.tasks, "--answers", flat), (0, out, ""))
        self.assertEqual(self.call("text", "--tasks", self.tasks, "--answers", self.answers), (0, out, ""))
        report = json.loads(out)
        self.assertEqual((report["passed"], report["tasks"], report["source"]), (2, 3, "imported"))
        self.assertFalse(self.partial.exists())
        if os.name != "nt":
            self.assertEqual([p.stat().st_mode & 0o777 for p in (self.answers, self.record)], [0o600] * 2)

    def test_requests(self):
        self.ask()
        bodies = [r["body"] for r in self.fake.chats()]
        self.assertEqual(bodies[0], {
            "model": "served-q4", "temperature": 0, "seed": 42, "max_tokens": 128, "stream": False,
            "messages": [{"role": "system", "content": TASKS[0]["system"]}, {"role": "user", "content": TASKS[0]["prompt"]}]})
        self.assertEqual([b["messages"][-1]["content"] for b in bodies], [t["prompt"] for t in TASKS])
        self.assertEqual({r["key"] for r in self.fake.server.seen}, {None})
        self.ask("--no-seed", "--max-tokens", 7, answers=self.work / "b.jsonl")
        body = self.fake.chats()[-1]["body"]
        self.assertEqual((body["max_tokens"], "seed" in body), (7, False))

    def test_options_reach_the_screen_and_its_exit_code_is_kept(self):
        base, xml = self.work / "base.json", self.work / "gate.xml"
        code, out, _ = self.ask("--min-passed", 3, "--save", base, "--expect-model", "served-q4")
        self.assertEqual((code, json.loads(out)["gates_failed"]), (1, ["below_minimum"]))
        self.assertEqual(json.loads(base.read_text())["source"]["type"], "imported")
        self.fake.special[4] = lambda r, p: r.reply(200, self.fake.completion(
            p, message={"role": "assistant", "content": "ACCESS"}))
        code, out, _ = self.ask("--baseline", base, "--fail-on-regression", "--junit", xml, answers=self.work / "b.jsonl")
        self.assertEqual((code, json.loads(out)["newly_failed"], xml.exists()), (1, 1, True))

    def test_the_record_cannot_pass_for_a_checked_file(self):
        self.ask()
        record = json.loads(self.record.read_text(encoding="utf-8"))
        self.assertIs(record["artifact_verified"], False)
        self.assertIn("not verified", record["notice"])
        self.assertEqual(record["answers_sha256"], hashlib.sha256(self.answers.read_bytes()).hexdigest())
        self.assertEqual(record["requested"], {
            "tasks_sha256": hashlib.sha256(self.tasks.read_bytes()).hexdigest(), "url": self.fake.url + "/chat/completions",
            "model": "served-q4", "temperature": 0, "seed": 42, "max_tokens": 128, "stream": False})
        self.assertEqual(record["reported"], {"reply_model": "served-q4", "reply_system_fingerprint": None, "server": {}})
        for line in self.answers.read_text(encoding="utf-8").splitlines():
            self.assertEqual(json.loads(line)["collected"], {"schema": endpoint.SCHEMA, "artifact_verified": False})
        self.assertNotIn("model_sha256", self.answers.read_text(encoding="utf-8") + json.dumps(record))

    def test_progress(self):
        host = self.fake.origin[len("http://"):]
        start = "quantcheck endpoint: asking %s for 3 answers, one at a time, up to 300 s for each" % host
        lines = self.ask()[2].splitlines()
        self.assertEqual((lines[0], len([x for x in lines if "of 3 answers" in x])), (start, 0))

        def look(request, prompt):
            seen.append(err.getvalue())
            request.reply(200, self.fake.completion(prompt))
        seen, err = [], io.StringIO()
        self.fake.special[4] = look
        with mock.patch.object(endpoint, "PROGRESS", 0), contextlib.redirect_stderr(err), \
                contextlib.redirect_stdout(io.StringIO()):
            cli.main(["endpoint", "--tasks", str(self.tasks), "--url", self.fake.url, "--model", "served-q4",
                      "--save-answers", str(self.work / "b.jsonl")])
        self.assertEqual(seen, [start + "\n"])  # there before the first answer
        self.assertIn("endpoint: 1 of 3 answers\nquantcheck endpoint: 2 of 3 answers\n", err.getvalue())

    def test_a_reply_with_usage_null(self):
        self.fake.special[1] = lambda r, p: r.reply(200, dict(self.fake.completion(p), usage=None))
        code, out, err = self.ask()
        self.assertEqual((code, json.loads(out)["passed"]), (0, 2), err)

    def test_a_server_that_ignores_the_seed(self):
        """Other answers on every run. The record says what was asked for, never that the server obeyed."""
        results = []
        for number in (1, 2):
            self.fake.special = {n: lambda r, p, n=number: r.reply(200, self.fake.completion(
                p, message={"role": "assistant", "content": "draw %d" % n})) for n in range(1, 7)}
            path = self.work / ("%d.jsonl" % number)
            self.assertEqual(self.ask(answers=path)[0], 0)
            results.append([json.loads(line)["answer"] for line in path.read_text().splitlines()])
            record = json.loads(Path(str(path) + ".run.json").read_text())
            self.assertEqual(record["requested"]["seed"], 42)
            self.assertIn("a server can ignore it", record["notice"])
        self.assertEqual(results, [["draw 1"] * 3, ["draw 2"] * 3])

    def test_address_forms(self):
        full = self.fake.url + "/chat/completions"
        for number, url in enumerate((self.fake.origin, self.fake.origin + "/", self.fake.url, self.fake.url + "/", full)):
            path = self.work / ("%d.jsonl" % number)
            self.assertEqual(self.ask(url=url, answers=path)[0], 0)
            self.assertEqual(json.loads(Path(str(path) + ".run.json").read_text())["requested"]["url"], full)
        self.fake.prefix = "/team/llm"
        for number, url in enumerate(("/team/llm", "/team/llm/v1", "/team/llm/v1/")):
            self.assertEqual(self.ask(url=self.fake.origin + url, answers=self.work / ("p%d.jsonl" % number))[0], 0)
        self.assertEqual(endpoint.read_url("https://x.test/v1beta/openai/chat/completions"),
                         ("https://x.test/v1beta/openai/chat/completions", "https://x.test/v1beta/openai"))

    def test_an_empty_answer_and_a_capped_one_are_scored(self):
        self.fake.special[1] = lambda r, p: r.reply(200, self.fake.completion(
            p, message={"role": "assistant", "content": ""}))
        self.fake.special[2] = lambda r, p: r.reply(200, self.fake.completion(p, finish_reason="length"))
        self.fake.special[3] = lambda r, p: r.reply(200, self.fake.completion(p, stop_reason=151645))
        code, out, _ = self.ask()
        self.assertEqual((code, json.loads(out)["failure_counts"]), (0, {"empty_answer": 1, "truncated": 1, "exact": 1}))
        self.assertEqual(json.loads(self.answers.read_text().splitlines()[2])["choices"][0]["stop_reason"], 151645)


class FailureTests(EndpointCase):
    def always(self, code, headers=(), data=b""):
        self.fake.special = {n: lambda r, p: r.reply(code, data, headers) for n in range(1, 9)}

    def test_refused_requests_are_not_repeated(self):
        self.always(401)
        self.assertIn("asks for a key (HTTP 401)", self.refused())
        self.assertIn("refused the key in the variable of --key-env (HTTP 401)", self.refused("--key-env", "QC_TEST_KEY"))
        self.always(404)
        self.assertIn("no such page or model (HTTP 404)", self.refused())
        self.always(400, data={"error": {"message": "seed is not supported for " + TASKS[0]["prompt"]}})
        line = self.refused()
        self.assertIn("(HTTP 400). Its message mentions seed. Without a seed: --no-seed.", line)
        self.assertNotIn("refund", line)
        self.assertEqual(self.fake.count, 4)
        self.always(400, data={"error": "Unsupported parameter: 'max_tokens'. Use 'max_completion_tokens' instead."})
        self.assertIn("asks for max_completion_tokens: --max-tokens-field max_completion_tokens.", self.refused())
        self.assertEqual(list(self.files()), ["tasks.jsonl"])

    def test_429_then_success(self):
        self.fake.special[2] = lambda r, p: r.reply(429, headers=[("Retry-After", "0")])
        code, out, err = self.ask()
        self.assertEqual((code, json.loads(out)["passed"], self.fake.count), (0, 2, 4))
        self.assertIn("HTTP 429 for task 2 of 3. Asking again in 0 s", err)

    def test_500_then_failure(self):
        self.fake.special = {n: lambda r, p: r.reply(500) for n in range(2, 9)}
        line = self.refused()
        self.assertIn("answered task 2 of 3 with HTTP 500, 4 times in a row. 1 of 3 answers are saved in the .partial "
                      "file. Run the same command again to continue.", line)
        self.assertEqual(self.fake.count, 1 + endpoint.TRIES)

    def test_pauses_grow_and_the_server_can_set_them(self):
        self.fake.special = {n: lambda r, p, h=h: r.reply(503, headers=h) for n, h in (
            (1, []), (2, []), (3, []), (5, [("Retry-After", "7")]), (6, [("Retry-After", "Wed, 21 Oct 2026 07:28:00 GMT")]))}
        with mock.patch.object(endpoint, "PAUSE", 2), mock.patch.object(endpoint.time, "sleep") as sleep:
            self.assertEqual(self.ask()[0], 0)
        self.assertEqual([c.args[0] for c in sleep.call_args_list], [2, 4, 8, 7, 4])

    def test_a_long_pause_is_not_waited_for(self):
        self.always(429, [("Retry-After", "3600")])
        self.assertIn("HTTP 429 and asks to wait 3600 seconds", self.refused())
        self.assertEqual(self.fake.count, 1)

    def test_cut_reply(self):
        self.fake.special[2] = lambda r, p: r.reply(200, b'{"object": "chat.comp', length=500)
        self.assertIn("connection was cut during the reply to task 2 of 3. 1 of 3 answers", self.refused())
        self.fake.special = {3: lambda r, p: r.reply(200, b'{"object": "chat.comp')}
        self.assertIn("reply to task 2 of 3 cannot be read as JSON. It may be cut. 1 of 3 answers", self.refused())

    def test_slow_server(self):
        self.fake.special[1] = lambda r, p: time.sleep(SLOW)
        self.assertIn("no complete answer to task 1 of 3 within 0.1 seconds", self.refused("--timeout", 0.1))

        def drip(request, _):
            request.send_response(200)
            request.send_header("Content-Length", "1000")
            request.end_headers()
            for _ in range(20):
                request.wfile.write(b" ")
                time.sleep(0.04)
        self.fake.special[2] = drip  # each byte is in time, the whole reply is not
        self.assertIn("no complete answer to task 1 of 3 within 0.2 seconds", self.refused("--timeout", 0.2))
        self.assertEqual(self.fake.count, 2)

    def test_the_timeout_holds_for_the_whole_reply(self):
        """A server can send its status, its headers, its body or an error page slowly. No single read is too slow."""
        def slow(data, pause):
            def send(request, _):
                for part in data:
                    request.wfile.write(part)
                    time.sleep(pause)
            return send
        header = [b"HTTP/1.0 200 OK\r\n"] + [b"X-%d: y\r\n" % n for n in range(40)]
        cases = [slow([bytes([c]) for c in b"HTTP/1.0 200 OK" + b"K" * 40], 0.1), slow(header, 0.1),
                 # Silence that begins just before the end
                 slow([b"HTTP/1.0 200 OK\r\nContent-Length: 1000\r\n\r\n", b"{"] + [b" "] * 4, 0.8),
                 slow([b"HTTP/1.0 200 OK\r\n"] + [b"X: y\r\n"] * 5, 0.8)]
        # Each case takes 4 seconds or more to send. The limit of 1 second must end it well before that.
        for number, special in enumerate(cases, 1):
            with self.subTest(number=number):
                self.fake.special[number] = special
                start = time.monotonic()
                self.assertIn("no complete answer to task 1 of 3 within 1 seconds", self.refused("--timeout", 1))
                self.assertLess(time.monotonic() - start, 3)
        page = [b"HTTP/1.0 400 Bad\r\nContent-Length: 1000\r\n\r\n"] + [b"x"] * 40
        self.fake.special[self.fake.count + 1] = slow(page, 0.1)
        start = time.monotonic()
        self.assertIn("refused the request (HTTP 400)", self.refused("--timeout", 1))
        self.assertLess(time.monotonic() - start, 3)

    def test_the_time_for_connecting_counts(self):
        connect = http.client.HTTPConnection.connect

        def slow(connection):
            if connection.timeout != endpoint.PROBE_TIMEOUT:
                time.sleep(1.5)  # far more than the limit of 0.2, for a machine that is busy
            connect(connection)
        with mock.patch.object(http.client.HTTPConnection, "connect", slow):
            self.assertIn("no complete answer to task 1 of 3 within 0.2 seconds", self.refused("--timeout", 0.2))
        self.assertEqual(self.fake.count, 0)

    def test_no_server(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        self.assertIn("cannot reach the host in --url (ConnectionRefusedError)", self.refused(url="http://127.0.0.1:%d" % port))

    def test_streamed_reply(self):
        chunk = b'data: {"object": "chat.completion.chunk"}\n\ndata: [DONE]\n\n'
        self.fake.special[1] = lambda r, p: r.reply(200, chunk, [("Content-Type", "text/event-stream")])
        self.fake.special[2] = lambda r, p: r.reply(200, chunk)
        for _ in range(2):
            self.assertIn("streamed reply to task 1 of 3, although none was asked for", self.refused())

    def test_a_web_page(self):
        self.fake.special[1] = lambda r, p: r.reply(200, b"Sign in", [("Content-Type", "text/html; charset=utf-8")])
        self.fake.special[2] = lambda r, p: r.reply(200, b"\n<html>Sign in</html>")
        for _ in range(2):
            self.assertIn("answered task 1 of 3 with a web page, not JSON", self.refused())

    def test_reasoning_without_an_answer(self):
        """vLLM sends null if the limit is reached before the answer begins."""
        for number, field in enumerate(("reasoning", "reasoning_content"), 1):
            self.fake.special[2 * number] = lambda r, p, f=field: r.reply(200, self.fake.completion(
                p, finish_reason="length", message={"role": "assistant", "content": None, f: "hmm"}))
            line = self.refused()
            self.assertIn("the reply to task 2 of 3 cannot be used: it has reasoning but no answer, because it hit the limit "
                          "of 128 tokens first. Start again with a larger --max-tokens and a new name", line)
            self.assertIn("1 of 3 answers are saved", line)
            self.assertNotIn("Run the same command again", line)
            self.partial.unlink()

    def test_unusable_replies(self):
        def message(**fields):
            return lambda p: self.fake.completion(p, message=dict({"role": "assistant", "content": "x"}, **fields))
        cases = (
            ("not a chat completion", lambda p: {"error": {"message": "x"}}),
            ("no text answer.", message(content=None)),
            ("it has reasoning but no answer.", message(content=None, reasoning="hmm")),
            ("no text answer, because it hit the limit of 128", lambda p: self.fake.completion(
                p, finish_reason="length", message={"role": "assistant", "content": None})),
            ("a refusal", message(refusal="no")),
            ("a tool call", message(tool_calls=[{"id": "1"}])),
            ("finish reason is not", lambda p: self.fake.completion(p, finish_reason="content_filter")),
            ("a tool call", lambda p: self.fake.completion(
                p, finish_reason=None, message={"role": "assistant", "content": "", "tool_calls": [{"id": "1"}]})),
            ("a refusal", lambda p: self.fake.completion(
                p, finish_reason=None, message={"role": "assistant", "content": "x", "refusal": "no"})),
            ("not a chat completion", lambda p: dict(self.fake.completion(
                p, finish_reason=None, message={"role": "", "content": ""}), error={"message": "x"}, object="error")),
            ("inconsistent_native_finish", lambda p: self.fake.completion(
                p, finish_reason=None, native_finish_reason="stop")),
            ("token counts", lambda p: dict(self.fake.completion(p), usage={
                "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0})),
            ("stop_reason whose meaning", lambda p: self.fake.completion(p, stop_reason="user")),
            ("exactly one choice", lambda p: dict(self.fake.completion(p), choices=[])),
            ("token counts", lambda p: dict(self.fake.completion(p), usage={"completion_tokens": 0})),
            ("model name or id", lambda p: dict(self.fake.completion(p), model=None)),
            ("cannot be read as JSON", lambda p: b"[" * 100000),
            ("cannot be read as JSON", lambda p: b"[]"),
            ("the form of a chat completion", lambda p: self.fake.completion(p, message={
                "role": "assistant", "content": "\ud800"})),
        )
        for number, (reason, reply) in enumerate(cases, 1):
            with self.subTest(reason=reason):
                self.fake.special[number] = lambda r, p, reply=reply: r.reply(200, reply(p))
                self.assertIn(reason, self.refused())
                self.assertFalse(self.partial.exists())

    def test_nothing_is_sent_for_a_run_that_cannot_work(self):
        live = self.work / "live.json"
        cases = [(["--min-passed", 9], "invalid_minimum"), (["--fail-on-regression"], "baseline_required"),
                 (["--baseline", self.work / "no.json"], "--baseline: file not found"),
                 (["--baseline", self.tasks], "--baseline: this file is not a record. Give the file that an earlier run"),
                 (["--save", self.tasks], "--save: the target already exists"),
                 (["--save", self.answers], "two outputs have the same name"),
                 (["--junit", str(self.answers) + ".partial"], "two outputs have the same name"),
                 (["--key-env", "QC_NOT_SET"], "not set or is empty"),
                 (["--max-tokens", 0], "--max-tokens"), (["--timeout", "x"], "--timeout")]
        screen = doctor.load(ROOT, "text_screen")
        source = {"type": "llama.cpp", "decode": dict(screen.DEFAULTS), **{k: "a" * 64 for k in screen.LIVE_DIGESTS}}
        rows = [{"id": t["id"], "answer": "x", "finish_reason": "stop", "prompt_tokens": 1, "completion_tokens": 1}
                for t in TASKS]
        source["prompt_lengths_sha256"] = screen.sha(screen.canonical([1, 1, 1]))
        live.write_bytes(screen.canonical(screen.make_record(screen.sha(self.tasks.read_bytes()), source, rows)))
        cases.append((["--baseline", live], "incompatible_sources"))
        for args, reason in cases:
            with self.subTest(args=args):
                line = self.refused(*args)
                self.assertIn(reason, line)
        self.tasks.write_text('{"id": "a"}\n')
        self.assertIn("--tasks: task line 1: missing or invalid prompt.", self.refused())
        self.assertEqual(self.fake.server.seen, [])

    def test_a_second_value_for_an_option_is_refused(self):
        for option, one, two in (("--min-passed", 3, 1), ("--model", None, "b"), ("--url", None, "http://127.0.0.1:1"),
                                 ("--tasks", None, "b"), ("--max-tokens", 5, 6), ("--expect-model", "a", "b"),
                                 ("--save-answers", None, "b"), ("--key-env", "A", KEY)):
            first = [] if one is None else [option, one]
            self.assertIn("%s is given twice with different values" % option, self.refused(*first, option, two))
        self.assertEqual(self.fake.server.seen, [])
        code, out, _ = self.ask("--min-passed", 2, "--min-passed", 2)
        self.assertEqual((code, json.loads(out)["minimum_passed"]), (0, 2))

    def test_expected_model_is_compared_with_the_first_reply(self):
        line = self.refused("--expect-model", "zzz")
        self.assertIn("the replies name the model 'served-q4' and not the one in --expect-model", line)
        self.assertEqual((self.fake.count, list(self.files())), (1, ["tasks.jsonl"]))
        self.fake.special[3] = lambda r, p: r.reply(200, b"{")
        self.refused()
        self.assertIn("not the one in --expect-model", self.refused("--expect-model", "zzz"))
        self.assertEqual(self.fake.count, 3)

    def test_a_refusal_by_the_screen_is_explained(self):
        def screen(*_):
            raise SystemExit(2)
        with mock.patch.object(cli, "run_script", side_effect=screen):
            code, _, err = self.ask()
        self.assertEqual((code, self.answers.exists()), (2, True))
        self.assertIn("the text screen refused the saved answers or its options. The reason is on stdout", err)

    def test_unwritable_place(self):
        self.assertIn("--save-answers: the parent folder", self.refused(answers=self.work / "no" / "a.jsonl"))
        with mock.patch.object(cli, "inside", return_value=True), \
                mock.patch.object(cli, "find_root", return_value=(ROOT, True)):
            self.assertIn("refusing to write inside the installed package", self.refused())
        with mock.patch.object(cli, "find_root", return_value=(None, False)):
            self.assertIn("bundled scripts are missing", self.ask()[2])
        self.assertEqual(self.fake.server.seen, [])


class ResumeTests(EndpointCase):
    def stop_after(self, count):
        self.fake.special[self.fake.count + count + 1] = lambda r, p: r.reply(200, b"{")
        return self.refused()

    def test_a_stopped_run_continues_without_asking_again(self):
        self.stop_after(1)
        self.assertEqual([len(self.partial.read_bytes().splitlines()), self.fake.count], [2, 2])
        # The unfinished file can never pass for a full set of answers.
        self.assertEqual(self.call("text", "--tasks", self.tasks, "--answers", self.partial)[0], 2)
        code, out, err = self.ask()
        self.assertEqual((code, json.loads(out)["passed"]), (0, 2), err)
        self.assertIn("continuing, 1 of 3 answers are already saved", err)
        self.assertEqual([r["body"]["messages"][-1]["content"] for r in self.fake.chats()],
                         [TASKS[i]["prompt"] for i in (0, 1, 1, 2)])
        self.assertTrue(json.loads(self.record.read_text())["continued"])
        self.assertFalse(self.partial.exists())
        other = self.work / "other.jsonl"
        self.ask(answers=other)
        self.assertEqual(other.read_bytes(), self.answers.read_bytes())

    def test_ctrl_c_and_a_half_written_line(self):
        def stop(request, prompt):
            raise ConnectionResetError
        self.fake.special[2] = stop
        with mock.patch.object(endpoint.Server, "ask", autospec=True, side_effect=[
                (json.dumps(self.fake.completion(TASKS[0]["prompt"])).encode(), ""), KeyboardInterrupt]):
            code, out, err = self.ask()
        self.assertEqual((code, out), (130, ""))
        self.assertIn("stopped. 1 of 3 answers are saved in the .partial file. Run the same command again", err)
        with open(self.partial, "ab") as stream:
            stream.write(b'{"id": "code", "ans')
        self.assertEqual(self.ask()[0], 2)  # the special reply cuts the connection
        self.assertEqual(self.ask()[0], 0)

    def test_other_settings_are_refused(self):
        self.stop_after(1)
        before, count = self.partial.read_bytes(), len(self.fake.server.seen)
        text = self.tasks.read_text()
        self.assertIn("answers for another --max-tokens", self.refused("--max-tokens", 99))
        self.assertIn("answers for another seed setting", self.refused("--no-seed"))
        self.assertIn("answers for another --model", self.refused(model="another"))
        self.assertIn("answers for another --url", self.refused(url=self.fake.origin + "/other"))
        self.tasks.write_text(text + "\n".join([json.dumps(dict(TASKS[2], id="new")), ""]))
        self.assertIn("answers for another --tasks file", self.refused())
        self.assertEqual((self.partial.read_bytes(), len(self.fake.server.seen)), (before, count))

    def test_another_model_is_refused(self):
        self.stop_after(1)
        self.fake.model = "served-q2"
        line = self.refused()
        self.assertIn("the model name in the replies changed from 'served-q4' to 'served-q2' at task 2 of 3", line)
        self.assertNotIn("Run the same command again", line)
        self.assertNotIn(b"served-q2", self.partial.read_bytes())

    def test_another_model_midway(self):
        def switch(request, prompt):
            self.fake.model = "served-q2"
            request.reply(200, self.fake.completion(prompt))
        self.fake.special[3] = switch
        self.assertIn("changed from 'served-q4' to 'served-q2' at task 3 of 3", self.refused())
        self.assertEqual(self.fake.count, 3)

    def test_another_build_of_the_server_midway(self):
        for number, build in ((1, "b1"), (2, "b2")):
            self.fake.special[number] = lambda r, p, b=build: r.reply(200, dict(self.fake.completion(p),
                                                                                system_fingerprint=b))
        self.assertIn("the system fingerprint in the replies changed from 'b1' to 'b2'", self.refused())

    def test_same_name_with_another_digest(self):
        def tags(digest):
            self.fake.pages = {"/api/version": {"version": "0.1"},
                               "/api/tags": {"models": [{"name": "served-q4", "digest": digest * 64}]}}
        tags("a")
        self.stop_after(1)
        tags("b")
        count = self.fake.count
        self.assertIn("the server reported another model digest", self.refused())
        self.assertEqual(self.fake.count, count)
        self.partial.unlink()

        def pull(request, prompt):
            tags("c")
            request.reply(200, self.fake.completion(prompt))
        self.fake.special[self.fake.count + 3] = pull  # with the last answer
        self.assertIn("the server reported another model digest", self.refused())

    def tags(self, digest, **more):
        return {"/api/version": {"version": "0.1"},
                "/api/tags": {"models": [dict({"name": "served-q4", "digest": digest * 64}, **more)]}}

    def test_a_server_that_no_longer_describes_itself(self):
        self.fake.pages = self.tags("a")
        self.stop_after(1)
        saved, count = self.partial.read_bytes(), self.fake.count
        self.fake.pages = {"/v1/models": {"data": []}}
        line = self.refused()
        self.assertIn("the server no longer reports what it did when the run began: model, model digest, software, version. "
                      "No task was sent.", line)
        self.assertEqual((self.fake.count, self.partial.read_bytes()), (count, saved))
        self.fake.pages = self.tags("a")  # the same server is back
        self.assertEqual(self.ask()[0], 0)
        self.assertIn("a" * 64, self.record.read_text())

    def test_a_server_that_changes_during_the_answers(self):
        """Going back to the first server afterwards must not turn the mixed answers into a good run."""
        for old, new, words in ((self.tags("a"), {}, "no longer reports"), (self.tags("a"), self.tags("b"), "another model digest"),
                                ({}, self.tags("a"), "reported nothing about itself when the run began and now says that "
                                 "it is 'Ollama'")):
            with self.subTest(words=words):
                def switch(request, prompt, new=new):
                    self.fake.pages = new
                    request.reply(200, self.fake.completion(prompt))
                self.fake.pages = old
                self.fake.special[self.fake.count + 3] = switch
                self.assertIn(words, self.refused())
                self.fake.pages = old
                self.assertIn("the server changed during the run that wrote the .partial file", self.refused())
                self.partial.unlink()

    def test_a_fact_that_a_resumed_run_sees_first_must_not_change(self):
        self.fake.pages = {"/api/version": {"version": "0.1"}, "/api/tags": {"models": []}}
        self.stop_after(1)
        saved = self.partial.read_bytes()
        for new, words in ((self.tags("b"), "another model digest since the run began: '%s', then '%s'" % ("a" * 64, "b" * 64)),
                           ({"/api/version": {"version": "0.1"}, "/api/tags": {"models": []}}, "no longer reports")):
            with self.subTest(words=words):
                def switch(request, prompt, new=new):
                    self.fake.pages = new
                    request.reply(200, self.fake.completion(prompt))
                self.fake.pages = self.tags("a")
                self.fake.special[self.fake.count + 2] = switch
                line = self.refused()
                self.assertIn(words, line)
                self.assertIn("The answers can be mixed", line)
                self.fake.pages = self.tags("a")
                self.assertIn("the server changed during the run that wrote the .partial file", self.refused())
                self.partial.write_bytes(saved)
        self.assertEqual(self.ask()[0], 0)  # the same digest at both ends
        reported = json.loads(self.record.read_text())["reported"]
        self.assertEqual(reported["server_only_at_the_end"], {"model": "served-q4", "model_digest": "a" * 64})

    def test_a_fact_that_one_resumed_run_sees_is_compared_in_the_next(self):
        self.fake.pages = {"/api/version": {"version": "0.1"}, "/api/tags": {"models": []}}
        self.stop_after(1)
        self.fake.pages = self.tags("a")
        self.stop_after(1)
        saved, count = self.partial.read_bytes(), self.fake.count
        self.assertEqual(len(saved.splitlines()), 4)  # the header, two answers and the new facts
        self.fake.pages = self.tags("b")
        self.assertIn("another model digest since the run began: '%s', then '%s'. No task was sent" % ("a" * 64, "b" * 64),
                      self.refused())
        self.assertEqual((self.fake.count, self.partial.read_bytes()), (count, saved))
        self.fake.pages = self.tags("a")
        code, out, err = self.ask()
        self.assertEqual((code, json.loads(out)["passed"]), (0, 2), err)
        self.assertIn("continuing, 2 of 3 answers", err)
        self.assertEqual(json.loads(self.record.read_text())["reported"]["server_only_at_the_end"],
                         {"model": "served-q4", "model_digest": "a" * 64})

    def test_facts_that_appear_later_are_kept_apart(self):
        """llama-server as a router describes a model only once it is loaded."""
        row = {"id": "served-q4", "owned_by": "llamacpp"}
        self.fake.pages = {"/v1/models": {"data": [row]}, "/props": {"role": "router", "model_path": "none"}}

        def loaded(request, prompt):
            self.fake.pages["/v1/models"] = {"data": [dict(row, meta={"ftype": "Q4_K - Medium"})]}
            request.reply(200, self.fake.completion(prompt))
        self.fake.special[1] = loaded
        code, _, err = self.ask()
        self.assertEqual(code, 0, err)
        self.assertIn("reported only after the answers: quantization", err)
        reported = json.loads(self.record.read_text())["reported"]
        self.assertEqual(reported["server"], {"software": "llama.cpp", "model": "served-q4"})
        self.assertEqual(reported["server_only_at_the_end"], {"quantization": "Q4_K - Medium"})

    def router(self, **meta):
        """The pages of llama-server as a router. Without meta the model is not loaded."""
        row = {"id": "served-q4", "owned_by": "llamacpp"}
        return {"/v1/models": {"data": [dict(row, meta=meta) if meta else row]}, "/props": {"role": "router"}}

    def answer_with(self, pages):
        """The next answer comes with other pages, as if the router had loaded the model for it."""
        def reply(request, prompt):
            self.fake.pages = pages
            request.reply(200, self.fake.completion(prompt))
        self.fake.special[self.fake.count + 1] = reply

    def test_a_router_that_unloaded_the_model_between_two_runs(self):
        """The first run began without the model loaded, so a later run can begin like that too. Its first answer decides."""
        self.fake.pages = self.router()
        self.stop_after(1)
        self.fake.pages = self.router(ftype="Q4_K")
        self.stop_after(1)
        saved = self.partial.read_bytes()
        gone = "the server no longer reports what it first reported when the run was continued: quantization."
        for after, words in ((self.router(ftype="Q2_K"), "another quantization since the run began: 'Q4_K', then 'Q2_K'"),
                             (self.router(), gone)):
            with self.subTest(words=words):
                self.fake.pages = self.router()
                self.answer_with(after)
                line = self.refused()
                self.assertIn(words, line)
                self.assertIn("The answer to task 3 of 3 was not saved. Run the same command again with the server as it was", line)
                self.assertEqual(self.partial.read_bytes(), saved)
        self.fake.pages = self.router()
        self.answer_with(self.router(ftype="Q4_K"))
        code, _, err = self.ask()
        self.assertEqual(code, 0, err)
        self.assertIn("endpoint: not reported now, as at the start of the run: quantization. This must be back with the same "
                      "value after the next answer, or that answer is not saved\n", err)
        self.assertIn("first reported when the run was continued, after a part of the answers: quantization\n", err)
        self.assertNotIn("only after the answers", err)
        self.assertEqual(json.loads(self.record.read_text())["reported"]["server_only_at_the_end"], {"quantization": "Q4_K"})

    def test_a_swap_behind_an_unloaded_router_leaves_no_answer(self):
        """The swapped server would give one answer, the run stops, and the first server comes back."""
        self.fake.pages = self.router()
        self.stop_after(1)
        self.fake.pages = self.router(ftype="Q4_K")
        self.stop_after(0)
        saved = self.partial.read_bytes()
        self.fake.pages = self.router()
        self.answer_with(self.router(ftype="Q2_K"))
        self.assertIn("another quantization since the run began: 'Q4_K', then 'Q2_K'. The answer to task 2 of 3 was not saved",
                      self.refused())
        self.assertIn("another quantization since the run began: 'Q4_K', then 'Q2_K'. No task was sent", self.refused())
        self.assertEqual(self.partial.read_bytes(), saved)
        self.fake.pages, count = self.router(ftype="Q4_K"), self.fake.count
        self.assertEqual(self.ask()[0], 0)
        self.assertEqual([r["body"]["messages"][-1]["content"] for r in self.fake.chats()[count:]],
                         [t["prompt"] for t in TASKS[1:]])  # task 2 was asked again

    def test_a_confirmed_run_that_stops_can_be_continued(self):
        """The reading after the first new answer can also bring a new fact. The next run compares it."""
        self.fake.pages = self.router()
        self.stop_after(1)
        self.fake.pages = self.router(ftype="Q4_K")
        self.stop_after(0)
        self.fake.pages = self.router()
        self.answer_with(self.router(ftype="Q4_K", n_ctx=4096))
        self.fake.special[self.fake.count + 2] = lambda r, p: r.reply(200, b"{")
        self.assertIn("2 of 3 answers are saved", self.refused())
        saved = self.partial.read_bytes()
        self.assertIn(b'{"server_facts":{"context_length":4096}}\n', saved)
        self.fake.pages = self.router(ftype="Q4_K", n_ctx=512)
        self.assertIn("another context length since the run began: 4096, then 512. No task was sent", self.refused())
        self.assertEqual(self.partial.read_bytes(), saved)
        self.fake.pages = self.router(ftype="Q4_K", n_ctx=4096)
        code, _, err = self.ask()
        self.assertEqual(code, 0, err)
        self.assertIn("continued, after a part of the answers: context length, quantization\n", err)

    def test_a_missing_fact_stops_a_run_that_has_nothing_left_to_ask(self):
        """No new answer can bring the fact back, so the saved answers wait for the server as it was."""
        self.fake.pages = self.router()
        self.stop_after(1)
        self.fake.pages = self.router(ftype="Q4_K")
        with mock.patch.object(endpoint.Run, "finish", side_effect=KeyboardInterrupt):
            self.assertEqual(self.ask()[0], 130)
        saved, count = self.partial.read_bytes(), self.fake.count
        self.fake.pages = self.router()
        self.assertIn("the server no longer reports what it first reported when the run was continued: quantization. "
                      "No task was sent. Run the same command again with the server as it was", self.refused())
        self.assertEqual((self.partial.read_bytes(), self.fake.count), (saved, count))
        self.fake.pages = self.router(ftype="Q4_K")
        self.assertEqual(self.ask()[0], 0)
        self.assertEqual(self.fake.count, count)

    def test_facts_read_before_and_after_the_answers_of_a_continued_run(self):
        self.fake.pages = self.router()
        self.stop_after(1)
        self.fake.pages = self.router(ftype="Q4_K")
        self.answer_with(self.router(ftype="Q4_K", n_ctx=4096))
        code, _, err = self.ask()
        self.assertEqual(code, 0, err)
        self.assertIn("endpoint: reported only after the answers: context length\n", err)
        self.assertIn("first reported when the run was continued, after a part of the answers: quantization\n", err)
        self.assertEqual(json.loads(self.record.read_text())["reported"]["server_only_at_the_end"],
                         {"quantization": "Q4_K", "context_length": 4096})

    def test_a_page_that_fails_for_a_moment(self):
        """llama-server answers 503 while it loads. Another page error is read once more before the run stops."""
        self.fake.pages, plain, failures = self.tags("a"), self.fake.answer, {1: 503, 2: 503, 6: 500}

        def answer(request, seen):
            if seen["path"] == "/api/tags":
                self.reads += 1
                if self.reads in failures:
                    return request.reply(failures[self.reads])
            return plain(request, seen)
        self.reads, self.fake.server.answer = 0, answer
        code, _, err = self.ask()
        self.assertEqual((code, self.reads), (0, 4), err)
        self.assertEqual(err.count("HTTP 503 for /api/tags. Asking again"), 2)
        code, _, err = self.ask(answers=self.work / "b.jsonl")
        self.assertEqual((code, self.reads), (0, 7), err)

    def test_a_second_run_with_the_same_name_is_refused(self):
        other = self.serve()
        other.model = "served-q2"
        env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
        found = []

        def start_other(request, prompt):
            found.append(subprocess.run(
                [sys.executable, "-B", "-m", "llm_quantcheck", "endpoint", "--tasks", str(self.tasks), "--url", other.url,
                 "--model", "served-q2", "--save-answers", str(self.answers)], env=env, capture_output=True, text=True,
                timeout=60))
            request.reply(200, self.fake.completion(prompt))
        self.fake.special = {1: start_other, 3: start_other}
        code, _, err = self.ask()
        self.assertEqual(code, 0, err)
        for proc in found:
            self.assertEqual((proc.returncode, proc.stdout), (2, ""))
            self.assertIn("another run is using this name for --save-answers", proc.stderr)
        self.assertEqual((len(found), other.server.seen), (2, []))
        record = json.loads(self.record.read_text())
        self.assertEqual(record["answers_sha256"], hashlib.sha256(self.answers.read_bytes()).hexdigest())
        self.assertEqual(record["reported"]["reply_model"], "served-q4")
        self.assertFalse(self.partial.exists())

    def test_files_that_appear_during_a_run_are_kept(self):
        for path in (self.answers, self.record):
            def plant(request, prompt, path=path):
                path.write_text("of somebody else")
                request.reply(200, self.fake.completion(prompt))
            self.fake.special[self.fake.count + 3] = plant
            code, _, err = self.ask()
            self.assertEqual(code, 2)
            self.assertIn("already exists", err)
            self.assertEqual(sorted(self.files()), sorted(["tasks.jsonl", self.partial.name, path.name]))
            self.assertEqual(path.read_text(), "of somebody else")
            path.unlink()
            self.partial.unlink()

    def test_a_stop_between_the_two_files(self):
        self.stop_after(2)
        write = doctor.load(ROOT, "text_screen").write_once

        def stop(path, data):
            if path == self.answers:
                raise KeyboardInterrupt
            write(path, data)
        with mock.patch.object(doctor.load(ROOT, "text_screen"), "write_once", side_effect=stop):
            self.assertEqual(self.ask()[0], 130)
        self.assertEqual((self.record.exists(), self.answers.exists()), (True, False))
        count = self.fake.count
        code, _, err = self.ask()
        self.assertEqual((code, self.fake.count), (0, count), err)

    def test_a_file_of_the_user_named_partial_is_left_alone(self):
        for text in ("my own notes, no newline at end", "note 1\nnote 2\nlast line without newline", "{}\nrest", "{\n"):
            self.partial.write_text(text)
            self.assertIn("not from this command. It was not changed", self.refused())
            self.assertEqual(self.partial.read_text(), text)
        self.assertEqual(self.fake.server.seen, [])

    def test_a_header_without_answers_is_started_over(self):
        self.stop_after(1)
        head, _, _ = self.partial.read_bytes().partition(b"\n")
        for number, data in enumerate((b"", head[:9], head[:-5], head + b"\n", head + b'\n{"id": "qu')):
            self.answers = self.work / ("%d.jsonl" % number)
            partial = Path(str(self.answers) + ".partial")
            partial.write_bytes(data)
            code, out, err = self.ask()
            self.assertEqual((code, json.loads(out)["passed"], partial.exists()), (0, 2, False), err)

    def test_files_that_are_in_the_way(self):
        self.assertEqual(self.ask()[0], 0)
        before = self.files()
        code, out, err = self.ask()
        self.assertEqual((code, out), (2, ""))
        self.assertIn("the file already exists", err)
        self.assertEqual(self.files(), before)
        self.answers.unlink()
        self.assertIn("a .run.json file with this name already exists", self.ask()[2])
        self.record.unlink()
        for text in ("{}\n{}\n", "x\ny\n", '{"schema": "%s"}\n{}\n' % endpoint.SCHEMA, "[]\n[]\n"):
            self.partial.write_text(text)
            self.assertIn("the .partial file is damaged", self.refused())

    def test_a_changed_saved_answer_is_not_accepted(self):
        self.stop_after(2)
        self.partial.write_bytes(self.partial.read_bytes().replace(b'"answer":"BILLING"', b'"answer":"other"'))
        self.assertIn("the .partial file is damaged", self.refused())

    @unittest.skipIf(os.name == "nt", "links need extra rights on Windows")
    def test_planted_link_is_not_followed(self):
        target = self.work / "target"
        target.write_text("precious")
        self.partial.symlink_to(target)
        self.assertIn("taken by a link", self.refused())
        self.assertEqual(target.read_text(), "precious")


class IdentityTests(EndpointCase):
    def reported(self, model="served-q4"):
        code, _, err = self.ask(model=model)
        self.assertEqual(code, 0, err)
        self.assertIn("reported by the server, not verified: model='served-q4'", err)
        gets = [r["path"] for r in self.fake.server.seen if r["method"] == "GET"]
        self.assertEqual(gets[:len(gets) // 2], gets[len(gets) // 2:])  # before and after the answers
        return json.loads(self.record.read_text())["reported"]["server"], gets[:len(gets) // 2]

    def test_llama_server(self):
        self.fake.pages = {
            "/v1/models": {"data": [{"id": "served-q4", "owned_by": "llamacpp", "created": 1,
                                     "meta": {"n_ctx": 4096, "size": 77, "ftype": "Q4_K - Medium"}}]},
            "/props": {"model_path": "/Users/somebody/private/m-q4.gguf", "model_ftype": "Q4_K - Medium",
                       "build_info": "b1-abc", "chat_template": "T"}}
        facts, pages = self.reported(model="any name")
        self.assertEqual(facts, {"software": "llama.cpp", "version": "b1-abc", "model": "served-q4", "model_file": "m-q4.gguf",
                                 "quantization": "Q4_K - Medium", "size": 77, "context_length": 4096,
                                 "chat_template_sha256": hashlib.sha256(b"T").hexdigest()})
        self.assertEqual(pages, ["/v1/models", "/props"])
        self.assertNotIn(b"somebody", b"".join(self.files().values()))

    def test_ollama(self):
        row = {"name": "served-q4:latest", "digest": "d" * 64, "size": 5, "modified_at": "x",
               "details": {"quantization_level": "Q4_K_M"}}
        self.fake.pages = {"/v1/models": {"data": [{"id": "served-q4:latest", "owned_by": "library"}]},
                           "/api/version": {"version": "0.40.25"},
                           "/api/tags": {"models": [{"name": "other", "digest": "e" * 64}, row]}}
        facts, pages = self.reported()
        self.assertEqual(facts, {"software": "Ollama", "version": "0.40.25", "model": "served-q4:latest", "size": 5,
                                 "model_digest": "d" * 64, "quantization": "Q4_K_M"})
        self.assertEqual(pages, ["/v1/models", "/api/version", "/api/tags"])

    def test_a_model_that_runs_elsewhere_is_named(self):
        self.fake.pages = {"/api/version": {"version": "1"}, "/api/tags": {"models": [
            {"name": "served-q4", "remote_host": "https://elsewhere.test"}]}}
        err = self.ask()[2]
        self.assertIn("passes this model's prompts on to https://elsewhere.test", err)

    def test_vllm(self):
        self.fake.pages = {"/v1/models": {"data": [{"id": "served-q4", "owned_by": "vllm", "root": "maker/model-AWQ",
                                                    "max_model_len": 2048}]}, "/version": {"version": "0.35.0"}}
        facts, pages = self.reported()
        self.assertEqual(facts, {"software": "vLLM", "version": "0.35.0", "model": "served-q4",
                                 "model_file": "maker/model-AWQ", "context_length": 2048})
        self.assertEqual(pages, ["/v1/models", "/version"])

    def test_unknown_and_odd_servers(self):
        for number, page in enumerate(([], {"data": "x"}, {"data": [1, {"id": 5, "owned_by": []}]}, b"<html>",
                                       {"data": [{"id": "served-q4", "owned_by": "llamacpp", "meta": 3}]})):
            self.fake.pages = {p: page for p in ("/v1/models", "/props", "/api/version", "/api/tags", "/version")}
            code, _, err = self.ask(answers=self.work / ("%d.jsonl" % number))
            self.assertEqual(code, 0, err)

    def test_the_replies_name_another_model(self):
        self.assertIn("asked for model 'alias', the replies name 'served-q4'", self.ask(model="alias")[2])


class PrivacyTests(EndpointCase):
    def test_the_key_goes_only_to_the_endpoint(self):
        code, _, err = self.ask("--key-env", "QC_TEST_KEY")
        self.assertEqual(code, 0, err)
        self.assertEqual({r["key"] for r in self.fake.server.seen}, {"Bearer " + KEY})
        self.assertNotIn(KEY.encode(), b"".join(self.files().values()))

    def test_a_redirect_is_not_followed(self):
        second = self.serve()
        for code in (301, 302, 303, 307, 308):
            self.fake.server.answer = lambda r, seen, code=code: r.reply(
                code, headers=[("Location", second.origin + seen["path"])])
            line = self.refused("--key-env", "QC_TEST_KEY")
            self.assertIn("redirects to another address (HTTP %d)" % code, line)
        self.assertEqual(second.server.seen, [])  # neither the key nor a prompt
        self.assertEqual({r["key"] for r in self.fake.server.seen}, {"Bearer " + KEY})

    def test_a_reply_or_page_that_repeats_the_key_is_not_saved(self):
        self.fake.special[2] = lambda r, p: r.reply(200, dict(self.fake.completion(p), debug={"x": ["Bearer " + KEY]}))
        self.assertIn("repeats the key", self.refused("--key-env", "QC_TEST_KEY"))
        self.assertNotIn(KEY.encode(), b"".join(self.files().values()))
        self.partial.unlink()
        self.fake.pages = {"/v1/models": {"data": [{"id": "served-q4", "owned_by": "vllm", "root": KEY}]}}
        self.assertIn("repeats the key", self.refused("--key-env", "QC_TEST_KEY"))
        self.fake.pages = {}
        with mock.patch.dict(os.environ, QC_TEST_KEY="EMPTY"):  # a usual placeholder
            self.fake.model = "EMPTY-model"
            self.assertEqual(self.ask("--key-env", "QC_TEST_KEY")[0], 0)

    def test_a_proxy_for_another_machine_is_named(self):
        proxy = self.serve()
        proxy.prefix = "http://models.example.invalid"
        settings = dict(http_proxy="http://user:secret@" + proxy.origin[len("http://"):], NO_PROXY="", no_proxy="")
        with mock.patch.dict(os.environ, settings):
            code, _, err = self.ask("--allow-http", "--key-env", "QC_TEST_KEY", url="http://models.example.invalid/v1")
            self.assertEqual(code, 0, err)
            self.assertIn("requests go through the proxy 127.0.0.1 from your settings, which can read the prompts and the key",
                          err)
            self.assertNotIn("secret", err)
            self.assertIsNone(endpoint.read_proxy("https://models.example.invalid/v1"))
        self.assertEqual(len(proxy.chats()), 3)
        with mock.patch.dict(os.environ, https_proxy="p.example.invalid:3128", NO_PROXY="a.invalid", no_proxy="a.invalid"):
            self.assertEqual(endpoint.read_proxy("https://b.invalid/v1"), "p.example.invalid")
            self.assertIsNone(endpoint.read_proxy("https://a.invalid/v1"))

    def test_a_key_in_the_wrong_place_is_not_repeated(self):
        for args in (["--key-env", KEY], ["--api-key", KEY], [KEY], ["--api-key=" + KEY]):
            self.assertNotIn(KEY, self.refused(*args))
        for url in ("http://user:%s@127.0.0.1/v1" % KEY, "http://127.0.0.1/v1?key=" + KEY, KEY, "http://[%s/" % KEY,
                    "ftp://127.0.0.1/" + KEY, "http://127.0.0.1:x%s/" % KEY):
            self.assertIn("--url", self.refused(url=url))
        self.assertIn("part of another option", self.refused("--key-env", "QC_TEST_KEY", model=KEY))
        with mock.patch.dict(os.environ, QC_TEST_KEY=KEY + "\nX: y"):
            self.assertIn("characters that a key cannot have", self.refused("--key-env", "QC_TEST_KEY"))
        self.assertEqual(self.fake.server.seen, [])

    def test_no_error_line_shows_the_value_of_an_option(self):
        for option in ("--max-tokens", "--timeout", "--min-passed"):
            for value in ([option, KEY], [option + "=" + KEY], [option, KEY + "\nnext line"]):
                self.assertNotIn(KEY, self.refused(*value))
        self.assertIn("--max-tokens needs a positive whole number below 1000000. Run", self.refused("--max-tokens", KEY))
        self.assertIn("--timeout needs a positive number below 1000000. Run", self.refused("--timeout", "-1"))
        self.assertIn("(arguments: --min-passed takes a whole number)", self.refused("--min-passed", "x"))
        for flag in ("--no-seed", "--allow-http", "--fail-on-regression"):
            self.assertIn(flag + " takes no value. Run", self.refused("%s=%s" % (flag, KEY)))
        self.assertNotIn(KEY, self.call("endpoint", "--help=" + KEY)[2])
        for option in ("--baseline", "--save", "--junit"):
            self.assertIn(option, self.refused(option, self.work / KEY / "x"))
        self.assertEqual(self.fake.server.seen, [])
        self.fake.special[1] = lambda r, p: r.reply(404)
        self.assertIn("Check --url and --model.", self.refused(model=KEY))
        self.assertIn("(HTTP 404)", self.refused(url=self.fake.origin + "/" + KEY))

    def test_http_to_another_machine_is_refused(self):
        with mock.patch.object(endpoint.Server, "send", side_effect=AssertionError("request")):
            for host in ("192.0.2.1", "models.example.com", "127.0.0.1.example.com", "[2001:db8::1]"):
                self.assertIn("--url uses http to another machine", self.refused(url="http://%s:8000/v1" % host))
            for host in ("0.0.0.0", "[::]"):
                self.assertIn("For a server on this machine use 127.0.0.1", self.refused(url="http://%s:8000/v1" % host))

    def test_another_machine_is_announced_before_the_first_prompt(self):
        with mock.patch.object(doctor.load(ROOT, "intoto"), "is_loopback", return_value=False):
            code, _, err = self.ask("--allow-http")
        self.assertEqual(code, 0, err)
        self.assertEqual(err.splitlines()[0],
                         "quantcheck endpoint: 127.0.0.1 is not this machine. The prompts of the tasks are sent there")
        self.assertNotIn("is not this machine", self.ask(answers=self.work / "b.jsonl")[2])

    def test_a_proxy_never_sees_requests_to_this_machine(self):
        proxy = self.serve()
        with mock.patch.dict(os.environ, HTTP_PROXY=proxy.origin, http_proxy=proxy.origin, NO_PROXY="", no_proxy=""):
            self.assertEqual(self.ask("--key-env", "QC_TEST_KEY")[0], 0)
        self.assertEqual(proxy.server.seen, [])


class HelpTests(EndpointCase):
    def test_help(self):
        code, out, err = self.call("endpoint", "--help")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("usage: quantcheck endpoint", out)
        self.assertIn("Needs a running model server:\n  endpoint ", self.call("--help")[1])
        self.assertEqual(self.call("endpoint")[0], 2)

    def test_the_documented_example_uses_real_options(self):
        options = {o for a in endpoint.build_parser()._actions for o in a.option_strings}
        for name in ("docs/cli.md", "docs/cli-reference.md"):
            guide = (ROOT / name).read_text(encoding="utf-8")
            section = guide.split("## Ask a running server", 1)[1].split("\n## ", 1)[0]
            used = set(re.findall(r"(?<![\w-])--[a-z][a-z-]+", section))
            self.assertGreater(len(used), 4)
            self.assertLessEqual(used - {"--tasks", "--answers", "--alias"}, options, name)  # --alias is for llama-server


if __name__ == "__main__":
    unittest.main()
