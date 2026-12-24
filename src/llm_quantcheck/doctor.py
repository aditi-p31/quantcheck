"""Show what this machine has and which sub-commands can run. Changes nothing."""
import argparse
import contextlib
import http.client
import importlib
import importlib.util
import io
import json
import os
import platform
import shutil
import sys
import threading
from urllib.parse import urlsplit
import urllib.request

from llm_quantcheck import __version__

TIMEOUT = 2  # seconds for one read
PROBE_LIMIT = 3  # seconds for the whole request
WINDOWS = os.name == "nt"
EVALPLUS = "0.3.1"
LLAMA_FIX = ("install llama.cpp (https://github.com/ggml-org/llama.cpp/blob/master/docs/install.md), "
             "then add it to PATH, set LLAMA_CPP_BIN or pass --llama-bin DIR")
OLLAMA_FIX = "install Ollama (https://ollama.com/download), or set OLLAMA_BIN to its full path"
NO_PIP_FIX = ('this Python has no pip. With uv, run uv tool install --force "llm-quantcheck[code]", or for one run '
              'uvx --from "llm-quantcheck[code]" quantcheck screen ... Without uv, see the Code screen section of '
              "https://github.com/aditi-p31/quantcheck/blob/main/docs/cli.md")


# What a sub-command needs from you, or what this report did not try. The names of the rows come from cli.GROUPS.
NEEDS = {"text --answers": "a task file and saved answers", "verify": "a saved code screen record", "card": "a saved result",
         "report": "the folder of a quick run or of a sweep",
         "label": "the folder of a sweep",
         "digests": "a file with saved digests", "convert-chat": "a task file and saved chat requests and replies",
         "check-exports": "QC_ settings, see its --help", "review": "QC_ settings, see its --help",
         "endpoint": "a task file and a running server. Give its address with --url",
         "quick": "a running server, see quantcheck quick --list, or llama-server for a GGUF file",
         "sweep": "running servers, see quantcheck quick --list, or llama-server for GGUF files",
         "tools": "a running server, see quantcheck tools --list",
         "text --model": "a task file and a GGUF file", "compare": "a full-precision GGUF file and GGUF builds of it",
         "screen": "an Ollama tag", "hub ls": "a network connection, which was not tried",
         "fetch": "a network connection, which was not tried"}


def load(root, name, folder="harness"):
    """Import one of the repository's scripts as a module, without writing cache files."""
    saved = sys.path[:], sys.dont_write_bytecode
    sys.path.insert(0, str(root / folder))
    sys.dont_write_bytecode = True
    try:
        return importlib.import_module(name)
    finally:
        sys.path[:], sys.dont_write_bytecode = saved


def llama_fix(name, llama_bin=None):
    """Fix for a missing llama.cpp program. The scripts use the first folder that is set and never PATH as well."""
    variable = os.environ.get("LLAMA_CPP_BIN")
    folder = llama_bin or variable
    if not folder:
        return LLAMA_FIX
    problem = "has no runnable " + name if os.path.isdir(os.path.expanduser(folder)) else "is no such folder"
    if llama_bin:
        return "--llama-bin points to %s, which %s. Correct it, or leave it out to use %s" % (
            folder, problem, "LLAMA_CPP_BIN" if variable else "PATH")
    return "LLAMA_CPP_BIN points to %s, which %s. Correct it, or unset it to use PATH" % (folder, problem)


def proxy_exceptions(host):
    """Names to add to NO_PROXY if urllib, which the screen uses, would send this request to a proxy."""
    parts = urlsplit(host)
    if not urllib.request.getproxies().get(parts.scheme) or urllib.request.proxy_bypass(parts.netloc):
        return None
    names = ["127.0.0.1", "localhost"]
    own = "[%s]" % parts.hostname if ":" in parts.hostname else parts.hostname
    return ",".join(names if own in names else [*names, own])


def ask_ollama(host):
    """One GET to a server on this machine. No proxy, no redirect, no other address."""
    parts = urlsplit(host)
    kind = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    connection = kind(parts.hostname, parts.port, timeout=TIMEOUT)
    try:
        connection.request("GET", "/api/version")
        reply = connection.getresponse()
        version = json.loads(reply.read(4096)).get("version")
        if reply.status != 200 or not isinstance(version, str):
            raise ValueError("not an Ollama reply")
        return {"answers": True, "version": version, "detail": None}
    finally:
        connection.close()


def probe_ollama(host, is_loopback):
    """Ask a local server for its version. "checked" is False if no request was sent."""
    found = {"host": host, "checked": False, "answers": False, "version": None, "detail": None}
    if not is_loopback(host):
        found["detail"] = "the address is not on this machine"
        return found
    result = {}

    def work():
        try:
            result.update(ask_ollama(host))
        except Exception as exc:  # whatever answers on that port must not stop the report
            result.update(detail=type(exc).__name__)

    # The socket timeout is per read, so a slow server needs a limit on the whole request.
    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    thread.join(PROBE_LIMIT)
    found["checked"] = True
    found.update({"detail": "timed out"} if thread.is_alive() else result)
    return found


def check_evalplus():
    try:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            module = importlib.import_module("evalplus")
    except Exception as exc:  # a broken install must not stop the report
        return {"imports": False, "version": None, "commands": False, "detail": type(exc).__name__}
    # The screen looks for both commands next to the running Python.
    folder = os.path.dirname(sys.executable)
    commands = all(os.path.isfile(os.path.join(folder, n)) for n in ("evalplus.evaluate", "evalplus.sanitize"))
    return {"imports": True, "version": getattr(module, "__version__", None), "commands": commands, "detail": None}


def screen_problems(evalplus, ollama, exceptions):
    """What the code screen still needs. The names in exceptions must bypass a proxy."""
    if WINDOWS:  # the script looks for the EvalPlus commands without .exe
        return [{"what": "macOS or Linux", "fix": "run the code screen on macOS, Linux or WSL"}]
    found = []
    if not evalplus["imports"] or not evalplus["commands"]:
        if importlib.util.find_spec("pip") is None:
            fix = NO_PIP_FIX
        elif sys.prefix != sys.base_prefix:
            fix = "run %s -m pip install evalplus==%s" % (sys.executable, EVALPLUS)
        else:
            fix = ("install quantcheck in a virtual environment, "
                   "then run its python -m pip install evalplus==%s" % EVALPLUS)
        found.append({"what": "evalplus commands next to this Python" if evalplus["imports"] else "evalplus",
                      "fix": fix})
    if not ollama["program"]:
        found.append({"what": "ollama program", "fix": OLLAMA_FIX})
    if not ollama["answers"]:
        found.append({"what": "Ollama server on this machine",
                      "fix": "run ollama serve, or set OLLAMA_HOST to its local address" if ollama["checked"] else
                             "run ollama serve on this machine, then unset OLLAMA_HOST or set it to that local address"})
    if exceptions:
        found.append({"what": "direct connection to Ollama (a proxy is set)",
                      "fix": "add %s to NO_PROXY (and no_proxy)" % exceptions})
    return found


def hub_cache():
    """Where files from the Hugging Face Hub go, and the free space there. Creates nothing."""
    from llm_quantcheck import hub
    try:
        folder = hub.cache_folder()
        return {"path": folder, "free_bytes": hub.free_space(folder), "detail": None}
    except (hub.HubError, OSError) as exc:
        return {"path": None, "free_bytes": None, "detail": str(exc)}


def report(root, installed, llama_bin=None):
    data = {"python": platform.python_version(), "executable": sys.executable, "version": __version__,
            "resource_root": str(root) if root else None, "installed": installed,
            "evalplus": check_evalplus(), "ollama": None, "llama_cpp": None, "hub_cache": hub_cache(),
            "commands": []}

    def add(name, *missing):
        data["commands"].append({"name": name, "ready": not missing, "missing": list(missing)})

    if root is None:
        add("all", {"what": "bundled scripts", "fix": "reinstall the package"})
        return data

    # Ask the scripts' own lookup code, so this report agrees with what they will do.
    compare_fp16, intoto = load(root, "compare_fp16"), load(root, "intoto")
    programs = {n: compare_fp16.find_binary(n, llama_bin) for n in ("llama-perplexity", "llama-server")}
    data["llama_cpp"] = programs
    exceptions = None
    try:
        host = intoto.normalize_host(None)
        data["ollama"] = probe_ollama(host, intoto.is_loopback)
        if data["ollama"]["checked"]:
            exceptions = proxy_exceptions(host)
    except ValueError:
        data["ollama"] = {"host": os.environ.get("OLLAMA_HOST"), "checked": False, "answers": False,
                          "version": None, "detail": "OLLAMA_HOST is not a usable address"}
    ollama_program = shutil.which(os.environ.get("OLLAMA_BIN", "ollama"))
    data["ollama"]["program"] = ollama_program

    def llama(*names):
        return [{"what": n, "fix": llama_fix(n, llama_bin)} for n in names if not programs[n]]

    from llm_quantcheck import cli, quick
    data["servers"] = [{"url": s["url"], "default_port_of": s["name"], "models": len(s["models"])} for s in quick.discover()[0]]
    server = [] if data["servers"] or programs["llama-server"] else [
        {"what": "a model server at a default address, or llama-server",
         "fix": "start your model server, or name its address in the command. For a GGUF file: " + llama_fix("llama-server", llama_bin)}]
    missing = {"text --model": llama("llama-server"), "compare": llama("llama-perplexity"),
               "compare --prompts": llama("llama-perplexity", "llama-server"),
               "screen": screen_problems(data["evalplus"], data["ollama"], exceptions), "quick": server, "sweep": server}
    # The list of the help page, so that a new sub-command cannot be forgotten here.
    for name in (name for _, names in cli.GROUPS for name in names):
        for row in {"text": ("text --answers",), "compare": ("compare", "compare --prompts")}.get(name, (name,)):
            add(row, *missing.get(row, ()))
            data["commands"][-1]["needs"] = NEEDS.get(row)
    return data


def render(data):
    evalplus, ollama = data["evalplus"], data["ollama"]
    lines = ["quantcheck %s" % data["version"], ""]

    def line(name, value):
        lines.append("%-17s %s" % (name, value))

    line("Python", "%s (%s)" % (data["python"], data["executable"]))
    line("scripts", data["resource_root"] or "not found")
    if not evalplus["imports"]:
        text = "not installed" if evalplus["detail"] == "ModuleNotFoundError" else "import failed: " + evalplus["detail"]
    else:
        text = str(evalplus["version"])
        if evalplus["version"] != EVALPLUS:
            text += " (the paper used %s)" % EVALPLUS
    line("evalplus", text)
    if ollama:
        if ollama["answers"]:
            text = "version " + ollama["version"]
        else:
            text = ("no answer (%s)" if ollama["checked"] else "not checked, %s") % ollama["detail"]
        line("Ollama server", "%s, %s" % (ollama["host"], text))
    for server in data.get("servers", ()):
        line("model server", "%s, the default port of %s, models: %d" % (server["url"], server["default_port_of"], server["models"]))
    for name, path in (data["llama_cpp"] or {}).items():
        line(name, path or "not found")
    cache = data["hub_cache"]
    line("Hub cache", "%s, %.1f GB free" % (cache["path"], cache["free_bytes"] / 1e9) if cache["path"] else cache["detail"])
    lines += ["", "Sub-commands:"]
    for row in data["commands"]:
        lines.append("  %-17s %s" % (row["name"], "ready" if row["ready"] else
                                     "missing: " + ", ".join(m["what"] for m in row["missing"])))
        # Two missing programs can share one fix.
        for fix in dict.fromkeys(m["fix"] for m in row["missing"]):
            lines.append("  %-17s fix: %s" % ("", fix))
        if row.get("needs"):
            lines.append("  %-17s needs: %s" % ("", row["needs"]))
    return "\n".join(lines)


def main(argv, root, installed):
    parser = argparse.ArgumentParser(prog="quantcheck doctor", description=__doc__)
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    parser.add_argument("--llama-bin", help="folder with the llama.cpp programs (default: $LLAMA_CPP_BIN, then PATH)")
    args = parser.parse_args(argv)
    data = report(root, installed, args.llama_bin)
    print(json.dumps(data, indent=2) if args.json else render(data))
    return 0
