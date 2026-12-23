import contextlib
import io
import json
import os
from pathlib import Path
import re
import shutil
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
import llm_quantcheck  # noqa: E402
from llm_quantcheck import cli, doctor, quick  # noqa: E402

SCRIPT = """import json, os, sys
print(json.dumps({"argv": sys.argv, "file": __file__, "name": __name__, "path": sys.path[0],
                  "ceiling": os.environ.get("GIT_CEILING_DIRECTORIES"), "git_dir": os.environ.get("GIT_DIR"),
                  "git_work_tree": os.environ.get("GIT_WORK_TREE"), "no_cache_files": sys.dont_write_bytecode}))
sys.exit(int(os.environ.get("QC_TEST_EXIT", "0")))
"""

# Written out here on purpose. Read from cli.py, the table would only be compared with itself.
SCRIPTS = {
    "verify": "harness/intoto.py",
    "digests": "harness/check_digests.py",
    "text": "harness/text_screen.py",
    "convert-chat": "examples/text/from_chat.py",
    "check-exports": "examples/text/ci/check.py",
    "review": "examples/ci/review.py",
    "compare": "harness/compare_fp16.py",
    "screen": "harness/screen_intoto.py",
}
DEMO_SCRIPTS = {"text": "examples/text/demo.py", "code": "harness/intoto.py", "ci": "examples/text/ci/demo.py"}
# One option or setting that only this command's help page shows.
HELP_WORDS = {
    "verify": "--fail-on-flag", "digests": "--verify-sources", "text": "--answers",
    "convert-chat": "CAPTURES.jsonl", "check-exports": "NEW_REPORT.xml", "review": "QC_STATEMENT_SHA256",
    "compare": "--quantized", "screen": "--evaluator-id",
}
PYPROJECT = (ROOT / "pyproject.toml").read_text(encoding="utf-8")


def release_versions():
    """The three places that name the version of a release."""
    cff = re.search(r'^version: "([^"]+)"$', (ROOT / "CITATION.cff").read_text(encoding="utf-8"), re.M)
    compare = re.search(r'^VERSION = "([^"]+)"$', (ROOT / "harness/compare_fp16.py").read_text(encoding="utf-8"), re.M)
    return {"package": llm_quantcheck.__version__, "CITATION.cff": cff.group(1),
            "harness/compare_fp16.py": compare.group(1)}


def quantcheck(*args, cwd=None, **extra):
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"), **extra)
    return subprocess.run([sys.executable, "-B", "-m", "llm_quantcheck", *map(str, args)], cwd=cwd, env=env,
                          stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120)


def closed_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class CommandTableTests(unittest.TestCase):
    def test_every_entry_points_at_a_packaged_file(self):
        for command in [*cli.COMMANDS.values(), *cli.DEMOS.values()]:
            with self.subTest(script=command.script):
                self.assertTrue((ROOT / command.script).is_file())
                self.assertIn('"%s" = "llm_quantcheck/_repo/%s"' % (command.script, command.script), PYPROJECT)

    def test_every_name_runs_the_right_script(self):
        self.assertEqual({name: c.script for name, c in cli.COMMANDS.items()}, SCRIPTS)
        self.assertEqual({name: c.script for name, c in cli.DEMOS.items()}, DEMO_SCRIPTS)
        self.assertEqual((cli.COMMANDS["verify"].prefix, cli.DEMOS["code"].prefix),
                         (("verify-run",), ("verify-run", "examples/intoto/qwen2.5-coder-3b-instruct-q2_K")))

    def test_extra_installs_the_scorer_that_doctor_expects(self):
        self.assertIn('code = ["evalplus==%s"]' % doctor.EVALPLUS, PYPROJECT)

    def test_release_versions_can_be_read(self):
        self.assertTrue(all(re.match(r"\d+\.\d+", v) for v in release_versions().values()))

    @unittest.skipIf("dev" in llm_quantcheck.__version__, "development version")
    def test_release_versions_agree(self):
        self.assertEqual(len(set(release_versions().values())), 1, release_versions())

    def test_packaged_files_keep_their_layout_and_reach_the_sdist(self):
        text = PYPROJECT
        entries = re.findall(r'^"([^"]+)" = "llm_quantcheck/_repo/([^"]+)"$', text, re.M)
        self.assertGreater(len(entries), 10)
        sdist = text.split("only-include = [", 1)[1].split("]", 1)[0]
        for source, target in entries:
            with self.subTest(source=source):
                self.assertEqual(source, target)
                self.assertTrue((ROOT / source).is_file(), "list files one by one, not folders")
                self.assertIn('"%s"' % source, sdist)
        for source in re.findall(r'"([^"]+)"', sdist):
            self.assertTrue(source == "src/llm_quantcheck" or (ROOT / source).is_file(), source)

    def test_pypi_page_has_only_absolute_links(self):
        self.assertIn('readme = "docs/pypi.md"', PYPROJECT)
        page = (ROOT / "docs/pypi.md").read_text(encoding="utf-8")
        links = re.findall(r"\]\(([^)]*)\)", page) + re.findall(r"^\s*\[[^\]]+\]:\s*(\S+)", page, re.M)
        self.assertGreater(len(links), 3)
        self.assertFalse([link for link in links if not link.startswith("https://")])
        self.assertNotRegex(page, r"(?i)(href|src)\s*=")

    def test_help_lists_every_command(self):
        listed = {name for _, names in cli.GROUPS for name in names}
        self.assertLessEqual(set(cli.COMMANDS) | {"demo", "doctor"}, listed)
        for args in ([], ["--help"]):
            proc = quantcheck(*args)
            self.assertEqual((proc.returncode, proc.stderr), (0, ""))
            for text in ("No model needed", "Running server or GGUF", "--gguf FILE.gguf", "Needs llama.cpp", "Needs Ollama and evalplus", *cli.COMMANDS):
                self.assertIn(text, proc.stdout)

    def test_version(self):
        proc = quantcheck("--version")
        self.assertEqual((proc.returncode, proc.stdout), (0, "quantcheck %s\n" % llm_quantcheck.__version__))

    def test_unknown_names_exit_two_with_one_line(self):
        for args in (["nope"], ["demo", "nope"], ["demo", "text", "extra"], ["demo", "code", "--fail-on-flag"],
                     ["demo", "ci", "extra"]):
            proc = quantcheck(*args)
            self.assertEqual((proc.returncode, proc.stdout, proc.stderr.count("\n")), (2, "", 1))

    def test_every_help_page_exits_zero_and_names_the_command(self):
        for name in [*cli.COMMANDS, "demo", "doctor"]:
            with self.subTest(name=name):
                proc = quantcheck(name, "--help")
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertIn("usage: quantcheck " + name, proc.stdout)
                self.assertIn(HELP_WORDS.get(name, "usage"), proc.stdout)

    def test_help_after_any_demo_name(self):
        for args in (["text", "--help"], ["code", "-h"], ["ci", "--help"], ["ci", "x", "--help"]):
            proc = quantcheck("demo", *args)
            self.assertEqual((proc.returncode, proc.stdout, proc.stderr), (0, cli.DEMO_USAGE, ""))

    def test_text_help_links_the_file_format(self):
        proc = quantcheck("text", "--help")
        for name in ("README.md", "CONTRACT.md"):
            self.assertIn("https://github.com/aditi-p31/quantcheck/blob/main/examples/text/" + name, proc.stderr)

    def test_review_help_names_the_settings_of_each_form(self):
        rows = re.split(r"\n  (?=text|code|confirm)", cli.COMMANDS["review"].usage.split("NEW_ATTEMPT_DIR must")[0])
        found = {re.match(r"(confirm )?\w+", r).group(): set(re.findall(r"QC_\w+", r)) for r in rows[1:]}
        code = {"QC_MODEL_SHA256", "QC_STATEMENT_SHA256"}
        pins = {"QC_TASKS_SHA256", "QC_REFERENCE_SHA256", "QC_CANDIDATE_SHA256", "QC_MIN_PASSED"}
        self.assertEqual(found, {
            "text": pins | {"QC_TASKS", "QC_REFERENCE", "QC_REFERENCE_MODEL", "QC_CANDIDATE_MODEL"},
            "code": code, "confirm text": pins | {"QC_RECEIPT_SHA256"}, "confirm code": code | {"QC_RECEIPT_SHA256"}})

    def test_no_dashes_in_text(self):
        for path in [*(ROOT / "src/llm_quantcheck").glob("*.py"), *(ROOT / "docs").glob("*.md"), ROOT / "pyproject.toml"]:
            self.assertNotRegex(path.read_text(encoding="utf-8"), "[\u2013\u2014]", path)


class CheckoutTests(unittest.TestCase):
    def test_text_demo(self):
        with tempfile.TemporaryDirectory() as work:
            proc = quantcheck("demo", "text", cwd=work)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual([data[k] for k in ("passed", "newly_failed", "recovered", "gate_exit")], [2, 1, 1, 1])
        for text in ("Expected result: flagged", "The demo exits 0", "--fail-on-regression would exit 1", "Next:"):
            self.assertIn(text, proc.stderr)

    def test_code_demo_and_verify_agree(self):
        with tempfile.TemporaryDirectory() as work:
            demo = quantcheck("demo", "code", cwd=work)
            verify = quantcheck("verify", ROOT / cli.RECORD, cwd=work)
            flagged = quantcheck("verify", ROOT / cli.RECORD, "--fail-on-flag", cwd=work)
            broken = quantcheck("verify", work, cwd=work)
        self.assertEqual((demo.returncode, demo.stdout), (0, verify.stdout), demo.stderr)
        data = json.loads(demo.stdout)
        self.assertEqual((data["decision"], data["n_pass"], data["n_tasks"]), ("review_required", 0, 15))
        self.assertEqual((verify.returncode, flagged.returncode, broken.returncode), (0, 3, 1))
        for text in ("Expected result: review_required", "The demo exits 0", "--fail-on-flag would exit 3", "Next:"):
            self.assertIn(text, demo.stderr)
        self.assertEqual((verify.stderr, flagged.stderr, broken.stderr.count("\n")), ("", "", 1))

    def test_verify_explains_a_wrong_path_and_wrong_options(self):
        with tempfile.TemporaryDirectory() as work:
            for path in ("none", __file__):
                proc = quantcheck("verify", path, cwd=work)
                self.assertEqual((proc.returncode, proc.stdout), (1, ""))
                self.assertIn("the record path is not a folder", proc.stderr)
            proc = quantcheck("verify", work, "--bogus", cwd=work)
        self.assertEqual((proc.returncode, proc.stdout), (2, ""))
        self.assertTrue(proc.stderr.endswith("Run quantcheck verify --help for the options.\n"))

    def test_ci_demo(self):
        proc = quantcheck("demo", "ci")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("Self-test passed", proc.stdout)
        self.assertEqual(proc.stderr, "In an installed copy, check.py is quantcheck check-exports.\n")

    def test_wrong_argument_counts_name_the_sub_command(self):
        for name, wrong in (("convert-chat", (0, 2, 4)), ("check-exports", (0, 1, 3))):
            for count in wrong:
                proc = quantcheck(name, *["one"] * count)
                self.assertEqual((proc.returncode, proc.stdout), (2, ""))
                self.assertEqual(proc.stderr, cli.COMMANDS[name].usage)

    def test_review_without_arguments_still_gives_its_decision(self):
        proc = quantcheck("review")
        self.assertEqual((proc.returncode, proc.stdout), (2, '{"decision": "inconclusive"}\n'))
        self.assertEqual(proc.stderr, cli.COMMANDS["review"].usage)
        self.assertEqual(quantcheck("review", "one").stderr, "")

    def test_text_mistakes_name_the_option_and_not_the_path(self):
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder)
            (work / "sub").mkdir()
            tasks = work / "tasks.jsonl"
            tasks.write_text('{"id":"a","prompt":"p","checks":{"exact":"x"}}\n', encoding="utf-8")
            answers = work / "answers.jsonl"
            answers.write_text('{"id":"a","prompt":"p","answer":"x","finish_reason":"stop"}\n', encoding="utf-8")
            good = ["--tasks", tasks, "--answers", answers]
            cases = [
                ([], []),
                (["--tasks", tasks], []),
                (["--tasks", work / "private", "--answers", answers], ["--tasks: file not found"]),
                (["--tasks=%s" % work, "--answers", answers], ["--tasks: this is a folder"]),
                (["--tasks", tasks, "--answers", work / "private"], ["--answers: file not found"]),
                (["--tasks", tasks, "--replay", work / "private"], ["--replay: file not found"]),
                (["--tasks", tasks, "--model", work / "private"], ["--model: file not found"]),
                ([*good, "--baseline", work / "private"], ["--baseline: file not found"]),
                ([*good, "--baseline", answers], ["--baseline: this file is not a record. Give the file that an earlier"]),
                (["--tasks", tasks, "--replay", answers], ["--replay: this file is not a record."]),
                ([*good, "--save", tasks], ["--save: the target already exists"]),
                ([*good, "--junit", work / "private/x.xml"], ["--junit: the parent folder does not exist"]),
            ]
            for args, expected in cases:
                with self.subTest(args=args):
                    proc = quantcheck("text", *args, cwd=work)
                    direct = subprocess.run([sys.executable, "-B", str(ROOT / "harness/text_screen.py"),
                                             *map(str, args)], cwd=work, capture_output=True, text=True)
                    self.assertEqual((proc.returncode, proc.stdout), (2, direct.stdout))
                    self.assertEqual(direct.returncode, 2)
                    hints = proc.stderr[len(direct.stderr):].splitlines()
                    self.assertEqual(hints.pop(), "Run quantcheck text --help for the options.")
                    self.assertEqual(len(hints), len(expected))
                    for line, text in zip(hints, expected):
                        self.assertIn(text, line)
                    self.assertNotIn(str(work), proc.stderr)
            proc = quantcheck("text", *good, "--save", "new.json", cwd=work)
            self.assertEqual((proc.returncode, proc.stderr), (0, ""))
            self.assertFalse(cli.not_a_record(str(work / "new.json")))
            for text, wrong in (("[1]", True), ("{}\n{}\n", True), ("\udcff", True), ("[" * 100000, True),
                                ('{"sha256": "damaged"}', False)):
                (work / "other").write_bytes(text.encode("utf-8", "surrogateescape"))
                self.assertEqual(cli.not_a_record(str(work / "other")), wrong, text[:20])
            with mock.patch("os.access", return_value=False):
                self.assertEqual(cli.text_problems(["--save", str(work / "sub/x")]),
                                 ["--save: the parent folder is not writable."])

    def test_compare_looks_for_programs_before_it_creates_a_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder)
            empty = work / "empty"
            empty.mkdir()
            args = ["compare", "--reference", "a", "--quantized", "b", "--text", "c", "--out-dir", "out"]
            env = {"LLAMA_CPP_BIN": "", "PATH": str(empty)}
            proc = quantcheck(*args, cwd=work, **env)
            self.assertEqual((proc.returncode, proc.stdout), (2, ""))
            self.assertIn("llama-perplexity not found\nfix: " + doctor.LLAMA_FIX, proc.stderr)
            self.assertNotIn("llama-server", proc.stderr)
            proc = quantcheck(*args, "--prompts", "p", "--llama-bin", empty, cwd=work, **env)
            self.assertIn("llama-perplexity and llama-server not found", proc.stderr)
            self.assertIn("--llama-bin points to", proc.stderr)
            self.assertFalse((work / "out").exists())
            # The script answers these itself.
            self.assertIn("--reference", quantcheck("compare", cwd=work, **env).stderr)
            shared = quantcheck(*args, "--share-only", cwd=work, **env)
            self.assertTrue(json.loads(shared.stdout)["share_only"])
            self.assertNotIn("fix:", shared.stderr)


class DispatchTests(unittest.TestCase):
    """A stand-in for an installed package, with a script that reports how it was called."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.work = Path(folder.name).resolve()
        self.package = self.work / "site/llm_quantcheck"
        self.repo = self.package / "_repo"
        (self.repo / "harness").mkdir(parents=True)
        (self.repo / "smoke_suite_v1.json").write_text("{}")
        for command in cli.COMMANDS.values():
            path = self.repo / command.script
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(SCRIPT)
        self.assertEqual(cli.find_root(self.repo, self.package), (self.repo, True))
        # The stand-in script has no lookup code. CheckoutTests covers this step.
        patch = mock.patch.object(cli, "compare_problems", return_value=[])
        patch.start()
        self.addCleanup(patch.stop)

    def call(self, *args, installed=True, code=0):
        """Return (exit code, stdout, stderr) for one in-process call."""
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(cli, "find_root", return_value=(self.repo, installed)), \
                mock.patch.dict(os.environ, {"QC_TEST_EXIT": str(code)}), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                result = cli.main([str(a) for a in args])
            except SystemExit as exc:
                result = exc.code
        return result, out.getvalue(), err.getvalue()

    def test_arguments_and_exit_codes_pass_through(self):
        before = sys.argv, list(sys.path), sys.modules["__main__"]
        for name, command in cli.COMMANDS.items():
            odd = [str(self.work), "--x=1", "a b", "", "--", "-h", "--help"][:command.count]
            if name == "text":
                odd = odd[:-2]  # its help page adds links
            for code in (0, 1, 3):
                with mock.patch.object(sys, "dont_write_bytecode", False):
                    result, out, err = self.call(name, *odd, code=code)
                    self.assertFalse(sys.dont_write_bytecode)
                data = json.loads(out)
                self.assertEqual((result, err), (code, ""))
                self.assertEqual(data["argv"][1:], [*command.prefix, *odd])
                self.assertTrue(data["argv"][0].startswith("quantcheck"))
                self.assertEqual(data["name"], "__main__")
                self.assertTrue(data["no_cache_files"])
                self.assertEqual(Path(data["file"]), self.repo / SCRIPTS[name])
                self.assertEqual(Path(data["path"]), (self.repo / command.script).parent)
        self.assertEqual((sys.argv, sys.path, sys.modules["__main__"]), before)

    def test_verify_run_is_another_spelling_of_verify(self):
        first, second = (json.loads(self.call(name, self.work)[1]) for name in ("verify", "verify-run"))
        self.assertEqual(first, second)
        self.assertEqual(Path(first["file"]), self.repo / "harness/intoto.py")
        self.assertEqual(first["argv"][1:], ["verify-run", str(self.work)])

    def test_hints_never_reach_stdout_when_stderr_is_closed(self):
        with contextlib.redirect_stdout(io.StringIO()) as out, mock.patch.object(sys, "stderr", None):
            cli.note("hint")
            self.assertEqual(cli.main(["nope"]), 2)
        self.assertEqual(out.getvalue(), "")

    def test_missing_scripts_are_reported(self):
        self.assertEqual(cli.find_root(self.work / "none", self.work / "a/b/c"), (None, False))
        with mock.patch.object(cli, "find_root", return_value=(None, False)), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(cli.main(["compare"]), 2)
        self.assertIn("Reinstall", err.getvalue())

    def writes(self, target):
        return [["compare", "--out-dir", target], ["compare", "--out-dir=%s" % target],
                ["compare", "--out-dir", self.work / "out", "--kl", "--logits-dir", target],
                ["screen", "--out-dir", target], ["screen", "--out=%s" % target],
                ["text", "--save", target], ["text", "--junit=%s" % target],
                ["convert-chat", "tasks", "captures", target], ["check-exports", "candidate", target],
                ["review", "code", "screen", target]]

    def test_guard_refuses_paths_inside_the_package(self):
        for target in (self.repo / "results/new", self.package / "x", self.package,
                       self.work / "site/other/../llm_quantcheck/x"):
            for args in self.writes(target):
                with self.subTest(args=args):
                    result, out, err = self.call(*args)
                    self.assertEqual((result, out), (2, ""))
                    self.assertIn("refusing to write inside the installed package", err)

    def test_guard_sees_relative_paths_and_links(self):
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.repo)
        self.assertEqual(self.call("compare", "--out-dir", "new")[0], 2)
        os.chdir(self.work)
        self.assertEqual(self.call("compare", "--out-dir", "new")[0], 0)
        try:
            os.symlink(self.package, self.work / "link", target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("this account cannot create links")
        self.assertEqual(self.call("compare", "--out-dir", "link/new")[0], 2)

    def test_guard_reads_a_tilde_both_ways(self):
        # Some scripts expand "~" and some create a folder with that name.
        home = {"HOME": str(self.package.parent), "USERPROFILE": str(self.package.parent)}
        with mock.patch.dict(os.environ, home):
            for args in self.writes("~/llm_quantcheck/new"):
                self.assertEqual(self.call(*args)[0], 2, args)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.repo)
        with mock.patch("os.path.expanduser", side_effect=lambda p: str(self.work / "home")):
            for args in self.writes("~name/new"):
                self.assertEqual(self.call(*args)[0], 2, args)
            os.chdir(self.work)
            for args in self.writes("~name/new"):
                self.assertEqual(self.call(*args)[0], 0, args)

    def test_guard_allows_other_paths_and_every_checkout_path(self):
        for args in self.writes(self.work / "site/llm_quantcheck-results"):
            self.assertEqual(self.call(*args)[0], 0, args)
        for args in self.writes(self.repo / "my-first-record"):
            self.assertEqual(self.call(*args, installed=False)[0], 0, args)

    def test_installed_run_hides_a_surrounding_git_repository(self):
        with mock.patch.dict(os.environ, {"GIT_DIR": "elsewhere", "GIT_WORK_TREE": "elsewhere",
                                          "GIT_CEILING_DIRECTORIES": "kept"}):
            data = json.loads(self.call("screen")[1])
        self.assertEqual((data["git_dir"], data["git_work_tree"]), (None, None))
        self.assertEqual(data["ceiling"].split(os.pathsep), [str(self.package), "kept"])
        if not shutil.which("git"):
            self.skipTest("git is not installed")
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        subprocess.run(["git", "init", "-q", str(self.work)], check=True, env=env, capture_output=True)
        find = ["git", "-C", str(self.repo), "rev-parse", "--show-toplevel"]
        self.assertEqual(subprocess.run(find, env=env, capture_output=True).returncode, 0)
        env["GIT_CEILING_DIRECTORIES"] = str(self.package)
        self.assertNotEqual(subprocess.run(find, env=env, capture_output=True).returncode, 0)


class DoctorTests(unittest.TestCase):
    def test_json_report(self):
        host = "http://127.0.0.1:%d" % closed_port()
        with tempfile.TemporaryDirectory() as empty:
            proc = quantcheck("doctor", "--json", "--llama-bin", empty, OLLAMA_HOST=host)
        self.assertEqual((proc.returncode, proc.stderr), (0, ""))
        data = json.loads(proc.stdout)
        self.assertEqual(data["version"], llm_quantcheck.__version__)
        self.assertEqual((Path(data["resource_root"]), data["installed"]), (ROOT, False))
        self.assertEqual((data["ollama"]["host"], data["ollama"]["answers"]), (host, False))
        self.assertEqual(data["llama_cpp"], {"llama-perplexity": None, "llama-server": None})
        rows = {r["name"]: r for r in data["commands"]}
        self.assertEqual({n.split()[0] for n in rows}, {n.split()[0] for _, names in cli.GROUPS for n in names})
        for name in ("demo", "verify", "digests", "text --answers", "convert-chat", "check-exports", "review"):
            self.assertTrue(rows[name]["ready"])
        for name in ("text --model", "compare", "compare --prompts", "screen"):
            self.assertFalse(rows[name]["ready"])
            self.assertTrue(all(m["what"] and m["fix"] for m in rows[name]["missing"]))

    def test_text_report(self):
        with tempfile.TemporaryDirectory() as empty:
            proc = quantcheck("doctor", "--llama-bin", empty, OLLAMA_HOST="http://127.0.0.1:%d" % closed_port())
        self.assertEqual((proc.returncode, proc.stderr), (0, ""))
        self.assertRegex(proc.stdout, r"(?m)^  demo +ready$")
        self.assertRegex(proc.stdout, r"(?m)^  compare +missing: llama-perplexity\n +fix: --llama-bin points to ")
        self.assertRegex(proc.stdout, r"(?m)^  screen +missing: .+\n +fix: ")
        self.assertRegex(proc.stdout, r"(?m)^Ollama server .*, no answer \(")

    def report(self, llama_bin=None, evalplus=None, ollama=None, **env):
        """A report for a machine with everything installed, except for what the caller changes."""
        evalplus = evalplus or {"imports": True, "version": doctor.EVALPLUS, "commands": True, "detail": None}
        ollama = ollama or {"answers": True, "version": "0.0-test", "detail": None}
        clean = {k: v for k, v in os.environ.items()
                 if not k.lower().endswith("_proxy") and k not in ("OLLAMA_HOST", "OLLAMA_BIN", "LLAMA_CPP_BIN")}
        # With any *_proxy variable set, urllib ignores the proxy settings of the system.
        clean.update({"NO_PROXY": "unrelated.example", "OLLAMA_BIN": sys.executable}, **env)
        with mock.patch.dict(os.environ, clean, clear=True), \
                mock.patch.object(doctor, "check_evalplus", return_value=evalplus), \
                mock.patch.object(doctor, "ask_ollama", return_value=ollama), \
                mock.patch.object(doctor, "WINDOWS", False):
            data = doctor.report(ROOT, False, llama_bin)
        rows = {r["name"]: r for r in data["commands"]}
        return data, rows, doctor.render(data)

    def test_other_machines_are_never_contacted(self):
        ask = doctor.ask_ollama
        with mock.patch("http.client.HTTPConnection", side_effect=AssertionError("network call")) as connect, \
                mock.patch.dict(os.environ, {"OLLAMA_HOST": "http://example.com:11434"}):
            data = doctor.report(ROOT, False)
            self.assertIs(doctor.ask_ollama, ask)
            os.environ["OLLAMA_HOST"] = "::1"
            unusable = doctor.report(ROOT, False)
            # Only the addresses that quick tries by default, once for each report.
            self.assertEqual(sorted(call.args for call in connect.call_args_list),
                             sorted([(quick.HOST, port) for port, _ in quick.PORTS] * 2))
        for found, reason in ((data, "the address is not on this machine"),
                              (unusable, "OLLAMA_HOST is not a usable address")):
            self.assertFalse(found["ollama"]["answers"] or found["ollama"]["checked"])
            self.assertIn("not checked, " + reason, doctor.render(found))
            self.assertNotIn("no answer", doctor.render(found))

    def test_programs_in_the_given_folder_make_compare_ready(self):
        with tempfile.TemporaryDirectory() as folder:
            for name in ("llama-server", "llama-perplexity"):
                path = Path(folder) / name
                path.write_text("#!/bin/sh\n")
                path.chmod(0o755)
            missing = str(Path(folder) / "none")
            data, rows, _ = self.report(llama_bin=folder, LLAMA_CPP_BIN=missing)
            self.assertEqual(data["llama_cpp"]["llama-server"], str(Path(folder) / "llama-server"))
            self.assertTrue(all(r["ready"] for r in rows.values()), rows)
            _, rows, _ = self.report(LLAMA_CPP_BIN=missing, PATH=folder)
            fix = rows["compare"]["missing"][0]["fix"]
            self.assertIn("LLAMA_CPP_BIN points to %s, which is no such folder" % missing, fix)
            self.assertIn("unset it to use PATH", fix)
            (Path(folder) / "empty").mkdir()
            _, rows, _ = self.report(llama_bin=str(Path(folder) / "empty"))
            self.assertIn("has no runnable llama-perplexity", rows["compare"]["missing"][0]["fix"])
            _, rows, _ = self.report(PATH=str(Path(folder) / "empty"))
            self.assertEqual(rows["compare"]["missing"][0]["fix"], doctor.LLAMA_FIX)

    def test_screen_needs_the_evalplus_commands(self):
        broken = {"imports": True, "version": doctor.EVALPLUS, "commands": False, "detail": None}
        absent = {"imports": False, "version": None, "commands": False, "detail": "ModuleNotFoundError"}
        with mock.patch("importlib.util.find_spec", return_value=object()):
            for evalplus in (broken, absent):
                _, rows, text = self.report(evalplus=evalplus)
                self.assertFalse(rows["screen"]["ready"])
                self.assertIn("0.3.1", rows["screen"]["missing"][0]["fix"])
                self.assertRegex(text, r"(?m)^  screen +missing: evalplus")
        with mock.patch("importlib.util.find_spec", return_value=None):
            _, rows, _ = self.report(evalplus=absent)
        fix = rows["screen"]["missing"][0]["fix"]
        self.assertIn('uv tool install --force "llm-quantcheck[code]"', fix)
        self.assertIn('uvx --from "llm-quantcheck[code]" quantcheck screen', fix)
        self.assertNotIn(sys.executable, fix)
        self.assertNotIn("-m pip", fix)

    def test_screen_is_not_ready_behind_a_proxy(self):
        proxy = {"http_proxy": "http://127.0.0.1:9"}
        for host, names in (("127.0.0.1:18431", "127.0.0.1,localhost"),
                            ("[::1]:18431", "127.0.0.1,localhost,[::1]")):
            data, rows, _ = self.report(OLLAMA_HOST=host, **proxy)
            self.assertTrue(data["ollama"]["answers"])
            self.assertEqual([m["fix"] for m in rows["screen"]["missing"]],
                             ["add %s to NO_PROXY (and no_proxy)" % names])
            _, rows, _ = self.report(OLLAMA_HOST=host, NO_PROXY=names, no_proxy=names, **proxy)
            self.assertTrue(rows["screen"]["ready"], rows["screen"])

    def test_screen_on_windows_names_the_supported_systems(self):
        with mock.patch.object(doctor, "WINDOWS", True):
            found = doctor.screen_problems({"imports": False, "commands": False}, {}, None)
        self.assertEqual(found, [{"what": "macOS or Linux", "fix": "run the code screen on macOS, Linux or WSL"}])

    def serve(self, answer):
        """Answer one connection on this machine and return its address."""
        server = socket.socket()
        self.addCleanup(server.close)
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        server.settimeout(10)

        def work():
            client = server.accept()[0]
            with client:
                client.recv(4096)
                try:
                    answer(client)
                except OSError:
                    pass  # the other side stopped waiting
        thread = threading.Thread(target=work)
        thread.start()
        self.addCleanup(thread.join)
        return "http://127.0.0.1:%d" % server.getsockname()[1]

    def test_probe_survives_a_nested_reply(self):
        host = self.serve(lambda client: client.sendall(b"HTTP/1.0 200 OK\r\n\r\n" + b"[" * 4000))
        found = doctor.probe_ollama(host, lambda host: True)
        self.assertEqual((found["checked"], found["answers"]), (True, False))
        self.assertIn(found["detail"], ("RecursionError", "JSONDecodeError"))

    def test_probe_has_a_limit_for_the_whole_request(self):
        def drip(client):
            client.sendall(b"HTTP/1.0 200 OK\r\n")
            for i in range(8):
                time.sleep(0.2)
                client.sendall(b"X-%d: 1\r\n" % i)
        host = self.serve(drip)
        start = time.monotonic()
        with mock.patch.object(doctor, "PROBE_LIMIT", 0.5):
            found = doctor.probe_ollama(host, lambda host: True)
        self.assertLess(time.monotonic() - start, 1.4)
        self.assertEqual((found["answers"], found["detail"]), (False, "timed out"))

    def test_probe_reads_a_local_reply(self):
        reply = b'HTTP/1.0 200 OK\r\n\r\n{"version": "0.0-test"}'
        host = self.serve(lambda client: client.sendall(reply))
        with mock.patch.dict(os.environ, {"http_proxy": "http://127.0.0.1:9"}):
            found = doctor.probe_ollama(host, lambda host: True)
        self.assertEqual((found["answers"], found["version"]), (True, "0.0-test"))


if __name__ == "__main__":
    unittest.main()
