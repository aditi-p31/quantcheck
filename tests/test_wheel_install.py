"""Build the package, install it in a new environment and use it like a first-time visitor.

Needs network access for the build tools, so it runs only with QUANTCHECK_TEST_WHEEL=1.
"""
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import llm_quantcheck  # noqa: E402
from llm_quantcheck import cli  # noqa: E402

WHEEL_LIMIT = 300_000  # bytes. With quick, sweep, tools, report, label, card, the packs and the answers of the demo it measures 270 kB.
SCRIPTS = "Scripts" if os.name == "nt" else "bin"
EXE = ".exe" if os.name == "nt" else ""
# Written out here on purpose, so a missing or stray file in pyproject.toml is noticed.
BUNDLED = [
    "CITATION.cff",
    "examples/ci/review.py",
    "examples/digests/example.json",
    "examples/digests/seven-tags.json",
    "examples/intoto/qwen2.5-coder-3b-instruct-q2_K/README.md",
    "examples/intoto/qwen2.5-coder-3b-instruct-q2_K/generations.jsonl",
    "examples/intoto/qwen2.5-coder-3b-instruct-q2_K/run_record.json",
    "examples/intoto/qwen2.5-coder-3b-instruct-q2_K/scored.json",
    "examples/intoto/qwen2.5-coder-3b-instruct-q2_K/statement.json",
    "examples/text/ci/.gitattributes",
    "examples/text/ci/README.md",
    "examples/text/ci/check.py",
    "examples/text/ci/demo.py",
    "examples/text/ci/fixed.jsonl",
    "examples/text/ci/reference.jsonl",
    "examples/text/ci/regression.jsonl",
    "examples/text/ci/tasks.jsonl",
    "examples/text/demo.py",
    "examples/text/from_chat.py",
    "examples/text/tasks.jsonl",
    "harness/audit.py",
    "harness/check_digests.py",
    "harness/compare_fp16.py",
    "harness/gguf_meta.py",
    "harness/intoto.py",
    "harness/screen_intoto.py",
    "harness/text_checks.py",
    "harness/text_screen.py",
    "rerun-2026-10/scripts/score_runs.py",
    "smoke_suite_v1.json",
]
MODULES = ["__init__.py", "__main__.py", "card.py", "cli.py", "demo.py", "doctor.py", "endpoint.py", "flicker.py", "hub.py", "label.py",
           "ollama_context.py", "outcome.py", "packs.py", "quick.py", "reasons.py", "repeats.py", "report.py", "saved.py", "short.py", "signs.py", "sweep.py",
           "tool_decimal.py", "tool_schema.py", "tool_tasks.jsonl", "tools.py"]
PACK_FILES = ["format.jsonl", "packs.json", "smoke.jsonl", "translation.jsonl"]
DEMO_FILES = ["damaged.jsonl", "unchanged.jsonl"]
GUIDES = [name + end for name in ("action", "card", "cli", "packs", "quick", "sweep") for end in (".md", "-reference.md")]


def clean_env():
    """Hide the caller's Python settings, so only the new environment counts."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "GIT_", "QC_"))}
    env.pop("VIRTUAL_ENV", None)
    return env


def run(*args, cwd, code=0):
    proc = subprocess.run([str(a) for a in args], cwd=str(cwd), env=clean_env(), stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=600)
    if proc.returncode != code:
        raise AssertionError("%s exited %s, expected %s\n%s\n%s"
                             % (args, proc.returncode, code, proc.stdout[-3000:], proc.stderr[-3000:]))
    return proc.stdout


def new_env(folder, cwd):
    run(sys.executable, "-m", "venv", folder, cwd=cwd)
    return folder / SCRIPTS / ("python" + EXE)


class OneAnswer(BaseHTTPRequestHandler):
    """A stand-in endpoint that answers every chat request with Paris."""

    def log_message(self, *_):
        pass

    def answer(self, code, data):
        self.send_response(code)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.answer(404, b"")

    def do_POST(self):
        model = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["model"]
        self.answer(200, json.dumps({"object": "chat.completion", "id": "1", "model": model, "choices": [
            {"index": 0, "message": {"role": "assistant", "content": "Paris"}, "finish_reason": "stop"}]}).encode())


def snapshot(folder):
    return {p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in folder.rglob("*") if p.is_file()}


@unittest.skipUnless(os.environ.get("QUANTCHECK_TEST_WHEEL") == "1", "set QUANTCHECK_TEST_WHEEL=1 to run")
class WheelInstallTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.work = Path(folder.name).resolve()
        cls.dist, cls.empty = cls.work / "dist", cls.work / "empty"
        cls.empty.mkdir()
        # People often install into an environment inside their own repository.
        cls.git = shutil.which("git")
        if cls.git:
            run(cls.git, "init", "-q", cls.work, cwd=cls.work)
            run(cls.git, "-c", "user.name=test", "-c", "user.email=test@example.com", "-c", "commit.gpgsign=false",
                "commit", "-q", "--allow-empty", "-m", "unrelated", cwd=cls.work)
        builder = new_env(cls.work / "builder", cls.work)
        run(builder, "-m", "pip", "install", "-q", "build", cwd=cls.work)
        # The default build makes the sdist first and then the wheel from that sdist.
        run(builder, "-m", "build", "--outdir", cls.dist, ROOT, cwd=cls.work)
        cls.wheel, = cls.dist.glob("*.whl")
        cls.sdist, = cls.dist.glob("*.tar.gz")
        cls.python = new_env(cls.work / "user", cls.work)
        run(cls.python, "-m", "pip", "install", "-q", "--no-index", cls.wheel, cwd=cls.work)
        cls.command = cls.python.parent / ("quantcheck" + EXE)
        cls.package = Path(run(cls.python, "-c", "import llm_quantcheck as q; print(q.__path__[0])",
                               cwd=cls.empty).strip())

    def test_wheel_contents_and_size(self):
        with zipfile.ZipFile(self.wheel) as archive:
            names = archive.namelist()
        self.assertFalse([n for n in names if any(part.startswith(("results", "test")) for part in n.split("/"))])
        self.assertFalse([n for n in names if n.endswith(".pyc")])
        prefix = "llm_quantcheck/_repo/"
        self.assertEqual(sorted(n[len(prefix):] for n in names if n.startswith(prefix)), BUNDLED)
        self.assertEqual(sorted(n.split("/")[1] for n in names if n.startswith("llm_quantcheck/") and n.count("/") == 1),
                         MODULES)
        prefix = "llm_quantcheck/task_packs/"
        self.assertEqual(sorted(n[len(prefix):] for n in names if n.startswith(prefix)), PACK_FILES)
        prefix = "llm_quantcheck/demo_answers/"
        self.assertEqual(sorted(n[len(prefix):] for n in names if n.startswith(prefix)), DEMO_FILES)
        self.assertLess(self.wheel.stat().st_size, WHEEL_LIMIT)
        with tarfile.open(self.sdist) as archive:
            packed = {n.partition("/")[2] for n in archive.getnames()}
        self.assertFalse([n for n in packed if n.startswith(("results", "tests", "action.yml", ".github"))])
        self.assertLessEqual({*BUNDLED, "docs/ci.md", "docs/flicker.md", "docs/label.md", "docs/pypi.md", "docs/report.md",
                              "docs/tools.md", "docs/tools-reference.md", "examples/tools/support.jsonl", *("docs/" + n for n in GUIDES),
                              *("src/llm_quantcheck/task_packs/" + n for n in PACK_FILES),
                              *("src/llm_quantcheck/demo_answers/" + n for n in DEMO_FILES)}, packed)

    def test_bundled_data_and_modules_are_usable(self):
        repo = self.package / "_repo"
        # Exit 1 is the script's result for tags that differ from the historical records.
        report = json.loads(run(self.command, "digests", "--snapshot", repo / "examples/digests/example.json",
                                cwd=self.empty, code=1))
        self.assertTrue(report["observations"])
        code = "import sys; sys.path[:0] = sys.argv[1:]; import audit, score_runs; print('ok')"
        self.assertEqual(run(self.python, "-B", "-c", code, repo / "harness", repo / "rerun-2026-10/scripts",
                             cwd=self.empty), "ok\n")

    def test_first_visit(self):
        with self.assertRaises(AssertionError):
            run(self.python, "-c", "import evalplus", cwd=self.empty)
        before = snapshot(self.package)
        self.assertIn("_repo/harness/intoto.py", before)
        version = "quantcheck %s\n" % llm_quantcheck.__version__
        self.assertEqual(run(self.command, "--version", cwd=self.empty), version)
        self.assertEqual(run(self.command.with_name("llm-quantcheck" + EXE), "--version", cwd=self.empty), version)
        self.assertEqual(run(self.python, "-m", "llm_quantcheck", "--version", cwd=self.empty), version)

        def visit():
            self.assertIn("damaged file: 0 of 22 easy tasks passed.", run(self.command, "demo", cwd=self.empty))
            self.assertEqual(json.loads(run(self.command, "demo", "text", cwd=self.empty))["newly_failed"], 1)
            data = json.loads(run(self.command, "demo", "code", cwd=self.empty))
            self.assertEqual((data["decision"], data["n_pass"], data["n_tasks"]), ("review_required", 0, 15))
            self.assertIn("Self-test passed", run(self.command, "demo", "ci", cwd=self.empty))
            self.assertTrue(json.loads(run(self.command, "doctor", "--json", cwd=self.empty))["installed"])
            for name in [*cli.COMMANDS, "card", "demo", "doctor", "endpoint", "fetch", "flicker", "hub", "label", "packs", "quick", "report", "sweep",
                         "tools"]:
                self.assertIn("usage: quantcheck", run(self.command, name, "--help", cwd=self.empty))

        visit()
        self.assertEqual(snapshot(self.package), before)
        # Without pip's cache files, a run must still add nothing next to the scripts.
        for cache in list((self.package / "_repo").rglob("__pycache__")):
            shutil.rmtree(cache)
        before = snapshot(self.package)
        visit()
        self.assertEqual(snapshot(self.package), before)
        self.assertEqual(list(self.empty.iterdir()), [])

    def test_packs_from_an_empty_folder(self):
        listing = run(self.command, "packs", "--details", cwd=self.empty)
        for name in ("smoke", "format", "translation"):
            path = Path(run(self.command, "packs", "show", name, cwd=self.empty).strip().rsplit(": ", 1)[1])
            self.assertEqual(path, self.package / "task_packs" / (name + ".jsonl"))
            self.assertEqual(path.read_bytes(), (ROOT / "src/llm_quantcheck/task_packs" / path.name).read_bytes())
            self.assertIn(hashlib.sha256(path.read_bytes()).hexdigest(), listing)
        inside = self.package / "new"
        for args in (["quick", "--base-url", "http://127.0.0.1:9/v1", "--model", "m"],
                     ["sweep", "--target", "http://127.0.0.1:9/v1 m"]):
            run(self.command, *args, "--out-dir", inside, cwd=self.empty, code=2)
        self.assertFalse(inside.exists())
        self.assertEqual(list(self.empty.iterdir()), [])

    def test_card_of_the_bundled_code_record(self):
        """The example block in docs/card-reference.md, made and checked by the installed command in an empty folder."""
        guide = (ROOT / "docs/card-reference.md").read_text(encoding="utf-8")
        example = guide.split("```markdown\n", 1)[1].split("```", 1)[0]
        record = self.package / "_repo" / cli.RECORD
        self.assertEqual(run(self.command, "card", record, cwd=self.empty), example)
        block = self.work / "CARD.md"
        block.write_bytes(example.encode())
        run(self.command, "card", "--check", block, record, cwd=self.empty)
        block.write_bytes(example.replace("| Tasks solved | 0 |", "| Tasks solved | 9 |").encode())
        run(self.command, "card", "--check", block, record, cwd=self.empty, code=1)
        self.assertEqual(list(self.empty.iterdir()), [])

    def test_bundled_files_match_the_repository(self):
        for path in (self.package / "_repo").rglob("*"):
            if path.is_file() and path.suffix != ".pyc":
                relative = path.relative_to(self.package / "_repo")
                self.assertEqual(path.read_bytes(), (ROOT / relative).read_bytes(), relative)

    def test_output_inside_the_package_is_refused(self):
        run(self.command, "compare", "--reference", "a", "--quantized", "b", "--text", "c",
            "--out-dir", self.package / "_repo" / "new", cwd=self.empty, code=2)
        self.assertFalse((self.package / "_repo" / "new").exists())

    def test_documented_endpoint_example(self):
        guide = (ROOT / "docs/cli.md").read_text(encoding="utf-8")
        tasks = re.search("(?m)^printf '%s\\\\n' '(.*)' > tasks.jsonl$", guide).group(1)
        example = guide.split("## Ask a running server", 1)[1].split("```sh\n", 1)[1].split("```", 1)[0]
        line = example.split("\n", 1)[1].replace("\\\n", " ")
        server = HTTPServer(("127.0.0.1", 0), OneAnswer)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        folder = self.work / "endpoint"
        folder.mkdir()
        (folder / "tasks.jsonl").write_text(tasks + "\n", encoding="utf-8")
        words = line.replace(":8080/", ":%d/" % server.server_port).split()
        self.assertEqual(words[:2], ["quantcheck", "endpoint"])
        before = snapshot(self.package)
        found = run(self.command, *words[1:], cwd=folder)
        self.assertEqual(snapshot(self.package), before)
        self.assertEqual(json.loads(found)["status"], "within_limits")
        self.assertEqual(run(self.command, "text", "--tasks", "tasks.jsonl", "--answers", "answers.jsonl",
                             "--min-passed", "1", cwd=folder), found)
        run(self.command, *words[1:], cwd=folder, code=2)  # the answers exist now
        inside = [*words[1:words.index("--save-answers")], "--save-answers", self.package / "a.jsonl"]
        run(self.command, *inside, cwd=folder, code=2)
        self.assertEqual(snapshot(self.package), before)

    def test_record_never_names_an_unrelated_commit(self):
        if not self.git:
            self.skipTest("git is not installed")
        code = ("import json, sys; from llm_quantcheck import cli; root, _ = cli.find_root(); "
                "%s; sys.path.insert(0, str(root / 'harness')); import intoto; print(json.dumps(intoto.harness_info()))")
        plain = json.loads(run(self.python, "-B", "-c", code % "pass", cwd=self.empty))
        guarded = json.loads(run(self.python, "-B", "-c", code % "cli.isolate_git(root)", cwd=self.empty))
        self.assertIsNotNone(plain["gitCommit"])  # shows that the guard is needed
        self.assertIsNone(guarded["gitCommit"])
        self.assertTrue(guarded["version"])


if __name__ == "__main__":
    unittest.main()
