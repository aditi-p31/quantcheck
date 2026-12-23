"""Ask a running OpenAI-compatible server the tasks, save its answers and score them with the unchanged text screen.

An endpoint hides the model file. Everything it says about itself is recorded as reported, not as verified.
"""
import argparse
import contextlib
import copy
import datetime
import hashlib
import http.client
import io
import json
import os
from pathlib import Path
import re
import socket
import tempfile
import threading
import time
import types
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
import urllib.request

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None
    import msvcrt

from llm_quantcheck import __version__, card, cli, doctor, signs
from llm_quantcheck.cli import note
from llm_quantcheck.hub import Hub, NoRedirect, Retry, safe_repository

TIMEOUT = 300  # seconds for one answer. A server may load the model first
PROBE_TIMEOUT = 10  # seconds for one page about the server
TRIES = 4  # requests for one answer if the server says HTTP 429 or 5xx
PAUSE = 2  # seconds before the second request, doubled each time
LONGEST_PAUSE = 60  # a server can ask for a pause with Retry-After
PROGRESS = 5  # seconds between two lines about the progress
LIMIT = 16 << 20  # bytes in one reply
SCORED_AS = "length"  # what the screen gets for an answer without a finish reason. It then scores "truncated"
KEY_LENGTH = 16  # a shorter key is a placeholder such as "EMPTY", which can be part of a normal reply
SCHEMA = "quantcheck.endpoint.v1"
HEAD = b'{"requested":{"max_tokens":'  # how every .partial file begins
FINISHED = {"finished": True}  # the last line of a .partial file whose answers get their final name now
FOLDER = "model_path_sha256"  # only compared, never shown: a folder can name a person
REPLACED = "the .partial file was replaced or removed, and these answers are not saved."
NOTICE = ("Answers from an endpoint. The model file was not seen and not verified. "
          "Everything under reported is what the server said about itself. "
          "Everything under requested was asked for, and a server can ignore it without saying so.")
SCREEN_OPTIONS = ("baseline", "min_passed", "fail_on_regression", "save", "junit", "expect_model")
SETTING_OPTIONS = {"tasks_sha256": "--tasks file", "url": "--url", "model": "--model", "max_tokens": "--max-tokens",
                   "seed": "seed setting", "temperature": "--temperature", "strip_thinking": "--strip-thinking setting",
                   "max_tokens_field": "--max-tokens-field"}
MAX_SEED, MAX_TEMPERATURE = 2147483647, 2
SEED_WORDS = "a whole number from 0 to %d" % MAX_SEED
TEMPERATURE_WORDS = "a number from 0 to %d with at most two decimals" % MAX_TEMPERATURE
KINDS = {"seed_number": SEED_WORDS, "temperature": TEMPERATURE_WORDS}  # what an option takes, for Parser.error
TOKEN_FIELDS = ("max_tokens", "max_completion_tokens")  # the names that examples/text/from_chat.py accepts
# Headers that the requests need for themselves.
OWN_HEADERS = {"accept", "accept-encoding", "connection", "content-length", "content-type", "host", "transfer-encoding",
               "user-agent"}
# What the reason codes of the scripts mean for a reply. Other codes are shown as they are.
REASONS = {
    "expected_chat_response": "it is not a chat completion",
    "expected_one_choice": "it does not have exactly one choice",
    "expected_assistant_text": "it has no text answer",
    "invalid_finish": "its finish reason is not stop, length or max_tokens",
    "invalid_service_label": "its model name or id is missing or not usable",
    "unexpected_response": "it holds an error, a refusal or a tool call",
    "inconsistent_chat_choice": "it holds an error, a refusal, a tool call or parts that disagree",
    "invalid_usage": "its token counts are not usable",
    "resolve_stop_reason": "it has a stop_reason whose meaning is not known",
    "incomplete_response": "it says that it is not complete",
}
NO_END = ("it has no finish reason and no text, so nothing shows that the model answered. A model that gives only empty "
          "tokens can cause this")
NO_END_REASONING = "it has no finish reason, and it has reasoning but no answer"
NO_END_OTHER = "it has no finish reason and no text. Its message holds something else, which this command cannot score"


class EndpointError(Exception):
    """A one-line reason why the run stopped.

    "again" is False if the same command cannot continue it, and None if the same reply is likely to come back. "change" is
    True if the same command cannot help before an option changes or the answers get a new name. "cause" and "target" are
    explained in reasons.py. quick and sweep read it.
    """

    def __init__(self, message, again=True, change=False):
        super().__init__(message)
        self.again, self.change = again, change


class Replaced(EndpointError):
    """Another program replaced or removed the .partial file, so what this run writes has no name any more."""

    def __init__(self):
        super().__init__(REPLACED + " Start again with a new name for --save-answers.", again=False, change=True)


class EndedWithoutText(EndpointError):
    """The server ended an answer and sent no text. Another try can hide that, so the run cannot be continued."""

    def __init__(self, message):
        super().__init__(message + " The task was not asked again, because another answer would hide this. The run cannot "
                         "be continued. Start again with a new name for --save-answers, if possible on a newly started "
                         "server.", again=False, change=True)


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_url(text):
    """Return (address of the chat page, address before /v1). Error lines never repeat the text: it can hold a secret."""
    try:
        parts = urlsplit(text)
        host, _ = parts.hostname, parts.port
    except ValueError:
        host = None
    if not host or parts.scheme not in ("http", "https") or not re.fullmatch("[!-~]+", text):
        raise EndpointError("--url is not usable. Use a form such as http://127.0.0.1:8080/v1")
    if parts.username is not None or parts.password is not None or "?" in text or "#" in text:
        raise EndpointError("--url must not hold a user name, a password, a query or a fragment. "
                            "For a key, use --key-env.")
    base = "%s://%s%s" % (parts.scheme, parts.netloc.lower(), parts.path.rstrip("/"))
    if base.endswith("/chat/completions"):
        base = base[:-len("/chat/completions")]
    elif not re.search(r"/v[0-9]+$", base):
        base += "/v1"
    return base + "/chat/completions", re.sub(r"/v[0-9]+$", "", base)


def read_key(name):
    """The key from the environment. The name is not repeated, because people paste the key itself there."""
    if name is None:
        return None
    key = os.environ.get(name, "").strip()
    if not key:
        raise EndpointError("--key-env takes the name of an environment variable that holds the key. "
                            "The one given is not set or is empty.")
    if not re.fullmatch("[!-~]+", key):
        raise EndpointError("the key in the variable of --key-env has characters that a key cannot have.")
    return key


def read_header(name):
    """Check the header name for the key. It is not repeated in an error line, because people paste the key there."""
    if name is not None and (not re.fullmatch("[A-Za-z][A-Za-z0-9-]{0,63}", name) or name.lower() in OWN_HEADERS):
        raise EndpointError("--key-header takes the name of a header, for example api-key. The one given cannot be used.")
    return name


def read_proxy(url):
    """The host of the proxy that urllib takes for this address from the environment or the system, or None."""
    parts = urlsplit(url)
    value = urllib.request.getproxies().get(parts.scheme)
    if not value or urllib.request.proxy_bypass(parts.netloc):
        return None
    try:
        return urlsplit(value if "://" in value else "//" + value).hostname or "of unknown name"
    except ValueError:
        return "of unknown name"


def text_or_none(value):
    """A short printable text from the server, a number, or None. Nothing else gets into the record."""
    if type(value) is int:
        return value
    return value if isinstance(value, str) and 0 < len(value) <= 500 and value.isprintable() else None


def file_name(value):
    """The last part of a local path in a model name. A Hub name such as OWNER/NAME stays whole."""
    if isinstance(value, str) and (value.startswith(("/", "~", ".")) or "\\" in value or re.match("[A-Za-z]:/", value)):
        value = re.split(r"[/\\]", value.rstrip("/\\"))[-1]
    return text_or_none(value)


def model_file(path, hub=False):
    """The last part of a path, because its folders can name a person or a client. With hub=True OWNER/NAME stays whole.

    The whole path goes along as a hash. Another folder is another file, also if the file name is the same.
    """
    if not isinstance(path, str) or not path:
        return {}
    name = path if hub and safe_repository(path) else re.split(r"[/\\]", path.rstrip("/\\"))[-1]
    return {"model_file": name, FOLDER: hashlib.sha256(path.encode("utf-8", "surrogatepass")).hexdigest()}


def public(facts):
    return {k: v for k, v in facts.items() if k != FOLDER}


def timed_out(exc):
    """True if the time for a request has passed. With an error number it was the system that gave up the connection."""
    reason = exc.reason if isinstance(exc, URLError) else exc
    # socket.timeout before Python 3.10 is no TimeoutError
    return (isinstance(reason, TimeoutError) or "timed out" in str(reason)) and getattr(reason, "errno", None) is None


def write_all(file, data):
    """Write to an open file at once. Nothing stays in a buffer that could still be written later."""
    while data:
        data = data[os.write(file, data):]
    os.fsync(file)


def check_place(option, path, write):
    """Try the last step now, with the real name in a new folder beside it. Later it could fail after paid requests."""
    try:
        with tempfile.TemporaryDirectory(dir=os.path.dirname(path) or ".") as folder:
            write(Path(folder, os.path.basename(path)), b"x")
    except OSError as exc:
        raise EndpointError("%s: a file with this name cannot be finished in this folder (%s). No task was sent. Give "
                            "another name or folder." % (option, exc.strerror or type(exc).__name__), again=None, change=True) from None


class Limit:
    """Ends one request when its time is up, also while the server sends its reply headers slowly.

    The timeout of a socket is for each read only. Finding the server, connecting and the start of https are not cut
    short: if they took too long, the request ends right after them.
    """

    def __init__(self, seconds):
        self.passed, self.sock = False, None
        self.timer = threading.Timer(seconds, self.end)
        self.timer.daemon = True

    def __enter__(self):
        self.timer.start()
        return self

    def __exit__(self, *_):
        self.timer.cancel()

    def end(self):
        self.passed = True
        if self.sock is not None:
            with contextlib.suppress(OSError):
                socket.socket.shutdown(self.sock, socket.SHUT_RDWR)  # wakes the read that is waiting

    def watch(self, sock):
        self.sock = sock
        if self.passed:
            raise TimeoutError


class Limited:
    """Gives the socket of each connection to the Limit of its request."""

    def do_open(self, http_class, req, **options):
        def connection(*args, **more):
            made = http_class(*args, **more)
            connect = made.connect

            def watched():
                connect()
                req.limit.watch(made.sock)
            made.connect = watched
            return made
        return super().do_open(connection, req, **options)


class LimitedHTTP(Limited, urllib.request.HTTPHandler):
    pass


class LimitedHTTPS(Limited, urllib.request.HTTPSHandler):
    pass


class Server:
    """Requests to one endpoint. No redirect is followed, so nothing is sent to another address.

    For another machine, a proxy from the environment is used as usual. collect() names it on stderr.
    """

    temperature_given = False  # True if --temperature can be changed to cure a refusal

    def __init__(self, url, key, timeout, local, key_header=None):
        self.url, self.root = read_url(url)
        self.key, self.timeout, self.key_header = key, timeout, key_header
        self.host = urlsplit(self.url).hostname
        self.reached = False  # True if the last request got a connection
        # A proxy from the environment must not get prompts that are meant for this machine.
        direct = [urllib.request.ProxyHandler({})] if local else []
        self.opener = urllib.request.build_opener(NoRedirect, LimitedHTTP, LimitedHTTPS, *direct)

    def send(self, url, payload=None, timeout=PROBE_TIMEOUT):
        """Return (body, content type)."""
        headers = {"User-Agent": "quantcheck/" + __version__, "Accept": "application/json", "Accept-Encoding": "identity"}
        if payload is not None:
            headers["Content-Type"] = "application/json"
            payload = json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(url, data=payload, headers=headers)
        if self.key:
            request.add_unredirected_header(*((self.key_header, self.key) if self.key_header else
                                              ("Authorization", "Bearer " + self.key)))
        end = time.monotonic() + timeout
        with Limit(timeout) as request.limit:
            try:
                return self.read(request, timeout, end)
            except HTTPError:
                raise
            except (OSError, http.client.HTTPException, ValueError):
                if request.limit.passed:
                    raise TimeoutError from None
                raise
            finally:
                self.reached = request.limit.sock is not None

    def read(self, request, timeout, end):
        try:
            reply = self.opener.open(request, timeout=timeout)
        except HTTPError as exc:
            exc.start = ""
            with contextlib.suppress(OSError, http.client.HTTPException, ValueError):
                exc.start = exc.read(1 << 16).decode("utf-8", "replace")
            raise
        with reply:
            body = b""
            while True:
                block = reply.read1(1 << 16)
                body += block
                if not block:
                    break
                if len(body) > LIMIT:
                    raise EndpointError("the endpoint sent a reply that is too long.")
                if time.monotonic() > end:
                    raise TimeoutError
            length = reply.headers.get("Content-Length")
            if request.limit.passed or length is not None and length.isdigit() and len(body) < int(length):
                raise http.client.IncompleteRead(b"")
            return body, reply.headers.get("Content-Type") or ""

    def ask(self, payload, place):
        """One answer as raw bytes. Only HTTP 429 and 5xx are tried again, and not if the model repeated itself."""
        for attempt in range(1, TRIES + 1):
            try:
                return self.send(self.url, payload, self.timeout)
            except HTTPError as exc:
                with exc:
                    if exc.code != 429 and exc.code < 500:
                        raise self.refusal(exc) from None
                    if "token repeat limit reached" in exc.start:  # seen on Ollama 0.40.25
                        raise EndedWithoutText(
                            "the server ended the answer to %s because the model repeated one token (HTTP %d). It sent no "
                            "text, so there is nothing to score. With --max-tokens 99 or less the limit should end the answer "
                            "first, so that it is scored. Use the same limit for the baseline run." % (place, exc.code)
                        ) from None
                    pause = exc.headers.get("Retry-After", "").strip()
                pause = int(pause) if re.fullmatch("[0-9]{1,9}", pause) else PAUSE * 2 ** (attempt - 1)
                if pause > LONGEST_PAUSE:
                    raise EndpointError("the endpoint answered %s with HTTP %d and asks to wait %d seconds."
                                        % (place, exc.code, pause)) from None
                if attempt == TRIES:
                    raise EndpointError("the endpoint answered %s with HTTP %d, %d times in a row."
                                        % (place, exc.code, TRIES)) from None
                note("quantcheck endpoint: HTTP %d for %s. Asking again in %d s" % (exc.code, place, pause))
                time.sleep(pause)
            except (OSError, http.client.HTTPException, ValueError) as exc:
                if timed_out(exc):
                    raise EndpointError("no complete answer to %s within %g seconds. A longer --timeout can help."
                                        % (place, self.timeout)) from None
                if isinstance(exc, (http.client.HTTPException, ConnectionResetError)):
                    raise EndpointError("the connection was cut during the reply to %s." % place) from None
                raise self.unreachable(exc) from None

    @staticmethod
    def unreachable(exc):
        problem = Hub.unreachable(exc, "the host in --url")
        return EndpointError("cannot reach the host in --url (%s). Check that the server runs and that --url is right."
                             % type(exc.reason if isinstance(exc, URLError) else exc).__name__
                             if isinstance(problem, Retry) else str(problem))

    def refusal(self, exc):
        """One line for an HTTP error. The body is not shown, because it can repeat the prompt or the key."""
        if exc.code in (301, 302, 303, 307, 308):
            return EndpointError("the endpoint redirects to another address (HTTP %d). It was not followed, so that the "
                                 "key and the prompts stay here. Give the final address in --url." % exc.code, change=True)
        if exc.code in (401, 403):
            return EndpointError("the endpoint refused the key in the variable of --key-env (HTTP %d)." % exc.code
                                 if self.key else "the endpoint asks for a key (HTTP %d). Put it in an environment "
                                 "variable and give the name of that variable with --key-env." % exc.code, change="cause")
        if exc.code == 404:
            return EndpointError("the endpoint has no such page or model (HTTP 404). Check --url and --model. "
                                 "/v1 is added to an address that does not end in a version.", change="target")
        body = exc.start
        named = [w for w in ("max_tokens", "temperature", "seed", "system", "context") if re.search(r"\b%s\b" % w, body)]
        other = self.temperature_given and "temperature" in named
        return EndpointError("the endpoint refused the request (HTTP %d).%s%s%s%s" % (
            exc.code, " Its message mentions %s." % ", ".join(named) if named else "",
            " Without a seed: --no-seed." if "seed" in named else "",
            " Another temperature: --temperature." if other else "",
            " It asks for max_completion_tokens: --max-tokens-field max_completion_tokens."
            if "max_completion_tokens" in body else ""), change=bool({"seed", "max_tokens"} & set(named)) or other
            or "max_completion_tokens" in body or "cause")

    def page(self, path, first):
        """A JSON page of the server as an object, or {} if it has no such page. HTTP 429 and 503 are tried again.

        At the first reading of a run no failure that can pass counts as a missing page. Else the page would look like a
        change when it works after the answers. So the run stops here if the failure does not pass.
        """
        for attempt in range(1, TRIES + 1):
            try:
                data = json.loads(self.send(path)[0].decode("utf-8"))
                return data if isinstance(data, dict) else {}
            except HTTPError as exc:
                exc.close()
                # A server that knows no GET request at all says 501. That does not pass.
                if exc.code not in (429, 503) and not (first and exc.code >= 500 and exc.code != 501):
                    return {}
                failure, problem = exc, "HTTP %d" % exc.code
            except (OSError, http.client.HTTPException) as exc:
                if not first:
                    return {}
                if isinstance(exc, URLError) and not timed_out(exc):
                    raise self.unreachable(exc) from None
                failure, problem = exc, "no complete reply" if self.reached else "no connection"
            except (EndpointError, ValueError, RecursionError):
                return {}
            if attempt == TRIES:
                break
            pause = PAUSE * 2 ** (attempt - 1)  # llama-server says 503 on every page while it loads the model
            note("quantcheck endpoint: %s for %s. Asking again in %d s" % (problem, urlsplit(path).path, pause))
            time.sleep(pause)
        if not first:
            return {}
        if not self.reached:
            raise self.unreachable(failure)
        raise EndpointError("the server is not ready: %s for %s, %d times in a row. No task was sent. Try again when it is "
                            "ready." % (problem, urlsplit(path).path, TRIES))

    def facts(self, model, first=False):
        """What the server says about itself. Only GET requests, and only pages that change nothing.

        The model list names the kind of server for llama.cpp and vLLM. Ollama is known by its version page.
        first is True for the reading before the answers, see page().
        """
        def rows(page, name):
            found = page.get(name)
            return [r for r in found if isinstance(r, dict)] if isinstance(found, list) else []

        def inner(row, name):
            return row[name] if isinstance(row.get(name), dict) else {}

        listed = rows(self.page(self.url[:-len("/chat/completions")] + "/models", first), "data")
        own = [r for r in listed if r.get("id") == model]
        kind = {r.get("owned_by") for r in listed if isinstance(r.get("owned_by"), str)}
        found = {}
        if kind == {"llamacpp"}:
            row = (own or (listed if len(listed) == 1 else [{}]))[0]
            props, meta = self.page(self.root + "/props", first), inner(row, "meta")
            template = props.get("chat_template")
            found.update(software="llama.cpp", version=props.get("build_info"), model=row.get("id"),
                         **({} if props.get("role") == "router" else model_file(props.get("model_path"))),
                         quantization=props.get("model_ftype") or meta.get("ftype"), size=meta.get("size"),
                         context_length=meta.get("n_ctx"))
            if isinstance(template, str) and template:
                found["chat_template_sha256"] = hashlib.sha256(template.encode("utf-8", "replace")).hexdigest()
        elif "vllm" in kind:
            row = (own or [{}])[0]
            found.update(software="vLLM", version=self.page(self.root + "/version", first).get("version"), model=row.get("id"),
                         **model_file(row.get("root"), hub=True), context_length=row.get("max_model_len"))
        else:
            version = self.page(self.root + "/api/version", first).get("version")
            tags = self.page(self.root + "/api/tags", first) if version else {}
            if isinstance(tags.get("models"), list):
                own = [r for r in rows(tags, "models") if r.get("name") in (model, model + ":latest")]
                first = (own or [{}])[0]
                # One name can have a row for each runner. All their digests are kept.
                found.update(software="Ollama", version=version, model=first.get("name"),
                             model_digest=" ".join(sorted({str(r["digest"]) for r in own if r.get("digest")})),
                             quantization=inner(first, "details").get("quantization_level"), size=first.get("size"),
                             remote_host=first.get("remote_host"))
        clean = {k: text_or_none(v) for k, v in found.items() if text_or_none(v) is not None}
        if self.leaks(clean):
            raise EndpointError("a page of the endpoint repeats the key, so nothing from it was saved.", again=False,
                                change="cause")
        return clean

    def leaks(self, value):
        return bool(self.key) and len(self.key) >= KEY_LENGTH and self.key in "\n".join(strings(value))


def no_finish_reason(reply):
    """True if the only choice has a text or reasoning, but its finish reason is null or missing.

    The server ended this answer without saying why. That is never a finished answer, so it must not pass. If there is no
    text either, nothing shows that the model answered, and the reply is refused.
    """
    choices = reply.get("choices")
    choice = choices[0] if isinstance(choices, list) and len(choices) == 1 and isinstance(choices[0], dict) else {}
    message = choice.get("message")
    return (isinstance(message, dict) and choice.get("finish_reason") is None and isinstance(message.get("content"), str)
            and bool(message["content"] or message.get("reasoning") or message.get("reasoning_content")))


def ended_without_text(reply):
    """The reason if the only choice has no finish reason and nothing to score, else None.

    A refusal, a tool call and an error have their own reason. Ollama 0.32.6 can leave out the model name and the role if
    every token was empty (read in its source, not seen on a server), so this comes before the scripts.
    """
    choices = reply.get("choices")
    choice = choices[0] if isinstance(choices, list) and len(choices) == 1 and isinstance(choices[0], dict) else {}
    message = choice.get("message")
    if choice and message is None and reply.get("object") == "chat.completion":  # the whole message is null or left out
        message = {}
    if (not isinstance(message, dict) or choice.get("finish_reason") is not None or reply.get("error")
            or no_finish_reason(reply) or any(message.get(k) for k in ("error", "refusal", "tool_calls", "function_call"))):
        return None
    if message.get("content") is None and (message.get("reasoning") or message.get("reasoning_content")):
        return NO_END_REASONING
    return NO_END_OTHER if any(value for name, value in message.items() if name != "role") else NO_END


def thinking_counts(rows):
    """How many answers --strip-thinking changed and how, and how many replies lost a separate reasoning field."""
    rows = list(rows)
    found = [row["collected"].get("thinking_removed", {}) for row in rows]
    return {"answers_changed": sum("form" in x for x in found),
            "blocks_without_a_start": sum(x.get("form") == signs.NO_START for x in found),
            "answers_left_empty": sum("form" in x and not row["answer"].strip() for x, row in zip(found, rows)),
            "reasoning_fields_left_out": sum("fields" in x for x in found)}


def thinking_words(counts, total):
    more = ["all text before a </think> without its start was taken as the block in %d" % counts["blocks_without_a_start"]] \
        if counts["blocks_without_a_start"] else []
    more += ["%d are empty after it" % counts["answers_left_empty"]] if counts["answers_left_empty"] else []
    return "a thinking block was removed from %d of %d answers before they were saved%s. A separate reasoning field was left " \
        "out of %d" % (counts["answers_changed"], total, " (%s)" % ", ".join(more) if more else "",
                       counts["reasoning_fields_left_out"])


def strings(value):
    """Every text inside a JSON value, names included."""
    if isinstance(value, dict):
        value = [*value.keys(), *value.values()]
    if isinstance(value, list):
        return [s for item in value for s in strings(item)]
    return [value] if isinstance(value, str) else []


class Scripts:
    """The unchanged scripts: from_chat reads one reply, text_screen checks and scores the answers."""

    def __init__(self, root, strip_thinking=False):
        self.root, self.strip_thinking = root, strip_thinking
        self.screen = doctor.load(root, "text_screen")
        self.chat = doctor.load(root, "from_chat", "examples/text")

    def check(self, tasks, data):
        """Read an answers file from memory with the reader of "text --answers"."""
        self.screen.import_answers(types.SimpleNamespace(open=lambda mode: io.BytesIO(data)), tasks, None)

    def row(self, task, payload, reply):
        """One line of the answers file. Raises an error of the scripts if they would refuse the reply."""
        cut, removed = no_finish_reason(reply), None
        if self.strip_thinking:
            reply, removed = signs.without_thinking(reply)
        plain = copy.deepcopy(reply)
        for choice in plain["choices"] if isinstance(plain.get("choices"), list) else []:
            # vLLM puts the id of the stop token here. The run sends no stop texts, so a number is a normal end.
            if isinstance(choice, dict) and type(choice.get("stop_reason")) is int and choice.get("finish_reason") == "stop":
                del choice["stop_reason"]
        if plain.get("usage", 0) is None:  # the same as no token counts
            del plain["usage"]
        if cut:
            plain["choices"][0]["finish_reason"] = SCORED_AS
            plain.pop("usage", None)  # Ollama sends zeros here, which the importer refuses for a text
        # Reply ids are saved but may repeat: older Ollama versions pick them from only 999 numbers.
        row = self.chat.convert({"task_id": task["id"], "request": payload, "response": plain}, set())
        row["collected"] = {"schema": SCHEMA, "artifact_verified": False}
        if removed:
            row["collected"]["thinking_removed"] = removed
        if cut:
            # The importer still looks for refusals and tool calls. After that the row keeps only what the server sent.
            self.check([task], self.screen.canonical(row) + b"\n")
            del row["choices"]
            row["collected"]["no_finish_reason"] = dict({k: reply[k] for k in ("choices", "usage") if k in reply},
                                                        scored_as=SCORED_AS)
        else:
            row["choices"] = reply["choices"]
        self.check([task], self.screen.canonical(row) + b"\n")
        return row

    def refuses(self, args, tasks, tasks_hash, baseline):
        """The reason why the screen would refuse these options, or None. Runs before the first request."""
        class Ready(BaseException):
            pass

        def ready(*_):
            raise Ready

        out = io.StringIO()
        try:
            with cli.replaced(self.screen, import_answers=ready), contextlib.redirect_stdout(out), \
                    contextlib.redirect_stderr(out):  # it reports wrong arguments there
                self.screen.main(args)
        except Ready:
            if baseline is None:
                return None
            source = self.screen.read_record(Path(baseline), tasks, tasks_hash)["source"]["type"]
            return None if source == "imported" else "incompatible_sources: --baseline is from a run on a local file"
        except SystemExit:
            pass
        reason = json.loads(out.getvalue()).get("reason")
        return "arguments: --min-passed takes a whole number" if reason == "arguments" else reason


def lock(file):
    """Lock an open file until it is closed. False if another program holds the lock."""
    if fcntl:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        return True
    os.lseek(file, 1 << 30, os.SEEK_SET)  # far behind the text, because Windows blocks reading a locked part
    try:
        msvcrt.locking(file, msvcrt.LK_NBLCK, 1)
    except OSError:
        return False
    return True


class Run:
    """One set of answers. They are kept in ANSWERS.partial until every task has one.

    That file is locked from load() to close(), so two runs cannot work on the same name.
    """

    def __init__(self, path, scripts, tasks, settings):
        self.path, self.partial, self.record = path, path + ".partial", path + ".run.json"
        self.scripts, self.tasks, self.settings = scripts, tasks, settings
        self.head, self.rows, self.resumed = None, {}, False
        self.stream, self.done, self.late = None, False, {}
        self.first, self.seen = {}, {}  # facts at the start of this run, and facts that only a continued run got to see
        self.unconfirmed = False  # True while a fact that an earlier run read is missing
        self.environment = None  # only from quick
        self.added = False  # True once this run has saved an answer of its own
        self.closed = False  # True once the run must not be continued, see close_off()

    def identity(self, row):
        return row["model"], row.get("system_fingerprint")

    def check_names(self, finished=False):
        for path in (self.path, self.partial, self.record):
            if os.path.islink(path) or (os.path.lexists(path) and not os.path.isfile(path)):
                raise EndpointError("--save-answers: a needed name is taken by a link or a folder.", again=False, change="cause")
        if os.path.exists(self.path) and not finished:
            raise EndpointError("--save-answers: the file already exists. Give a new name, or score it with "
                                "quantcheck text --tasks TASKS --answers ANSWERS.", again=False)

    def is_current(self):
        """True if the open file is still the one named ANSWERS.partial."""
        try:
            return os.path.samestat(os.fstat(self.stream.fileno()), os.stat(self.partial))
        except FileNotFoundError:
            return False

    flags = os.O_RDWR | os.O_APPEND | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)

    def open(self):
        """Open and lock the .partial file. Private from the start: the answers can hold what the prompts hold."""
        for _ in range(5):
            stream = open(os.open(self.partial, self.flags | os.O_CREAT, 0o600), "a+b")
            try:
                free = lock(stream.fileno())
            except BaseException:
                stream.close()
                raise
            if not free:
                stream.close()
                break
            self.stream = stream
            if self.is_current():
                return
            self.stream = None  # the run that held the lock has just removed the file
            stream.close()
        raise EndpointError("another run is using this name for --save-answers. Wait for its end, or give a new name.",
                            again=False, change="cause")

    def close(self, drop=False):
        """Release the lock. The .partial file goes if it is empty, with drop=True, or if its answers have their final name.

        Returns True if this call has removed it.
        """
        stream, windows, remove, removed = self.stream, not fcntl, False, False
        if stream is None:
            return False
        with contextlib.suppress(OSError):
            remove = (drop or self.done or not os.fstat(stream.fileno()).st_size) and self.is_current()
            if remove and not windows:
                os.unlink(self.partial)
                removed = True
        self.stream = None
        with contextlib.suppress(OSError):
            stream.close()
            if remove and windows:  # an open file cannot be removed there
                os.unlink(self.partial)
                removed = True
        if self.done and os.path.lexists(self.partial):
            note("quantcheck endpoint: the .partial file could not be removed. Its answers have their final name, so you can "
                 "delete it")
        return removed

    def load(self):
        """Read the answers of an earlier run that stopped. Refuse them if anything about the run differs.

        Nothing in the file is changed before it is known to come from this command.
        """
        self.check_names(finished=os.path.exists(self.partial))
        self.open()
        self.stream.seek(0)
        data, last = self.stream.read(), self.scripts.screen.canonical(FINISHED) + b"\n"
        finished = data.endswith(last)
        self.check_names(finished)  # another run may have finished in between
        if finished:
            data = data[:-len(last)]
        whole = data[:data.rfind(b"\n") + 1]  # the last run may have stopped while it wrote a line
        rows = []

        def same(settings):  # as text, because 0 and False are equal in Python
            return self.scripts.screen.canonical(settings) == self.scripts.screen.canonical(self.settings)

        try:
            if whole:
                lines = whole.splitlines()
                head, *found = [self.scripts.screen.parse(line.decode("utf-8")) for line in lines]
                if head["schema"] != SCHEMA:
                    raise ValueError
                saved, facts, started = dict(head["requested"]), dict(head["server"]), head["started_utc"]
                if found and found[-1].keys() == {"ended_without_text"}:
                    raise EndpointError("in the run that wrote the .partial file the server ended the answer to task %d "
                                        "without a text. Another try could hide that, so the run cannot be continued. Give a "
                                        "new name to --save-answers." % found[-1]["ended_without_text"], again=False,
                                        change=True)
                if found and "server_changed" in found[-1]:
                    raise EndpointError("the server changed during the run that wrote the .partial file, so its answers can "
                                        "be mixed. Give a new name to --save-answers.", again=False, change=True)
                for row in found:
                    if row.keys() == {"server_facts"}:
                        self.seen.update(row["server_facts"])
                rows, lines = ([x for x, row in zip(both, found) if row.keys() != {"server_facts"}]
                               for both in (found, lines[1:]))
                by_id = {t["id"]: t for t in self.tasks}
                if same(saved):
                    for row, line in zip(rows, lines):
                        self.scripts.check([by_id.pop(row["id"])], line + b"\n")
                        mark = row["collected"].get("no_finish_reason", row)
                        if mark is not row and (row["finish_reason"], row["answer"]) != (
                                SCORED_AS, mark["choices"][0]["message"]["content"]):
                            raise ValueError
                        if not isinstance(row["model"], str) or self.identity(row) != self.identity(rows[0]):
                            raise ValueError
                    if finished and by_id:
                        raise ValueError
            elif finished or not (data.startswith(HEAD) or HEAD.startswith(data)):
                raise ValueError
        except (ValueError, LookupError, TypeError, AttributeError, RecursionError):
            raise EndpointError("the .partial file is damaged or not from this command. It was not changed. Give a new name "
                                "to --save-answers, or delete that file if you do not need it.", again=False, change=True) from None
        for key in [*self.settings, *(k for k in saved if k in SETTING_OPTIONS)] if rows or finished else ():
            if saved.get(key) != self.settings.get(key):
                raise EndpointError("the .partial file holds answers for another %s. Use the same one to continue, or "
                                    "give a new name to --save-answers." % SETTING_OPTIONS.get(key, key), again=False,
                                    change=True)
        if (rows or finished) and not same(saved):
            raise EndpointError("the .partial file holds answers for other settings than those of this command. Give a new "
                                "name to --save-answers.", again=False, change=True)
        self.rows = {r["id"]: r for r in rows}
        kept = self.check_record()
        if finished:
            self.settle(kept)
        if rows:
            self.head, self.resumed = {"server": facts, "started_utc": started}, True
        else:
            whole = b""
        if whole != data:
            self.stream.truncate(len(whole))

    def unexplained(self):
        """The answers without a finish reason, with what the server sent in its place."""
        found = []
        for number, task in enumerate(self.tasks, 1):
            sent = self.rows[task["id"]]["collected"].get("no_finish_reason")
            if sent:
                # A name that the server left out is left out here too.
                reported = {k: part[k] for k, part in (("finish_reason", sent["choices"][0]), ("usage", sent)) if k in part}
                found.append({"task": number, "id": task["id"], "reported": reported})
        return found

    def token_counts(self):
        """The answers with more tokens than were asked for, and the numbers of the tasks without a count.

        Only what the server reported. It can count hidden reasoning, so this never changes the result.
        """
        over, unknown = [], []
        for number, task in enumerate(self.tasks, 1):
            row = self.rows[task["id"]]
            usage = row["collected"].get("no_finish_reason", row).get("usage")
            count = usage.get("completion_tokens") if isinstance(usage, dict) else None
            if type(count) is not int:
                unknown.append(number)
            elif count > self.settings["max_tokens"]:
                over.append({"task": number, "id": task["id"], "completion_tokens": count})
        return over, unknown

    def data(self):
        return b"".join(self.scripts.screen.canonical(self.rows[t["id"]]) + b"\n" for t in self.tasks)

    def check_record(self):
        """A .run.json file may exist only if a run stopped between writing it and naming these same answers.

        Returns True if it is there. An empty one is only its name, see place().
        """
        if not os.path.exists(self.record):
            return False
        screen, whole = self.scripts.screen, len(self.rows) == len(self.tasks)
        if whole and not os.path.getsize(self.record):
            return False
        try:
            found = screen.parse(Path(self.record).read_text(encoding="utf-8"))
            if whole and found["schema"] == SCHEMA and found["answers_sha256"] == screen.sha(self.data()):
                return True
        except (ValueError, KeyError, RecursionError):
            pass
        raise EndpointError("--save-answers: a .run.json file with this name already exists. Give a new name.", again=False,
                            change=True)

    def named(self):
        """True if the answers file is there and holds exactly these answers."""
        with contextlib.suppress(OSError):
            return Path(self.path).read_bytes() == self.data()
        return False

    def settle(self, kept):
        """End a run that was stopped in its last step, see finish(). A new run must not begin with its answers.

        Nobody can tell whether they had their name already and were moved since. If the record is still there, they get
        their name now, and the score is left to the user.
        """
        self.done = self.named()
        if kept and not self.done:
            with contextlib.suppress(FileNotFoundError):
                if not self.data().startswith(Path(self.path).read_bytes()):
                    kept = False  # a file of the user
                else:  # only its beginning was written, see place()
                    os.unlink(self.path)
            if kept:
                self.place(self.path, self.data())
                self.done = self.named()
        if self.done:
            raise EndpointError("the last run with this name was stopped in its last step. It had all %d answers, and they "
                                "are in the file of --save-answers. No task was sent. Score them with quantcheck text "
                                "--tasks TASKS --answers ANSWERS, or give a new name for a new run." % len(self.rows),
                                again=False, change=True)
        raise EndpointError("the .partial file is left from a run that had all its answers. Its other files were moved, "
                            "changed or deleted since. A new run does not use these answers. Give a new name to "
                            "--save-answers, or delete the .partial file.", again=False, change=True)

    def write(self, lines):
        write_all(self.stream.fileno(), b"".join(self.scripts.screen.canonical(line) + b"\n" for line in lines))
        if not self.is_current():
            raise Replaced

    def place(self, path, data):
        """Give the data its final name. A file that is already there stays, also one that appears at this moment."""
        try:
            return self.scripts.screen.write_once(Path(path), data)
        except FileExistsError:
            raise
        except OSError:  # a disk without hard links, such as exFAT. Any other trouble comes back below
            file = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
        try:
            write_all(file, data)
        except BaseException:
            with contextlib.suppress(OSError):
                os.close(file)
                os.unlink(path)
            raise
        os.close(file)

    def known(self):
        """Every fact read so far. A resumed run can be the first to see one."""
        return {**self.first, **self.seen, **self.head["server"]}

    def changed(self, facts, strict):
        """What differs from the facts read so far, as text, else None.

        If not strict, a fact may be missing that was missing at the start of the run too. A router forgets such facts when
        it unloads the model, and gives them again once it has loaded it for the next answer. See confirm().
        """
        known, begun = self.known(), self.head["server"]
        for key in sorted(known.keys() & facts.keys()):
            if known[key] != facts[key]:
                if key == FOLDER:
                    return "the server reported a model file in another folder since the run began. Its name is the same."
                return "the server reported another %s since the run began: %s, then %s." % (
                    key.replace("_", " "), ascii(known[key]), ascii(facts[key]))
        gone = sorted(public(known).keys() - facts.keys())
        for names, words in (([k for k in gone if k in begun], "did when the run began"),
                             ([k for k in gone if k not in begun and strict], "first reported when the run was continued")):
            if names:
                return "the server no longer reports what it %s: %s." % (words, ", ".join(names).replace("_", " "))
        if facts and not known:
            return "the server reported nothing about itself when the run began and now says that it is %s." % ascii(
                facts["software"])
        return None

    def compare(self, read, strict, last=False):
        """The facts of the server now, and what is wrong with them or None."""
        facts = read()
        if self.head is None:
            self.head = {"server": facts, "started_utc": now()}
        if self.changed(facts, strict) and not self.changed({**self.known(), **facts}, strict):
            # Only facts are missing, and a page can fail once. A fact with another value is a change at once.
            try:
                time.sleep(PAUSE)
                facts = read()
            except KeyboardInterrupt:
                if last:
                    self.close_off({"server_changed": True})
                raise
        return facts, self.changed(facts, strict)

    def confirm(self, read, place):
        """Before the first new answer is saved, every fact that was missing at the start must be back and the same.

        Without this, a run that stops early would leave answers of a server that nobody compared.
        """
        if not self.unconfirmed:
            return
        facts, problem = self.compare(read, True)
        if problem:
            raise EndpointError("%s The answer to %s was not saved. Run the same command again with the server as it was, or "
                                "start with a new name for --save-answers." % (problem, place), again=False, change="cause")
        self.unconfirmed = False
        new = {k: v for k, v in facts.items() if k not in self.known()}
        if new:
            self.write([{"server_facts": new}])
            self.seen.update(new)

    def same_server(self, read, last=False):
        """Read what the server says about itself. Stop if that is not what it said before.

        More facts of the same software are no change: llama-server as a router describes a model only once it is loaded.
        """
        strict = last or len(self.rows) == len(self.tasks)  # without a new answer, a missing fact does not come back
        facts, problem = self.compare(lambda: read(not last), strict, last)
        if problem and last:
            self.close_off({"server_changed": True})  # going back to the first server must not make these answers good
            raise EndpointError(problem + " The answers can be mixed. Start again with a new name for --save-answers.",
                                again=False, change=True)
        if problem:
            raise EndpointError(problem + " No task was sent. Run the same command again with the server as it was, or "
                                "start with a new name for --save-answers.", again=False, change="cause")
        self.late = {k: v for k, v in facts.items() if k not in self.head["server"]}
        if not last:
            gone = sorted(public(self.known()).keys() - facts.keys())
            if gone:
                self.unconfirmed = True
                note("quantcheck endpoint: not reported now, as at the start of the run: %s. This must be back with the same "
                     "value after the next answer, or that answer is not saved" % ", ".join(gone).replace("_", " "))
            self.first = facts
            new = {k: v for k, v in self.late.items() if k not in self.seen}
            if new:  # for the next run, if this one stops too
                self.write([{"server_facts": new}])
        return facts

    def check_reply(self, reply, place):
        """Compare the names in a reply before anything else is known about it. It may be one that cannot be used."""
        if self.rows and isinstance(reply, dict):
            names = zip((reply.get("model"), reply.get("system_fingerprint")), self.identity(next(iter(self.rows.values()))))
            self.check_identity(tuple(new if isinstance(new, str) and new else old for new, old in names), place)

    def check_identity(self, identity, place):
        first = self.identity(next(iter(self.rows.values()))) if self.rows else identity
        for what, old, new in zip(("model name", "system fingerprint"), first, identity):
            if old == new:
                continue
            if self.added:  # the server changed while it answered. Another try would hide that
                self.close_off({"server_changed": True})
            if what == "model name":  # quick and sweep save this line, and a folder can name a person
                old, new = file_name(old), file_name(new)
            raise EndpointError("the %s in the replies changed from %s to %s at %s. That answer was not saved. %s "
                                "again with a new name for --save-answers." % (
                                    what, ascii(old), "the same name in another folder" if new and old == new else
                                    ascii(new and new[:200]), place, "Start" if self.added else
                                    "Go back to the server as it was, or start"), again=False, change=True)

    def add(self, row, place, read):
        self.check_identity(self.identity(row), place)
        self.confirm(read, place)
        self.append(row)
        self.rows[row["id"]], self.added = row, True

    def header(self):
        return dict(self.head, schema=SCHEMA, requested=self.settings)

    def append(self, line):
        """Write one line to the .partial file. The first one gets the header before it."""
        self.write(([] if self.rows else [self.header()]) + [line])

    def close_off(self, line):
        """Note in the .partial file why it cannot be continued. If that fails, leave no answers to continue with."""
        self.closed = True
        try:
            try:
                return self.append(line)
            except Replaced:
                note("quantcheck endpoint: " + REPLACED)
                if self.take_copy():  # the same command would continue it
                    self.append(line)
                return
        except (OSError, Replaced) as exc:
            reason = getattr(exc, "strerror", None) or type(exc).__name__
        emptied = False
        with contextlib.suppress(OSError):
            if os.fstat(self.stream.fileno()).st_nlink == 1:  # else its content has another name too, and stays
                os.ftruncate(self.stream.fileno(), 0)
                emptied = True
        removed = self.close(drop=True)
        note("quantcheck endpoint: the reason below could not be noted in the .partial file (%s), %s" % (
            reason, "so that file is removed with its answers" if removed else
            "so that file was emptied. It could not be removed" if emptied else
            "and that file could not be emptied or removed. Delete it yourself, and do not continue it"))

    def take_copy(self):
        """True if the file that now has the name begins like the one of this run. It is then the open file."""
        first = self.scripts.screen.canonical(self.header()) + b"\n" if self.rows else b""
        with contextlib.suppress(OSError):
            stream = open(os.open(self.partial, self.flags), "a+b")
            stream.seek(0)
            if lock(stream.fileno()) and stream.readline() == first:
                self.stream.close()
                self.stream = stream
                return True
            stream.close()
        return False

    def left(self):
        """What a stop leaves, as text, and True if the same command can go on with it."""
        if self.done:
            return " The answers are saved but not scored. Score them with quantcheck text --tasks TASKS --answers " \
                   "ANSWERS.", False
        if self.closed:
            return " The server may have changed, so this run cannot be continued. Start again with a new name for " \
                   "--save-answers.", False
        if not self.rows:
            return "", True
        with contextlib.suppress(OSError):
            if self.is_current():
                return " %d of %d answers are saved in the .partial file." % (len(self.rows), len(self.tasks)), True
        return " But " + REPLACED, False

    def finish(self):
        """Write the record and then the answers. The answers get their final name only here.

        Before that the .partial file is marked as finished. A stop right after this step would else leave a file that a
        later run could continue. If the step fails, the mark goes again. See settle().
        """
        screen, data = self.scripts.screen, self.data()
        try:
            self.scripts.check(self.tasks, data)
        except ValueError as exc:
            raise EndpointError("the saved answers do not fit together (%s). Delete the .partial file and start again."
                                % exc, again=False, change=True) from None
        model, fingerprint = self.identity(self.rows[self.tasks[0]["id"]])
        reported = {"reply_model": model, "reply_system_fingerprint": fingerprint, "server": public(self.head["server"])}
        if public(self.late):
            # All facts missing before the first answer. A continued run can have read some before its last answer.
            reported["server_only_at_the_end"] = public(self.late)
        record = {"schema": SCHEMA, "artifact_verified": False, "notice": NOTICE, "quantcheck": __version__,
                  "requested": self.settings, "answers": len(self.tasks), "answers_sha256": screen.sha(data),
                  "reported": reported, "started_utc": self.head["started_utc"], "finished_utc": now(),
                  "continued": self.resumed}
        if self.settings.get("strip_thinking"):
            record["thinking_removed"] = thinking_counts(self.rows.values())
        if self.environment:
            record["environment"] = self.environment
        unexplained = self.unexplained()
        if unexplained:
            record["answers_without_finish_reason"] = {"count": len(unexplained), "scored_as": SCORED_AS,
                                                       "tasks": unexplained}
        over, unknown = self.token_counts()
        if over:
            record["answers_over_the_token_limit"] = {"count": len(over), "asked_for": self.settings["max_tokens"],
                                                      "tasks": over}
        if unknown:
            record["answers_without_a_token_count"] = len(unknown)
        self.check_names()
        self.check_record()
        if os.path.exists(self.record):  # about these same answers, see check_record
            os.unlink(self.record)
        self.place(self.record, (json.dumps(record, indent=2, sort_keys=True) + "\n").encode("utf-8"))
        size = os.fstat(self.stream.fileno()).st_size
        try:
            self.write([FINISHED])
            self.place(self.path, data)
        except BaseException as exc:
            self.done = self.named()
            if not self.done:
                with contextlib.suppress(OSError):
                    os.ftruncate(self.stream.fileno(), size)
                    if isinstance(exc, (OSError, EndpointError)):
                        os.unlink(self.record)  # written a few lines above
            if not self.done or not isinstance(exc, OSError):
                raise
        self.done = True


def positive(kind):
    def read(text):
        value = kind(text)
        if not 0 < value < 10**6:
            raise ValueError
        return value
    read.__name__ = "positive whole number" if kind is int else "positive number"  # for Parser.error
    return read


def seed_number(text):
    if not re.fullmatch("[0-9]{1,10}", text) or int(text) > MAX_SEED:
        raise ValueError
    return int(text)


def temperature(text):
    """0 and 1 stay whole numbers, so that a run with --temperature 0 sends and saves what a run without it does."""
    if not re.fullmatch(r"[0-9]\.[0-9]{1,2}|[0-9]", text) or float(text) > MAX_TEMPERATURE:
        raise ValueError
    value = float(text)
    return int(value) if value == int(value) else value


class Once(argparse.Action):
    """Like the text screen, never let a second value silently replace the first one."""

    def __call__(self, parser, namespace, value, option_string=None):
        given = vars(namespace).setdefault("given", {})
        if given.setdefault(self.dest, value) != value:
            parser.error("%s is given twice with different values" % self.option_strings[0])
        setattr(namespace, self.dest, value)


class Parser(argparse.ArgumentParser):
    def __init__(self, **options):
        super().__init__(**options)
        self.register("action", None, Once)

    def error(self, message):
        """One line, without unknown arguments and without values: one of them could be a key."""
        if message.startswith("unrecognized arguments"):
            message = "unknown arguments " + " ".join(re.findall(r"(?<!\S)--[a-z-]+", message))
        if "invalid choice" in message:
            message = re.sub(r"(?s)argument (\S+): invalid choice: .*", r"\1 has a value that it does not take", message)
        for kind, words in KINDS.items():
            message = re.sub(r"(?s)argument (\S+): invalid %s value: .*" % kind, r"\1 needs " + words, message)
        wrong = re.match(r"argument (-[a-z/-]+): (?:invalid ([a-z ]*number) value|ignored )", message)
        if wrong:  # argparse goes on with the value
            message = "%s %s" % (wrong.group(1), "needs a %s below 1000000" % wrong.group(2) if wrong.group(2)
                                 else "takes no value")
        note("quantcheck endpoint: %s. Run quantcheck endpoint --help for the options." % message.strip())
        self.exit(2)


def add_server_options(parser):
    """Options for servers and models that differ from the default. quick and sweep have them too."""
    parser.add_argument("--key-header", metavar="HEADER",
                        help="send the key as it is in this header, for example api-key, and not as Authorization: Bearer")
    parser.add_argument("--max-tokens-field", choices=TOKEN_FIELDS, default=TOKEN_FIELDS[0], metavar="FIELD",
                        help="name of the token limit in a request: max_tokens (default) or max_completion_tokens")
    parser.add_argument("--strip-thinking", action="store_true",
                        help="remove one thinking block at the start of each answer before it is saved. The number of changed "
                             "answers is printed and saved")


def add_seed_options(parser):
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--no-seed", action="store_true", help="leave out the seed, for a server that refuses it")
    group.add_argument("--seed", type=seed_number, metavar="N",
                       help="seed of each request to a server, %s (default 42)" % SEED_WORDS)
    parser.add_argument("--temperature", type=temperature, metavar="T",
                        help="temperature of each request to a server, %s (default 0)" % TEMPERATURE_WORDS)


def asked_seed(args, default):
    return None if args.no_seed else default if args.seed is None else args.seed


def build_parser():
    parser = Parser(
        prog="quantcheck endpoint", allow_abbrev=False,
        description="Ask an OpenAI-compatible chat endpoint every task, save the answers and score them like "
        "quantcheck text --answers. The endpoint hides the model file, so the run says nothing certain about which file "
        "was checked. What the server reports about itself is saved in ANSWERS.run.json.",
        epilog="The prompts are sent to the address in --url, through a proxy if one is set for it. After a stop, run the "
        "same command again to continue, unless stderr says that this is not possible. Exit 2 means that the run failed "
        "or that the text screen refused the answers. stderr says which. Exit 0 and 1 come from the text screen.")
    parser.add_argument("--tasks", required=True, help="JSONL tasks and their rules")
    parser.add_argument("--url", required=True, help="address of the endpoint, for example http://127.0.0.1:8080/v1")
    parser.add_argument("--model", required=True, help="model name to ask for")
    parser.add_argument("--save-answers", required=True, metavar="ANSWERS",
                        help="new private JSONL file for the answers, readable by quantcheck text --answers")
    parser.add_argument("--key-env", metavar="NAME", help="name of the environment variable that holds the API key")
    parser.add_argument("--max-tokens", type=positive(int), default=128, help="limit for one answer (default 128). "
                        "A model that reasons first can need far more")
    add_seed_options(parser)
    parser.add_argument("--timeout", type=positive(float), default=TIMEOUT, metavar="SECONDS",
                        help="longest wait for the reply to one request (default %d)" % TIMEOUT)
    parser.add_argument("--allow-http", action="store_true",
                        help="allow http to another machine. The key and the prompts can then be read on the way")
    add_server_options(parser)
    group = parser.add_argument_group("options of the text screen, passed on as they are")
    group.add_argument("--baseline", help="earlier --save record of an endpoint run or of saved answers")
    group.add_argument("--min-passed", help="exit 1 below this count")
    group.add_argument("--fail-on-regression", action="store_true", help="exit 1 on new failures")
    group.add_argument("--save", help="new private record, for a later --baseline")
    group.add_argument("--junit", help="new JUnit XML")
    group.add_argument("--expect-model", help="require this exact model name in the replies")
    return parser


def screen_args(args):
    found = ["--tasks=" + args.tasks, "--answers=" + args.save_answers]
    for name in SCREEN_OPTIONS:
        value, option = getattr(args, name), "--" + name.replace("_", "-")
        if value is True:
            found.append(option)
        elif value not in (None, False):
            found.append("%s=%s" % (option, value))
    return found


def check_paths(args, root, installed):
    """Refuse paths that cannot work before anything is sent."""
    answers = args.save_answers
    outputs = [p for p in (answers, args.save, args.junit) if p is not None]
    if installed and any(cli.inside(p, root.parent) for p in outputs):
        raise EndpointError("refusing to write inside the installed package. Give an output path outside it.")
    places = [os.path.realpath(p) for p in (*outputs, answers + ".partial", answers + ".run.json")]
    if len(set(places)) != len(places):
        raise EndpointError("two outputs have the same name.")
    if not os.path.basename(answers):
        raise EndpointError("--save-answers needs a file name.")
    options = ["--tasks", args.tasks]
    for name in ("baseline", "save", "junit"):
        if getattr(args, name) is not None:
            options += ["--" + name, getattr(args, name)]
    parent = os.path.dirname(answers) or "."
    problems = cli.text_problems(options)
    if not os.path.isdir(parent) or not os.access(parent, os.W_OK):
        problems.append("--save-answers: the parent folder does not exist or is not writable.")
    if problems:
        raise EndpointError(" ".join(problems))


@contextlib.contextmanager
def private_copies(args, inputs):
    """The options with a private copy in place of each input. The screen opens its files by name, more than once.

    The files of the user can change while the server answers. The copies hold what this run has read.
    """
    with tempfile.TemporaryDirectory(prefix="quantcheck-") as folder:
        own = argparse.Namespace(**vars(args))
        for name, data in inputs.items():
            setattr(own, name, os.path.join(folder, name))
            Path(folder, name).write_bytes(data)
        yield own


def tell_changes(args, state):
    """One line for each input whose file is no longer what this run has read."""
    for name, data in state["inputs"].items():
        path = getattr(args, name)
        if name in state["once"]:
            continue
        with contextlib.suppress(OSError):
            if os.path.isfile(path) and Path(path).read_bytes() == data:  # reading a pipe could wait for ever
                continue
        note("quantcheck endpoint: the --%s file changed during the run or is gone. This run used only what it had read "
             "before" % name.replace("_", "-"))


def numbered(tasks):
    return ", ".join(map(str, tasks[:10])) + (" and %d more" % (len(tasks) - 10) if len(tasks) > 10 else "")


def connect(root, address, key_env, timeout, allow_http, key_header=None):
    """Return (server, address of the chat page, is it this machine). Sends nothing."""
    url, _ = read_url(address)
    local, server_host = doctor.load(root, "intoto").is_loopback(url), urlsplit(url).hostname
    if url.startswith("http:") and not local and not allow_http:
        if server_host in ("0.0.0.0", "::"):
            raise EndpointError("--url: %s only means that a server listens on every address. For a server on this machine "
                                "use 127.0.0.1." % server_host)
        raise EndpointError("--url uses http to another machine, so others could read the key and the prompts. "
                            "Use https, or add --allow-http.")
    if key_header is not None and key_env is None:
        raise EndpointError("--key-header needs a key from --key-env.")
    return Server(address, read_key(key_env), timeout, local, read_header(key_header)), url, local


def collect(args, root, installed, state):
    """Get every answer and write the answers file. Nothing is sent before all local checks have passed."""
    check_paths(args, root, installed)
    server, url, local = connect(root, args.url, args.key_env, args.timeout, args.allow_http, args.key_header)
    server.temperature_given = args.temperature is not None
    scripts = Scripts(root, args.strip_thinking)
    if server.leaks([args.model, url, args.save_answers, args.key_header]):
        raise EndpointError("the key is part of another option. Give it only in the variable of --key-env.")
    inputs = state["inputs"]
    for name in ("tasks", "baseline"):  # read once. Everything below goes by these bytes
        path = getattr(args, name)
        if path is not None:
            if not os.path.isfile(path) or os.path.realpath(path).startswith("/dev/fd/"):
                state["once"].add(name)  # a pipe, or /dev/stdin on macOS. A second reading would give something else
            inputs[name] = Path(path).read_bytes()
    tasks_hash = scripts.screen.sha(inputs["tasks"])
    with private_copies(args, inputs) as own:
        try:
            tasks = scripts.screen.text_checks.load_tasks(own.tasks)
        except ValueError as exc:
            raise EndpointError("--tasks: %s." % exc) from None
        try:
            scripts.screen.label_hash(args.model)
        except ValueError:
            raise EndpointError("--model is not a usable name.", change="target") from None
        reason = scripts.refuses(screen_args(own), tasks, tasks_hash, own.baseline)
    if reason:
        raise EndpointError("the text screen would refuse these options (%s)." % reason, change=True)
    settings = {"tasks_sha256": tasks_hash, "url": url, "model": args.model, "temperature": args.temperature or 0,
                "seed": asked_seed(args, scripts.screen.DEFAULTS["seed"]), "max_tokens": args.max_tokens,
                "stream": False}
    # Only what differs from the default is added, so that a run without these options saves what it always saved.
    settings.update({"strip_thinking": True} if args.strip_thinking else {})
    settings.update({"max_tokens_field": args.max_tokens_field} if args.max_tokens_field != TOKEN_FIELDS[0] else {})
    run = state["run"] = Run(args.save_answers, scripts, tasks, settings)
    run.environment = state.get("environment")
    run.load()

    def check_name(row):
        if args.expect_model is not None and row["model"] != args.expect_model:
            raise EndpointError("the replies name the model %s and not the one in --expect-model."
                                % ascii(row["model"]), again=False)

    for row in run.rows.values():
        check_name(row)
    check_place("--save-answers", run.record, run.place)  # the longer one of the two names
    for name in ("save", "junit"):
        if getattr(args, name) is not None:  # the screen writes these files. It needs a disk with hard links
            check_place("--" + name, getattr(args, name), scripts.screen.write_once)
    if run.resumed:
        note("quantcheck endpoint: continuing, %d of %d answers are already saved" % (len(run.rows), len(tasks)))
    if not local:
        note("quantcheck endpoint: %s is not this machine. The prompts of the tasks are sent there" % server.host)
        proxy = read_proxy(url)
        if proxy:
            note("quantcheck endpoint: requests go through the proxy %s from your settings%s" % (proxy, (
                ", which can read the prompts" + (" and the key" if server.key else "")) if url.startswith("http:") else ""))
    note("quantcheck endpoint: asking %s for %d answers, one at a time, up to %g s for each"
         % (urlsplit(url).netloc, len(tasks) - len(run.rows), args.timeout))

    def read(first=False):
        return server.facts(args.model, first)

    facts = run.same_server(read)
    if facts.get("remote_host"):
        note("quantcheck endpoint: the server says that it passes this model's prompts on to " + str(facts["remote_host"]))
    spoke = time.monotonic()
    for number, task in enumerate(tasks, 1):
        if task["id"] in run.rows:
            continue
        place = "task %d of %d" % (number, len(tasks))
        payload = {k: settings[k] for k in ("model", "temperature", "seed", "max_tokens", "stream")
                   if settings[k] is not None}
        if args.max_tokens_field not in payload:
            payload[args.max_tokens_field] = payload.pop("max_tokens")
        payload["messages"] = ([{"role": "system", "content": task["system"]}] if task["system"] is not None else []) + [
            {"role": "user", "content": task["prompt"]}]
        try:
            row = read_reply(server, scripts, task, payload, place, run.check_reply)
        except EndedWithoutText:
            run.close_off({"ended_without_text": number})
            raise
        if not run.rows:  # every later name must be the same as the first one, see add()
            check_name(row)
        run.add(row, place, read)
        if time.monotonic() - spoke >= PROGRESS and len(run.rows) < len(tasks):
            spoke = time.monotonic()
            note("quantcheck endpoint: %d of %d answers" % (len(run.rows), len(tasks)))
    run.same_server(read, last=True)
    run.finish()
    inputs["save_answers"] = run.data()  # scored as collected, also if another program changes the file now
    reported = run.rows[tasks[0]["id"]]["model"]
    shown = {"model": reported, **{k: v for k, v in public(run.head["server"]).items() if k != "model"}}
    if reported != args.model:
        note("quantcheck endpoint: asked for model %s, the replies name %s" % (ascii(args.model), ascii(reported)))
    note("quantcheck endpoint: reported by the server, not verified: " + " ".join(
        "%s=%s" % (k, ascii(v) if isinstance(v, str) else v) for k, v in shown.items()))
    before = run.first.keys() | run.seen.keys()  # a continued run read these before its last answer
    late = public(run.late).keys()
    for names, words in ((late - before, "reported only after the answers"),
                         (late & before, "first reported when the run was continued, after a part of the answers")):
        if names:
            note("quantcheck endpoint: %s: %s" % (words, ", ".join(sorted(names)).replace("_", " ")))
    if args.strip_thinking:
        note("quantcheck endpoint: --strip-thinking: %s" % thinking_words(thinking_counts(run.rows.values()), len(tasks)))
    unexplained = [found["task"] for found in run.unexplained()]
    if unexplained:
        note("quantcheck endpoint: %d of %d answers ended without a finish reason: task %s. They count as failed (truncated). "
             "The model may have repeated itself, or the server ended them for another reason. The values it reported are "
             "in the .run.json file" % (len(unexplained), len(tasks), numbered(unexplained)))
        if args.save is not None:
            note("quantcheck endpoint: the --save record does not mark these answers. Used as a --baseline, it cannot show a "
                 "new failure of these tasks")
    over, unknown = run.token_counts()
    if over:
        note("quantcheck endpoint: the server reported more completion tokens than the %d asked for in %d of %d answers: "
             "task %s. The result does not change, because some servers count hidden reasoning. The numbers are in the "
             ".run.json file" % (args.max_tokens, len(over), len(tasks), numbered([found["task"] for found in over])))
    if unknown:
        note("quantcheck endpoint: the server reported no number of completion tokens in %d of %d answers: task %s. Nothing "
             "shows whether it kept the limit of %d" % (len(unknown), len(tasks), numbered(unknown), args.max_tokens))
    note("quantcheck endpoint: answers saved: %d. The model file behind the endpoint was not checked" % len(tasks))
    if args.baseline is not None:
        source = scripts.screen.parse(inputs["baseline"].decode("utf-8"))["source"]
        if source.get("answers_sha256") == scripts.screen.sha(inputs["save_answers"]):
            words = "all answers are byte for byte those behind --baseline"
            # A server can give every reply the same id. A second id shows that these are the old replies. Not all ids have to
            # differ, because older Ollama versions pick them from only 999 numbers.
            if len({row["response_id"] for row in run.rows.values()}) > 1:
                words += ", with the same reply ids, so no server computed them again. A cache or a proxy can do that"
                if args.fail_on_regression:
                    raise EndpointError(words + ". The answers are saved but not scored, because with --fail-on-regression "
                                        "this comparison would test nothing.", again=False, change=True)
            else:
                words += ". There is only one reply id, so nothing shows whether they were computed again"
            note("quantcheck endpoint: " + words)


def read_reply(server, scripts, task, payload, place, check):
    body, kind = server.ask(payload, place)
    if "event-stream" in kind.lower() or body.lstrip().startswith(b"data:"):
        raise EndpointError("the endpoint sent a streamed reply to %s, although none was asked for." % place, again=None)
    if "text/html" in kind.lower() or body.lstrip().startswith(b"<"):
        raise EndpointError("the endpoint answered %s with a web page, not JSON. It can be a sign-in page. Check --url."
                            % place, again=None, change=True)
    try:
        reply = scripts.screen.parse(body.decode("utf-8"))
        if server.leaks(reply):
            raise EndpointError("the reply to %s repeats the key, so it was not saved." % place, again=None)
    except (ValueError, RecursionError):
        raise EndpointError("the reply to %s cannot be read as JSON. It may be cut." % place) from None
    reason = ended_without_text(reply)
    if reason:  # this run cannot be continued, whatever names the reply gives
        raise EndedWithoutText("the reply to %s cannot be used: %s." % (place, reason))
    check(reply, place)
    try:
        return scripts.row(task, payload, reply)
    except scripts.screen.Invalid as exc:
        code = str(exc)
        reason = missing_text(reply, payload) if code == "expected_assistant_text" else REASONS.get(code, code)
    except (KeyError, IndexError, TypeError, ValueError, AttributeError, OverflowError, RecursionError):
        code, reason = None, "it does not have the form of a chat completion"
    raise EndpointError("the reply to %s cannot be used: %s." % (place, reason), again=None,
                        change=code == "expected_assistant_text" and hit_limit(reply))


def hit_limit(reply):
    return reply["choices"][0].get("finish_reason") in ("length", "max_tokens")


def missing_text(reply, payload):
    """Why a reply with one choice has no usable text. from_chat has one code for all of these."""
    choice = reply["choices"][0]
    message = choice.get("message")
    if not isinstance(message, dict) or message.get("content") is not None:
        return REASONS["expected_assistant_text"]
    # vLLM sends null instead of a text if a model is still reasoning at the token limit.
    reason = "it has reasoning but no answer" if message.get("reasoning") or message.get("reasoning_content") else \
        REASONS["expected_assistant_text"]
    if hit_limit(reply):
        reason += (", because it hit the limit of %d tokens first. Start again with a larger --max-tokens and a new name "
                   "for --save-answers" % next(payload[name] for name in TOKEN_FIELDS if name in payload))
    return reason


def main(argv, root, installed, told=None):
    """"told" is a dict for quick and sweep. It gets "change" and "again" of an EndpointError, and can hold an
    "environment".
    """
    args = build_parser().parse_args(argv)
    if root is None:
        return cli.fail("the bundled scripts are missing. Reinstall the package.")
    # "inputs" is what this run has read, and "once" which of it can be read only once.
    state = {"inputs": {}, "once": set(), "environment": (told or {}).get("environment")}

    def left():
        return state["run"].left() if "run" in state else ("", True)

    try:
        collect(args, root, installed, state)
    except EndpointError as exc:
        tell_changes(args, state)  # first, because the last line says why the run stopped
        if told is not None:
            told.update(change=exc.change, again=exc.again)
        words, go_on = ("", False) if exc.again is False else left()
        # quick and sweep say themselves how to go on if a repeat alone does not help.
        repeat = exc.again and go_on and words and not (told and exc.change)
        note("quantcheck endpoint: %s%s%s" % (exc, words, " Run the same command again to continue." if repeat else ""))
        return 2
    except OSError as exc:
        tell_changes(args, state)
        if told is not None:
            told["change"] = "cause"
        words, go_on = left()
        note("quantcheck endpoint: cannot read or write a file (%s).%s%s" % (
            exc.strerror or type(exc).__name__, words, " If it cannot be finished here, move that file to another folder, "
            "keep its name, and run the same command with --save-answers there." if words and go_on else ""))
        return 2
    except KeyboardInterrupt:
        tell_changes(args, state)
        words, go_on = left()
        note("", "quantcheck endpoint: stopped.%s%s" % (words, " Run the same command again to continue." if go_on else ""))
        return 130
    finally:
        if "run" in state:
            state["run"].close()
    try:
        with private_copies(args, state["inputs"]) as own:
            code = cli.run_script(root / "harness/text_screen.py", screen_args(own), "quantcheck text")
    except SystemExit as stop:
        code = stop.code
    except OSError as exc:
        note("quantcheck endpoint: the answers are saved but not scored (%s). Score them with quantcheck text --tasks TASKS "
             "--answers ANSWERS." % (exc.strerror or type(exc).__name__))
        return 2
    tell_changes(args, state)
    if code == 2:
        note("quantcheck endpoint: the text screen refused the saved answers or its options. The reason is on stdout. The "
             "answers are kept. Score them with quantcheck text --tasks TASKS --answers ANSWERS.")
    elif told is None and args.save is not None and not card.is_standard(state["run"].settings):
        run_file = os.path.abspath(args.save_answers) + ".run.json"
        if not any(os.path.samefile(run_file, found) for found in card.run_files(args.save)):
            note("quantcheck endpoint: the --save record has no place for the temperature and the seed. quantcheck card names them only if "
                 "%s is in the folder of the record. Copy it there" % ascii(os.path.basename(run_file)))
    return code
