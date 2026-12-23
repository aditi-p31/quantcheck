"""What an endpoint run leaves when it stops, and what a later run may do with it. All servers are stand-ins."""
import errno
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest import mock

try:
    import resource
except ImportError:  # Windows
    resource = None

from test_endpoint import ROOT, SLOW, TASKS, EndpointCase, endpoint
from test_endpoint_inputs import InputCase

CHANGED = "the server changed during the run that wrote the .partial file"
REPLACED = "the .partial file was replaced or removed, and these answers are not saved."
IN_THE_FILE = "It had all 3 answers, and they are in the file of --save-answers."


# Windows does not remove or replace a file that is open, so this cannot happen there.
open_files_can_go = unittest.skipIf(os.name == "nt", "Windows keeps an open file")


class StopCase(InputCase):
    def cut(self, number):
        """The number-th chat reply cannot be read, so the run stops there and can be continued."""
        self.fake.special[self.fake.count + number] = lambda r, p: r.reply(200, b"{")

    def lines(self):
        return [json.loads(line) for line in self.partial.read_bytes().splitlines()]

    def put(self, lines):
        self.partial.write_bytes(b"".join(json.dumps(line, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
            "utf-8") + b"\n" for line in lines))

    def ollama(self, digest):
        self.fake.pages = {"/api/version": {"version": "0.1"},
                           "/api/tags": {"models": [{"name": "served-q4", "digest": digest * 64}]}}

    def llama(self, path):
        self.fake.pages = {"/v1/models": {"data": [{"id": "served-q4", "owned_by": "llamacpp", "meta": {"size": 77}}]},
                           "/props": {"model_path": path, "build_info": "b1"}}

    def vllm(self, root):
        self.fake.pages = {"/version": {"version": "0.1"},
                           "/v1/models": {"data": [{"id": "served-q4", "owned_by": "vllm", "root": root}]}}

    def pages_say(self, answer, times=1000):
        """The first GET requests get this answer. The later ones get the pages of the stand-in."""
        plain, left = self.fake.answer, [times]

        def reply(request, seen):
            if seen["method"] == "GET" and left[0]:
                left[0] -= 1
                return answer(request)
            return plain(request, seen)
        self.fake.server.answer = reply


class OtherModelTests(StopCase):
    def test_the_names_in_a_reply_that_cannot_be_used(self):
        """The reply of another model stops the run for good, also if its answer could not have been saved."""
        ways = {"finish reason": {"finish_reason": "content_filter"}, "no text": {"message": {"role": "assistant"}},
                "no choices": None}
        for number, (way, choice) in enumerate(ways.items()):
            for name, other in (("model name", {"model": "served-q2"}), ("system fingerprint", {"system_fingerprint": "fp2"})):
                with self.subTest(way=way, name=name):
                    def reply(request, prompt):
                        whole = dict(self.fake.completion(prompt, **(choice or {})), **other)
                        request.reply(200, whole if choice else dict(whole, choices=[]))
                    self.fake.special[self.fake.count + 2] = reply
                    self.assertIn("the %s in the replies changed from" % name, self.refused("--min-passed", 1))
                    asked = self.fake.count
                    self.assertIn(CHANGED, self.refused("--min-passed", 1))
                    self.assertEqual(self.fake.count, asked)
                    self.partial.unlink()

    def test_a_reply_that_is_no_object_or_names_nothing(self):
        for reply in ([], 7, None, {}, {"model": 5, "system_fingerprint": []}, {"model": ""}):
            with self.subTest(reply=reply):
                self.fake.special[self.fake.count + 2] = lambda r, p: r.reply(200, json.dumps(reply).encode())
                self.assertIn("1 of 3 answers are saved", self.refused())
                self.assertEqual(self.ask()[0], 0)
                self.answers.unlink()
                self.record.unlink()

    def test_another_value_is_a_change_at_the_first_reading(self):
        """The digest goes from a to b and back to a. Reading it again would hide the b."""
        self.ollama("a")
        readings, plain = [], self.fake.answer

        def answer(request, seen):
            if seen["path"] == "/api/tags":
                readings.append(1)
                self.ollama("b" if len(readings) == 2 else "a")
            return plain(request, seen)
        self.fake.server.answer = answer
        line = self.refused()
        self.assertIn("another model digest since the run began: '%s', then '%s'" % ("a" * 64, "b" * 64), line)
        self.assertEqual(len(readings), 2)
        self.assertIn(CHANGED, self.refused())

    def test_ctrl_c_in_the_pause_before_the_second_reading(self):
        self.ollama("a")
        self.fake.special[3] = self.then(lambda: setattr(self.fake, "pages", {}))
        with mock.patch.object(endpoint.time, "sleep", side_effect=KeyboardInterrupt):
            code, out, err = self.ask()
        self.assertEqual((code, out), (130, ""), err)
        self.assertIn("this run cannot be continued", err.splitlines()[-1])
        self.assertNotIn("Run the same command again", err)
        self.ollama("a")
        self.assertIn(CHANGED, self.refused())

    def test_another_folder_with_the_same_file_name(self):
        for kind, first, then in ((self.llama, "/models/base/ggml.gguf", "/models/tuned/ggml.gguf"),
                                  (self.vllm, "/models/base/ckpt", "/models/tuned/ckpt")):
            with self.subTest(path=first):
                kind(first)
                self.fake.special[self.fake.count + 2] = self.then(lambda: kind(then))
                line = self.refused("--min-passed", 1)
                self.assertIn("a model file in another folder since the run began. Its name is the same.", line)
                self.assertIn(CHANGED, self.refused())
                self.partial.unlink()
                # The same between two parts of one run.
                kind(first)
                self.cut(2)
                self.refused()
                kind(then)
                self.assertIn("in another folder since the run began. Its name is the same. No task was sent.", self.refused())
                kind(first)
                self.assertEqual(self.ask()[0], 0)
                self.answers.unlink()
                self.record.unlink()

    def test_an_empty_path_at_first_is_a_missing_fact(self):
        self.llama("")
        self.fake.special[self.fake.count + 2] = self.then(lambda: self.llama("/models/m.gguf"))
        code, _, err = self.ask()
        self.assertEqual((code, "another folder" in err), (0, False), err)

    def test_no_folder_of_the_server_is_shown(self):
        cases = [(self.llama, path, "m.gguf") for path in (
            "/srv/acme/m.gguf", "acme/m.gguf", "models/acme/m.gguf", "C:/acme/m.gguf", "C:\\acme\\m.gguf", "~/acme/m.gguf")]
        cases += [(self.vllm, root, name) for root, name in (
            ("/srv/acme/ckpt", "ckpt"), ("srv/acme/ckpt", "ckpt"), ("C:/acme/ckpt", "ckpt"), ("D:\\acme\\ckpt", "ckpt"),
            ("./acme", "acme"), ("acme/ckpt/", "ckpt"), ("maker/one", "maker/one"))]
        for number, (kind, path, name) in enumerate(cases):
            with self.subTest(path=path):
                kind(path)
                answers = self.work / ("%d.jsonl" % number)
                code, out, err = self.ask(answers=answers)
                self.assertEqual(code, 0, err)
                record = Path(str(answers) + ".run.json").read_text()
                self.assertEqual(json.loads(record)["reported"]["server"]["model_file"], name)
                self.assertIn("model_file='%s'" % name, err)
                self.assertNotIn("sha256=", err)
                self.assertNotIn("model_path", record + err)
                if name != "acme":
                    self.assertNotIn("acme", record + out + err)


class ReplayTests(StopCase):
    def replies(self, new_ids):
        """Replies with an id for each. With new_ids=False a cache gives the old ones again."""
        plain, made = type(self.fake).completion, {}

        def completion(prompt, **choice):
            made[prompt] = made.get(prompt, 0) + 1
            return dict(plain(self.fake, prompt, **choice), id="chatcmpl-%s-%d" % (prompt, made[prompt] if new_ids else 1))
        self.fake.completion = completion

    def test_the_replies_of_the_baseline_again(self):
        base = self.work / "base.json"
        self.replies(new_ids=False)
        self.assertEqual(self.ask("--save", base, answers=self.work / "1.jsonl")[0], 0)
        code, out, err = self.ask("--baseline", base, "--fail-on-regression")
        self.assertEqual((code, out), (2, ""), err)
        self.assertIn("the same reply ids, so no server computed them again", err.splitlines()[-1])
        self.assertTrue(self.answers.exists() and self.record.exists())
        code, _, err = self.ask("--baseline", base, answers=self.work / "3.jsonl")
        self.assertEqual((code, err.count("so no server computed them again")), (0, 1), err)
        self.replies(new_ids=True)
        for answers in ("4.jsonl", "5.jsonl"):
            code, _, err = self.ask("--baseline", base, "--fail-on-regression", answers=self.work / answers)
        self.assertEqual((code, err.count("byte for byte")), (0, 0), err)

    def test_two_replies_share_an_id(self):
        """Older Ollama versions pick the ids from only 999 numbers, so two replies of a longer run often share one."""
        base, plain = self.work / "base.json", type(self.fake).completion
        ids = {task["prompt"]: "chatcmpl-%d" % number for task, number in zip(TASKS, (7, 7, 8))}
        self.fake.completion = lambda prompt, **choice: dict(plain(self.fake, prompt, **choice), id=ids[prompt])
        self.assertEqual(self.ask("--save", base, answers=self.work / "1.jsonl")[0], 0)
        code, out, err = self.ask("--baseline", base, "--fail-on-regression")
        self.assertEqual((code, out), (2, ""), err)
        self.assertIn("the same reply ids, so no server computed them again", err.splitlines()[-1])
        ids[TASKS[2]["prompt"]] = "chatcmpl-7"  # one new id is enough: these are new replies
        code, _, err = self.ask("--baseline", base, "--fail-on-regression", answers=self.work / "3.jsonl")
        self.assertEqual((code, err.count("byte for byte")), (0, 0), err)

    def test_the_same_bytes_with_only_one_id(self):
        """All replies have the same id, or there is only one reply."""
        for number, tasks in enumerate((TASKS, TASKS[:1])):
            self.tasks.write_text("".join(json.dumps(task) + "\n" for task in tasks), encoding="utf-8")
            base = self.work / ("base%d.json" % number)
            self.assertEqual(self.ask("--save", base, answers=self.work / ("a%d.jsonl" % number))[0], 0)
            code, _, err = self.ask("--baseline", base, "--fail-on-regression", answers=self.work / ("b%d.jsonl" % number))
            self.assertEqual((code, err.count("byte for byte those behind --baseline. There is only one reply id")), (0, 1), err)


class PartialFileTests(StopCase):
    def test_other_settings(self):
        self.cut(3)
        self.refused()
        good = self.lines()
        for change in ({"top_p": 0.1}, {"temperature": False}, {"temperature": 0.0}, {"stream": 0}):
            with self.subTest(change=change):
                self.put([dict(good[0], requested=dict(good[0]["requested"], **change))] + good[1:])
                asked, before = self.fake.count, self.partial.read_bytes()
                self.assertIn("holds answers for other settings than those of this command", self.refused("--min-passed", 1))
                self.assertEqual((self.fake.count, self.partial.read_bytes()), (asked, before))
        self.put(good)
        self.assertEqual(self.ask()[0], 0)

    def test_a_damaged_row_is_found_before_a_request(self):
        self.cut(3)
        self.refused()
        good = self.lines()

        def mark(value):
            return lambda row: row["collected"].update(no_finish_reason=value)
        ways = {"no model name": lambda row: row.pop("model"), "model name": lambda row: row.update(model=["m"]),
                "another model": lambda row: row.update(model="served-q2"),
                "another fingerprint": lambda row: row.update(system_fingerprint="fp2"),
                "null mark": mark(None), "empty mark": mark({}), "text as mark": mark("x"),
                "mark without choices": mark({"usage": {}}), "no notes": lambda row: row.pop("collected")}
        for (way, change), number in ((w, n) for w in ways.items() for n in (1, 2)):
            with self.subTest(way=way, row=number):
                rows = json.loads(json.dumps(good))
                change(rows[number])
                self.put(rows)
                asked, before = self.fake.count, self.partial.read_bytes()
                self.assertIn("the .partial file is damaged or not from this command", self.refused())
                self.assertEqual((self.fake.count, self.partial.read_bytes()), (asked, before))

    @open_files_can_go
    def test_a_file_that_was_removed_or_replaced_during_the_run(self):
        def replace():
            data = self.partial.read_bytes()
            self.partial.unlink()
            self.partial.write_bytes(data)
        for number, change in ((2, self.partial.unlink), (3, self.partial.unlink), (2, replace), (3, replace)):
            with self.subTest(number=number, change=change):
                self.fake.special[self.fake.count + number] = self.then(lambda: change())
                code, out, err = self.ask()
                self.assertEqual((code, out), (2, ""), err)
                self.assertIn(REPLACED, err.splitlines()[-1])
                self.assertNotIn("answers are saved", err)
                self.assertFalse(self.answers.exists() or self.record.exists())
                if self.partial.exists():
                    self.partial.unlink()

    @open_files_can_go
    def test_ctrl_c_after_the_file_was_removed(self):
        def stop(*_):
            self.partial.unlink()
            raise KeyboardInterrupt
        with mock.patch.object(endpoint, "read_reply", side_effect=self.after_one(stop)):
            code, _, err = self.ask()
        self.assertEqual(code, 130)
        self.assertIn(REPLACED, err.splitlines()[-1])
        self.assertNotIn("Run the same command again", err)

    def after_one(self, stop):
        plain, calls = endpoint.read_reply, []

        def reply(*args):
            calls.append(1)
            return plain(*args) if len(calls) == 1 else stop()
        return reply

    @open_files_can_go
    def test_a_change_of_the_model_is_noted_in_a_copy_with_the_name(self):
        def switch(request, prompt):
            data = self.partial.read_bytes()
            self.partial.unlink()
            self.partial.write_bytes(data)
            request.reply(200, dict(self.fake.completion(prompt), model="served-q2"))
        self.fake.special[2] = switch
        code, _, err = self.ask()
        self.assertEqual((code, err.count(REPLACED)), (2, 1), err)
        self.assertIn("changed from 'served-q4' to 'served-q2'", err.splitlines()[-1])
        self.assertIn(CHANGED, self.refused())

    @open_files_can_go
    def test_a_change_of_the_model_is_not_noted_in_another_file(self):
        def switch(request, prompt):
            self.partial.unlink()
            self.partial.write_bytes(b"my notes\n")
            request.reply(200, dict(self.fake.completion(prompt), model="served-q2"))
        self.fake.special[2] = switch
        self.assertEqual(self.ask()[0], 2)
        self.assertEqual(self.partial.read_bytes(), b"my notes\n")


class NoteTests(StopCase):
    """The reason why a run cannot be continued cannot be written into the .partial file."""

    def switch(self, *patches):
        def reply(request, prompt):
            for patch in patches:
                patch.start()
                self.addCleanup(patch.stop)
            request.reply(200, dict(self.fake.completion(prompt), model="served-q2"))
        self.fake.special[self.fake.count + 3] = reply
        try:
            code, out, err = self.ask()
        finally:
            for patch in patches:
                patch.stop()
        self.assertEqual((code, out), (2, ""), err)
        self.assertIn("changed from 'served-q4' to 'served-q2'", err.splitlines()[-1])
        return err.splitlines()[-2]

    @staticmethod
    def failing(name, only=lambda *args: True):
        plain = getattr(os, name)

        def call(*args, **kwargs):
            if only(*args):
                raise OSError(errno.ENOSPC, "No space left on device")
            return plain(*args, **kwargs)
        return mock.patch.object(os, name, call)

    def is_partial(self, path, *_):
        return str(path) == str(self.partial)

    def test_the_file_can_only_be_emptied(self):
        line = self.switch(self.failing("write"), self.failing("unlink", self.is_partial))
        self.assertTrue(line.endswith("so that file was emptied. It could not be removed"), line)
        self.assertEqual(self.partial.read_bytes(), b"")
        asked = self.fake.count
        self.assertEqual((self.ask()[0], self.fake.count - asked), (0, 3))  # no answer of the first run is used

    def test_the_file_can_only_be_removed(self):
        line = self.switch(self.failing("write"), self.failing("ftruncate"))
        self.assertTrue(line.endswith("so that file is removed with its answers"), line)
        self.assertFalse(self.partial.exists())

    def test_nothing_can_be_done(self):
        line = self.switch(self.failing("write"), self.failing("ftruncate"), self.failing("unlink", self.is_partial))
        self.assertTrue(line.endswith("Delete it yourself, and do not continue it"), line)
        self.assertNotIn("removed with its answers", line)
        self.assertTrue(self.partial.exists())

    @unittest.skipIf(resource is None or os.geteuid() == 0, "needs a file size limit and a folder that is read-only")
    def test_a_full_disk_and_a_read_only_folder(self):
        limits = resource.getrlimit(resource.RLIMIT_FSIZE)

        def fill(request, prompt):
            resource.setrlimit(resource.RLIMIT_FSIZE, (self.partial.stat().st_size, limits[1]))
            self.work.chmod(0o500)
            request.reply(200, dict(self.fake.completion(prompt), model="served-q2"))
        self.fake.special[3] = fill
        try:
            err = self.ask()[2]
        finally:
            resource.setrlimit(resource.RLIMIT_FSIZE, limits)
            self.work.chmod(0o700)
        self.assertTrue(err.splitlines()[-2].endswith("so that file was emptied. It could not be removed"), err)
        self.assertEqual((self.ask()[0], self.fake.count), (0, 6))


# Runs one command and ends it before the STEP-th change of a file after the last answer. HOW is kill or ctrl-c.
CHILD = """
import errno, os, sys
sys.path.insert(0, sys.argv[1])
from llm_quantcheck import cli, endpoint
how, step, links = sys.argv[2], int(sys.argv[3]), sys.argv[4] == "links"
endpoint.PAUSE, count = 0, [0, False]
def wrap(name):
    plain = getattr(os, name)
    def call(*args, **kwargs):
        if count[1]:
            count[0] += 1
            if count[0] == step:
                if how == "kill":
                    os._exit(99)
                count[1] = False
                raise KeyboardInterrupt
        if name == "link" and not links:
            raise OSError(errno.ENOTSUP, "Operation not supported")
        return plain(*args, **kwargs)
    setattr(os, name, call)
for name in ("link", "unlink", "rmdir", "mkdir", "open", "write", "fsync", "ftruncate", "chmod", "close"):
    wrap(name)
finish, script = endpoint.Run.finish, cli.run_script
def armed(run):
    count[1] = True
    finish(run)
def scoring(*args):
    count[1] = False
    return script(*args)
endpoint.Run.finish, cli.run_script = armed, scoring
sys.exit(cli.main(sys.argv[5:]))
"""


class LastStepTests(StopCase):
    """A run is ended at every point of its last step. Its answers are never lost and never passed off as new ones."""

    def child(self, how, step, links):
        env = {k: v for k, v in os.environ.items() if k != "QC_TEST_KEY"}
        done = subprocess.run([sys.executable, "-B", "-c", CHILD, str(ROOT / "src"), how, str(step), links, "endpoint",
                               "--tasks", str(self.tasks), "--url", self.fake.url, "--model", "served-q4",
                               "--save-answers", str(self.answers)], env=env, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, universal_newlines=True)
        return done.returncode, done.stderr

    def clean(self):
        for path in (self.answers, self.record, self.partial):
            if path.exists():
                path.unlink()

    def every_step(self, how, links):
        plain, step, named = type(self.fake).completion, 0, 0
        self.assertEqual(self.child(how, 0, links)[0], 0)
        whole = self.answers.read_bytes()
        while True:
            step += 1
            self.clean()
            self.fake.completion = lambda prompt, **choice: plain(self.fake, prompt, **choice)
            code, err = self.child(how, step, links)
            if code == 0:
                break
            with self.subTest(how=how, links=links, step=step):
                kept = {p: p.read_bytes() for p in (self.answers, self.record, self.partial) if p.exists()}
                asked = self.fake.count
                # From now on the server has other answers. The user runs the same command again.
                self.fake.completion = lambda prompt, **choice: plain(self.fake, prompt, **dict(
                    choice, message={"role": "assistant", "content": "nonsense"}))
                code, _, err = self.ask()
                self.assertEqual((self.answers.read_bytes(), self.fake.count), (whole, asked), err)
                self.assertFalse(self.partial.exists() and code == 0)
                if code:
                    self.assertTrue(IN_THE_FILE in err or "the file already exists" in err, err)
                # The user has moved the finished answers away first.
                if self.answers in kept and kept[self.answers] == whole:
                    named += 1
                    self.clean()
                    if self.partial in kept:
                        self.partial.write_bytes(kept[self.partial])
                    code, out, err = self.ask()
                    if code == 0:
                        self.assertEqual(self.fake.count - asked, 3, err)
                    else:
                        self.assertIn("A new run does not use these answers", err)
        self.assertGreater(step, 10)
        self.assertGreater(named, 0)

    def test_killed(self):
        self.every_step("kill", "links")

    def test_ctrl_c(self):
        self.every_step("ctrl-c", "links")

    def test_killed_on_a_disk_without_hard_links(self):
        self.every_step("kill", "no links")

    def test_a_ctrl_c_after_the_answers_got_their_name(self):
        plain = endpoint.Run.place

        def place(run, path, data):
            plain(run, path, data)
            if path == str(self.answers):
                raise KeyboardInterrupt
        with mock.patch.object(endpoint.Run, "place", place, create=True):
            code, _, err = self.ask()
        self.assertEqual(code, 130, err)
        self.assertIn("The answers are saved but not scored.", err.splitlines()[-1])
        self.assertNotIn("Run the same command again", err)
        self.assertEqual(self.files().keys(), {"tasks.jsonl", "answers.jsonl", "answers.jsonl.run.json"})


class NameAndFolderTests(StopCase):
    def no_links(self):
        return mock.patch.object(os, "link", side_effect=OSError(errno.ENOTSUP, "Operation not supported"))

    def nothing_sent(self, words, *more, **known):
        line = self.refused(*more, **known)
        self.assertIn(words, line)
        self.assertEqual((self.fake.server.seen, self.files().keys()), ([], {"tasks.jsonl"}))

    def test_an_empty_name(self):
        for name in ("", str(self.work) + os.sep):
            code, out, err = self.call("endpoint", "--tasks", self.tasks, "--url", self.fake.url, "--model", "served-q4",
                                       "--save-answers", name)
            self.assertEqual((code, out, err), (2, "", "quantcheck endpoint: --save-answers needs a file name.\n"))
        self.assertEqual((self.fake.server.seen, self.files().keys()), ([], {"tasks.jsonl"}))

    @unittest.skipIf(os.name == "nt", "other limits for names")
    def test_a_name_that_is_too_long_only_for_the_record(self):
        longest = os.pathconf(str(self.work), "PC_NAME_MAX") - len(".run.json")
        self.nothing_sent("a file with this name cannot be finished in this folder", answers=self.work / ("a" * (longest + 1)))
        self.assertEqual(self.ask(answers=self.work / ("a" * longest))[0], 0)

    def test_a_disk_without_hard_links(self):
        with self.no_links():
            code, out, err = self.ask()
        self.assertEqual(code, 0, err)
        self.assertEqual(self.files().keys(), {"tasks.jsonl", "answers.jsonl", "answers.jsonl.run.json"})
        if os.name != "nt":
            self.assertEqual({p.stat().st_mode & 0o777 for p in (self.answers, self.record)}, {0o600})
        first = self.answers.read_bytes()
        self.assertEqual(self.ask(answers=self.work / "2.jsonl")[1], out)
        self.assertEqual((self.work / "2.jsonl").read_bytes(), first)

    def test_the_files_of_the_screen_need_hard_links(self):
        for option in ("--save", "--junit"):
            with self.no_links():
                self.nothing_sent(option + ": a file with this name cannot be finished in this folder", option,
                                  self.work / "out")

    def test_a_file_that_appears_stays_on_a_disk_without_hard_links(self):
        self.fake.special[3] = self.then(lambda: self.answers.write_text("mine"))
        with self.no_links():
            code, _, err = self.ask()
        self.assertEqual((code, self.answers.read_text()), (2, "mine"), err)
        self.assertTrue(self.partial.exists())
        self.assertFalse(self.record.exists())

    def test_a_finish_that_fails_can_be_done_in_another_folder(self):
        plain = Path.open

        def full(path, *args, **kwargs):
            if path.name == "record" and self.fake.count == 3:
                raise OSError(errno.ENOSPC, "No space left on device")
            return plain(path, *args, **kwargs)
        opened = os.open

        def full_too(path, *args, **kwargs):
            if str(path) in (str(self.answers), str(self.record)):
                raise OSError(errno.ENOSPC, "No space left on device")
            return opened(path, *args, **kwargs)
        with mock.patch.object(Path, "open", full), mock.patch.object(os, "open", full_too):
            line = self.refused()
        self.assertIn("3 of 3 answers are saved in the .partial file.", line)
        self.assertIn("move that file to another folder, keep its name, and run the same command with --save-answers there",
                      line)
        other = self.work / "other"
        other.mkdir()
        self.partial.rename(other / self.partial.name)
        self.assertEqual((self.ask(answers=other / self.answers.name)[0], self.fake.count), (0, 3))


class ServerNotReadyTests(StopCase):
    PASSING = {"429": lambda r: r.reply(429), "500": lambda r: r.reply(500), "502": lambda r: r.reply(502),
               "503": lambda r: r.reply(503), "504": lambda r: r.reply(504),
               "cut": lambda r: r.reply(200, b'{"data"', length=99), "closed": lambda r: r.connection.close()}

    def test_a_page_that_fails_once_at_the_start(self):
        for number, (way, answer) in enumerate(self.PASSING.items()):
            with self.subTest(way=way):
                self.llama("/m/a.gguf")
                self.pages_say(answer, times=1)
                answers = self.work / ("%d.jsonl" % number)
                code, _, err = self.ask(answers=answers)
                self.assertEqual((code, err.count("Asking again in")), (0, 1), err)
                record = json.loads(Path(str(answers) + ".run.json").read_text())
                self.assertEqual(record["reported"]["server"]["model_file"], "a.gguf")

    def test_a_server_that_does_not_get_ready(self):
        for way, answer in self.PASSING.items():
            with self.subTest(way=way):
                self.pages_say(answer)
                line = self.refused()
                self.assertIn("the server is not ready: ", line)
                self.assertIn(" for /v1/models, 4 times in a row. No task was sent.", line)
                self.assertEqual((self.fake.count, self.files().keys()), (0, {"tasks.jsonl"}))

    def test_a_slow_page(self):
        plain = endpoint.Server.send

        def send(server, path, *args, **kwargs):
            if path.endswith("/models"):
                kwargs["timeout"] = SLOW / 4
            return plain(server, path, *args, **kwargs)
        self.pages_say(lambda r: endpoint.time.sleep(SLOW))
        with mock.patch.object(endpoint.Server, "send", send):
            self.assertIn("the server is not ready: no complete reply for /v1/models, 4 times in a row", self.refused())
        self.assertEqual(self.fake.count, 0)

    def test_what_still_means_no_such_page(self):
        ways = {"404": lambda r: r.reply(404), "401": lambda r: r.reply(401), "501": lambda r: r.reply(501),
                "web page": lambda r: r.reply(200, b"<html>"), "list": lambda r: r.reply(200, b"[]")}
        for number, (way, answer) in enumerate(ways.items()):
            with self.subTest(way=way):
                self.pages_say(answer)
                code, _, err = self.ask(answers=self.work / ("%d.jsonl" % number))
                self.assertEqual((code, err.count("Asking again")), (0, 0), err)

    def test_a_stopped_run_is_not_continued_by_a_server_that_is_not_ready(self):
        self.llama("/m/a.gguf")
        self.cut(3)
        self.refused()
        self.pages_say(self.PASSING["503"])
        line = self.refused()
        self.assertIn("No task was sent.", line)
        self.assertIn("2 of 3 answers are saved in the .partial file. Run the same command again to continue.", line)
        self.fake.server.answer = self.fake.answer
        self.assertEqual((self.ask()[0], self.fake.count), (0, 4))

    def test_a_connection_that_the_system_gave_up(self):
        """Its error is a TimeoutError too, but it has a number. The time of --timeout has not passed."""
        for gone in (OSError(errno.ETIMEDOUT, "Operation timed out"), OSError(errno.EHOSTUNREACH, "No route to host")):
            with self.subTest(error=gone), mock.patch.object(endpoint.socket, "create_connection", side_effect=gone):
                line = self.refused("--timeout", 300)
                self.assertIn("cannot reach the host in --url (", line)
                self.assertNotIn("within 300 seconds", line)

    def test_the_time_of_a_request_has_passed(self):
        self.fake.special[1] = lambda r, p: endpoint.time.sleep(2 * SLOW)
        self.assertIn("no complete answer to task 1 of 3 within %g seconds" % SLOW, self.refused("--timeout", SLOW))


del EndpointCase, InputCase, StopCase  # they have no tests of their own


if __name__ == "__main__":
    unittest.main()
