"""A stand-in for an OpenAI-compatible server that answers the bundled packs with made-up answers. It is not a model."""
import contextlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
import threading

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "src")]
from llm_quantcheck import packs  # noqa: E402
from pack_answers import PERFECT  # noqa: E402


def known_tasks():
    """Every pack task by its prompt, with the right answer."""
    found = {}
    for name, answers in PERFECT.items():
        for line in packs.path(name).read_text(encoding="utf-8").splitlines():
            task = json.loads(line)
            found[task["prompt"]] = task, answers[task["id"]]
    return found


def good(task, answer):
    return answer, "stop"


def broken(task, answer):
    """Like a build that leaks a template token, loops on some tasks and gives nothing on others."""
    number = sum(map(ord, task["id"])) % 4
    return [("", "stop"), ((answer + " ") * 40, "length"), (answer + "<|im_end|>", "stop"), (answer, "stop")][number]


def all_but(*ids):
    return lambda task, answer: ("I cannot say.", "stop") if task["id"] in ids else (answer, "stop")


# The made-up builds of the examples in docs/quick-reference.md and docs/sweep-reference.md.
DEMO = {"demo:f16": good, "demo:q8_0": good, "demo:q6_k": good, "demo:q5_k_m": good, "demo:q4_k_m": all_but("birds-left"),
        "demo:q4_0": all_but("birds-left"), "demo:q3_k_m": all_but("birds-left", "copy-code", "copy-count"),
        "demo:q2_k": broken}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def reply(self, code, data=None):
        body = b"" if data is None else json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def handle_any(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.server.seen.append((self.command, self.path, self.headers.get("Authorization")))
        with contextlib.suppress(ConnectionError):
            self.server.stand_in.answer(self, json.loads(body) if body else None)

    do_GET = do_POST = handle_any


class PackServer:
    """models: name -> function(task, right answer) -> (answer, finish reason), or None for HTTP 400.

    An answer can also be a dict with fields of the message. "key_header" is a header that must hold the bare key, and
    "token_field" the only name of the token limit that the server takes.
    """

    def __init__(self, models, key=None, pages=None, port=0, key_header=None, token_field=None):
        self.models, self.key, self.pages, self.tasks = models, key, pages or {}, known_tasks()
        self.key_header, self.token_field, self.bodies = key_header, token_field, []
        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.server.daemon_threads = True
        self.server.seen, self.server.stand_in = [], self
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        self.port = self.server.server_port
        self.url = "http://127.0.0.1:%d/v1" % self.port

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def chats(self):
        return sum(command == "POST" for command, _, _ in self.server.seen)

    def answer(self, request, body):
        name, value = (self.key_header, self.key) if self.key_header else ("Authorization", "Bearer %s" % self.key)
        if self.key and request.headers.get(name) != value:
            return request.reply(401)
        if request.path == "/v1/models":
            return request.reply(200, {"object": "list", "data": [{"id": m, "object": "model"} for m in self.models]})
        if body is None:
            page = self.pages.get(request.path)
            return request.reply(200 if page else 404, page)
        self.bodies.append(body)
        if self.token_field and set(body) & {"max_tokens", "max_completion_tokens"} != {self.token_field}:
            return request.reply(400, {"error": {"message": "Unsupported parameter. Use '%s' instead." % self.token_field}})
        maker = self.models.get(body["model"])
        if maker is None:
            return request.reply(404 if body["model"] not in self.models else 400)
        text, finish = maker(*self.tasks[body["messages"][-1]["content"]])
        return request.reply(200, {"object": "chat.completion", "id": "stand-in", "model": body["model"], "choices": [
            {"index": 0, "message": dict({"role": "assistant"}, **(text if isinstance(text, dict) else {"content": text})),
             "finish_reason": finish}]})
