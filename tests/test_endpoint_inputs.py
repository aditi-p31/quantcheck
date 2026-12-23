"""An endpoint run goes by the files it read at the start, never harms them, and does not hide what the server did."""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import threading
import unittest
from unittest import mock

try:
    import resource
except ImportError:  # Windows
    resource = None

from test_endpoint import TASKS, EndpointCase, cli, endpoint

CHANGED = ("quantcheck endpoint: the --%s file changed during the run or is gone. This run used only what it had read "
           "before\n")


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class InputCase(EndpointCase):
    def easier(self):
        """The answer key as it would have to be for a full score."""
        return self.tasks.read_text(encoding="utf-8").replace('"exact": "7"', '"exact": "eight"')

    def then(self, change):
        """A reply that comes after a change on this side."""
        def reply(request, prompt):
            change()
            request.reply(200, self.fake.completion(prompt))
        return reply

    def on_page(self, number, change):
        """Do something when the server is asked for its number-th page about itself."""
        plain, self.pages_read = self.fake.answer, 0

        def answer(request, seen):
            if seen["method"] == "GET":
                self.pages_read += 1
                if self.pages_read == number:
                    change()
            return plain(request, seen)
        self.fake.server.answer = answer

    def before_scoring(self, change):
        run = cli.run_script

        def later(*args):
            change()
            return run(*args)
        return mock.patch.object(cli, "run_script", side_effect=later)


class OneAnswerKeyTests(InputCase):
    def test_a_changed_answer_key_does_not_change_the_result(self):
        """The server answers "eight" for the sum. A key that says so from the second answer on must not make it right."""
        score, first = self.work / "score.json", sha(self.tasks)
        easier = self.easier()
        self.fake.special[2] = self.then(lambda: self.tasks.write_text(easier))
        code, out, err = self.ask("--save", score, "--min-passed", 3)
        report = json.loads(out)
        self.assertEqual((code, report["passed"], report["gates_failed"]), (1, 2, ["below_minimum"]))
        self.assertEqual(json.loads(self.record.read_text())["requested"]["tasks_sha256"], first)
        self.assertEqual(json.loads(score.read_text())["tasks_sha256"], first)
        self.assertEqual(err.count(CHANGED % "tasks"), 1)
        self.assertEqual(self.tasks.read_text(), easier)  # the file of the user stays as the user wants it

    def test_every_moment_and_every_kind_of_change(self):
        _, plain, err = self.ask(answers=self.work / "plain.jsonl")
        self.assertNotIn("changed during the run", err)
        whole, easier = self.tasks.read_bytes(), self.easier()

        def swap():
            other = self.work / "other"
            other.write_text(easier)
            os.replace(other, self.tasks)
        changes = {"rewritten": lambda: self.tasks.write_text(easier), "replaced": swap, "deleted": self.tasks.unlink,
                   "emptied": lambda: self.tasks.write_bytes(b""), "cut": lambda: self.tasks.write_bytes(whole[:-20]),
                   "a folder": lambda: (self.tasks.unlink(), self.tasks.mkdir())}
        if hasattr(os, "mkfifo"):
            changes["a pipe"] = lambda: (self.tasks.unlink(), os.mkfifo(self.tasks))
        moments = ("before the first request", "between two answers", "after the last answer", "before the scoring")
        for number, (moment, (kind, change)) in enumerate((m, c) for m in moments for c in changes.items()):
            with self.subTest(moment=moment, kind=kind):
                if self.tasks.is_dir():
                    self.tasks.rmdir()
                elif self.tasks.exists():
                    self.tasks.unlink()
                self.tasks.write_bytes(whole)
                self.fake.special, self.fake.server.answer = {}, self.fake.answer
                scoring = contextlib.nullcontext()
                if moment == "between two answers":
                    self.fake.special[self.fake.count + 2] = self.then(change)
                elif moment == "before the scoring":
                    scoring = self.before_scoring(change)
                else:
                    self.on_page(1 if moment == "before the first request" else 3, change)
                score, path = self.work / ("%d.json" % number), self.work / ("%d.jsonl" % number)
                with scoring:
                    code, out, err = self.ask("--save", score, answers=path)
                self.assertEqual((code, out), (0, plain), err)
                self.assertEqual(err.count(CHANGED % "tasks"), 1, err)
                saved = json.loads(Path(str(path) + ".run.json").read_text())
                self.assertEqual([saved["requested"]["tasks_sha256"], json.loads(score.read_text())["tasks_sha256"]],
                                 [hashlib.sha256(whole).hexdigest()] * 2)

    def test_a_run_that_stops_after_a_change(self):
        first, easier = self.tasks.read_text(), self.easier()
        self.fake.special[2] = self.then(lambda: self.tasks.write_text(easier))
        self.fake.special[3] = lambda r, p: r.reply(200, b"{")
        code, _, err = self.ask()
        self.assertEqual((code, err.count(CHANGED % "tasks")), (2, 1))
        self.assertIn("cannot be read as JSON", err.splitlines()[-1])
        saved, seen = self.partial.read_bytes(), len(self.fake.server.seen)
        self.assertIn("holds answers for another --tasks file", self.refused("--min-passed", 3))
        self.assertEqual((self.partial.read_bytes(), len(self.fake.server.seen)), (saved, seen))  # nothing was sent
        self.tasks.write_text(first)
        self.fake.special[4] = self.then(lambda: self.tasks.write_text(easier))
        code, out, err = self.ask("--min-passed", 3)
        self.assertEqual((code, json.loads(out)["passed"], err.count(CHANGED % "tasks")), (1, 2, 1), err)

    def test_a_changed_baseline_does_not_change_the_result(self):
        good, weak = self.work / "good.json", self.work / "weak.json"
        self.assertEqual(self.ask("--save", good, answers=self.work / "1.jsonl")[0], 0)

        def wrong(request, prompt):
            request.reply(200, self.fake.completion(prompt, message={"role": "assistant", "content": "no"}))
        self.fake.special[4] = wrong
        self.assertEqual(self.ask("--save", weak, answers=self.work / "2.jsonl")[0], 0)
        self.fake.special = {7: wrong, 8: self.then(lambda: good.write_bytes(weak.read_bytes()))}
        code, out, err = self.ask("--baseline", good, "--fail-on-regression", answers=self.work / "3.jsonl")
        self.assertEqual((code, json.loads(out)["newly_failed"], err.count(CHANGED % "baseline")), (1, 1, 1), err)

    def test_answers_that_another_program_changes_before_the_scoring(self):
        score = self.work / "score.json"
        with self.before_scoring(lambda: self.answers.write_text(self.answers.read_text().replace("eight", "7"))):
            code, out, err = self.ask("--save", score, "--min-passed", 3)
        self.assertEqual((code, json.loads(out)["passed"], err.count(CHANGED % "save-answers")), (1, 2, 1), err)
        self.assertEqual(json.loads(score.read_text())["source"]["answers_sha256"],
                         json.loads(self.record.read_text())["answers_sha256"])

    def test_no_copy_of_the_tasks_stays_behind(self):
        folder = self.work / "temporary"
        folder.mkdir()
        with mock.patch("tempfile.tempdir", str(folder)):
            self.fake.special[1] = self.then(lambda: self.assertEqual(list(folder.iterdir()), []))
            self.assertEqual(self.ask()[0], 0)
            self.assertEqual(self.ask("--min-passed", 9, answers=self.work / "b.jsonl")[0], 2)
        self.assertEqual(list(folder.iterdir()), [])
        full = OSError(28, "No space left on device")
        with mock.patch.object(endpoint.tempfile, "TemporaryDirectory", side_effect=full):
            count = len(self.fake.server.seen)
            self.assertIn("cannot read or write a file (No space left on device)",
                          self.ask(answers=self.work / "c.jsonl")[2])
            self.assertEqual(len(self.fake.server.seen), count)

    def test_a_full_disk_before_the_scoring(self):
        copies = endpoint.private_copies

        def later(args, inputs):
            if "save_answers" in inputs:
                raise OSError(28, "No space left on device")
            return copies(args, inputs)
        with mock.patch.object(endpoint, "private_copies", side_effect=later):
            code, out, err = self.ask("--min-passed", 1)
        self.assertEqual((code, out, self.answers.exists()), (2, "", True))
        self.assertIn("the answers are saved but not scored (No space left on device). Score them with quantcheck text", err)

    @unittest.skipUnless(hasattr(os, "mkfifo"), "needs named pipes")
    def test_a_pipe_is_read_once(self):
        """A shell gives such a name for --tasks <(command). A second reading would wait for ever."""
        pipe, data = self.work / "pipe", self.tasks.read_bytes()
        os.mkfifo(pipe)
        threading.Thread(target=pipe.write_bytes, args=(data,), daemon=True).start()
        self.tasks = pipe
        code, out, err = self.ask()
        self.assertEqual((code, json.loads(out)["passed"]), (0, 2), err)
        self.assertNotIn("changed during the run", err)

    @unittest.skipUnless(os.path.exists("/dev/stdin"), "needs /dev/stdin")
    def test_a_file_as_standard_input_is_no_change(self):
        """On macOS a second reading of /dev/stdin goes on where the first one ended, so it gives nothing."""
        before = os.dup(0)
        self.addCleanup(os.close, before)
        self.addCleanup(os.dup2, before, 0)
        with open(self.tasks, "rb") as stream:
            os.dup2(stream.fileno(), 0)
        self.tasks = "/dev/stdin"
        code, out, err = self.ask()
        self.assertEqual((code, json.loads(out)["passed"]), (0, 2), err)
        self.assertNotIn("changed during the run", err)


class FilesOfTheUserTests(InputCase):
    def test_no_output_can_take_the_place_of_an_input(self):
        """Every file that a run writes against every file that it reads, under another name for the same file too."""
        base = self.work / "base.json"
        self.assertEqual(self.ask("--save", base, answers=self.work / "first.jsonl")[0], 0)
        kept = {"tasks": self.tasks.read_bytes(), "baseline": base.read_bytes()}
        tried = 0
        for output in ("", ".partial", ".run.json", "--save", "--junit"):
            for name in kept:
                for form in ("same", "relative", "dotted", "input is a link", "output is a link", "hard link",
                             "other case"):
                    if os.name == "nt" and ("link" in form or form == "relative"):  # the folder can be on another drive
                        continue
                    tried += 1
                    folder = self.work / str(tried)
                    folder.mkdir()
                    written = folder / ("a.jsonl" + output if output.startswith(".") else "a.jsonl")
                    given = {"tasks": folder / "t", "baseline": folder / "b"}
                    if form in ("same", "relative", "dotted", "input is a link"):
                        given[name] = written
                    for key, path in given.items():
                        path.write_bytes(kept[key])
                    target = given[name]
                    if form == "input is a link":
                        given[name] = folder / "link"
                        given[name].symlink_to(target)
                    elif form == "output is a link":
                        written.symlink_to(target)
                    elif form == "hard link":
                        os.link(target, written)
                    elif form == "other case":
                        given[name] = target = written.with_name(written.name.upper())
                        os.replace(folder / ("t" if name == "tasks" else "b"), target)
                    if form == "relative":
                        given[name] = os.path.relpath(written)
                    elif form == "dotted":
                        given[name] = os.path.join(folder, "..", folder.name, written.name)
                    more = [output, written] if output.startswith("--") else []
                    self.tasks = given["tasks"]
                    with self.subTest(output=output or "answers", input=name, form=form):
                        code, _, err = self.ask("--baseline", given["baseline"], *more,
                                                answers=folder / ("other.jsonl" if more else "a.jsonl"))
                        self.assertEqual(target.read_bytes(), kept[name], err)
                        self.assertIn(code, (2,) if form != "other case" else (0, 2), err)
        self.assertGreaterEqual(tried, 30)


class SwitchTests(InputCase):
    def other(self, request, prompt):
        request.reply(200, dict(self.fake.completion(prompt), model="served-q2"))

    def test_another_model_for_one_answer_cannot_be_hidden_by_a_second_try(self):
        for number, more in enumerate(((), ("--expect-model", "served-q4"))):
            with self.subTest(more=more):
                self.answers = self.work / ("%d.jsonl" % number)
                self.fake.special[self.fake.count + 2] = self.other
                line = self.refused(*more)
                self.assertIn("changed from 'served-q4' to 'served-q2' at task 2 of 3. That answer was not saved. Start "
                              "again with a new name", line)
                seen = len(self.fake.server.seen)
                self.assertIn("the server changed during the run that wrote the .partial file", self.refused(*more))
                self.assertEqual(len(self.fake.server.seen), seen)

    def test_the_folders_in_a_model_name_are_not_shown(self):
        for number, (other, words) in enumerate((("/home/ana/q2.gguf", "'q2.gguf'"), ("/home/bob/q4.gguf", "the same name in another folder"))):
            self.answers = self.work / ("%d.jsonl" % number)
            self.fake.model = "/home/ana/q4.gguf"
            self.fake.special[self.fake.count + 2] = lambda r, p, other=other: r.reply(200, dict(self.fake.completion(p), model=other))
            line = self.refused()
            self.assertIn("the model name in the replies changed from 'q4.gguf' to %s at task 2 of 3." % words, line)
            self.assertNotRegex(line, "ana|bob")

    def test_the_wrong_server_for_a_continued_run_costs_no_answer(self):
        """No answer of the second run was saved, so the first server can still finish the run."""
        self.fake.special = {2: lambda r, p: r.reply(200, b"{"), 3: self.other}
        self.refused()
        saved = self.partial.read_bytes()
        self.assertIn("changed from 'served-q4' to 'served-q2' at task 2 of 3. That answer was not saved. Go back to the "
                      "server as it was, or start again with a new name", self.refused())
        self.assertEqual(self.partial.read_bytes(), saved)
        self.assertEqual(self.ask()[0], 0)


@unittest.skipUnless(resource, "needs a limit for the size of a file")
class FullDiskTests(InputCase):
    """A run that cannot be continued says why and cannot be continued, also if its .partial file cannot grow."""

    def fill(self):
        """From now on every write behind the end of the .partial file fails, as on a full disk."""
        limit = self.partial.stat().st_size, resource.getrlimit(resource.RLIMIT_FSIZE)[1]
        resource.setrlimit(resource.RLIMIT_FSIZE, limit)

    def stops_and_starts_anew(self, reason):
        limits = resource.getrlimit(resource.RLIMIT_FSIZE)
        try:
            code, out, err = self.ask()
        finally:
            resource.setrlimit(resource.RLIMIT_FSIZE, limits)
        self.assertEqual((code, out), (2, ""), err)
        self.assertIn(reason, err.splitlines()[-1])
        self.assertRegex(err.splitlines()[-2], r"the reason below could not be noted in the \.partial file \(.+\), so that "
                                               "file is removed with its answers$")
        self.assertEqual(self.files().keys(), {"tasks.jsonl"})
        asked = len(self.fake.chats())
        code, _, err = self.ask()
        self.assertEqual((code, len(self.fake.chats()) - asked), (0, 3), err)  # no answer of the first run is used
        self.answers.unlink()
        self.record.unlink()

    def test_another_model_for_one_answer(self):
        def other(request, prompt):
            self.fill()
            request.reply(200, dict(self.fake.completion(prompt), model="served-q2"))
        for number in (2, 3):
            with self.subTest(number=number):
                self.fake.special = {self.fake.count + number: other}
                self.stops_and_starts_anew("changed from 'served-q4' to 'served-q2' at task %d of 3" % number)

    def test_another_model_file_after_the_last_answer(self):
        def pages(root):
            self.fake.pages = {"/version": {"version": "0.1"}, "/v1/models": {"data": [
                {"id": "served-q4", "owned_by": "vllm", "root": root}]}}
        pages("maker/one")
        self.on_page(3, lambda: (self.fill(), pages("maker/two")))
        self.stops_and_starts_anew("reported another model file since the run began: 'maker/one', then 'maker/two'. The "
                                   "answers can be mixed")

    def test_another_name_of_the_partial_file_keeps_its_content(self):
        other = self.work / "other name"

        def switch(request, prompt):
            os.link(self.partial, other)
            self.fill()
            request.reply(200, dict(self.fake.completion(prompt), model="served-q2"))
        self.fake.special = {self.fake.count + 3: switch}
        limits = resource.getrlimit(resource.RLIMIT_FSIZE)
        try:
            self.assertEqual(self.ask()[0], 2)
        finally:
            resource.setrlimit(resource.RLIMIT_FSIZE, limits)
        self.assertFalse(self.partial.exists())
        self.assertIn(b"served-q4", other.read_bytes())

    def test_an_answer_that_ended_without_a_text(self):
        def nothing(request, prompt):
            self.fill()
            request.reply(200, self.fake.completion(prompt, finish_reason=None, message={"role": "assistant", "content": ""}))
        for number in (1, 3):
            with self.subTest(number=number):
                self.fake.special = {self.fake.count + number: nothing}
                self.stops_and_starts_anew("the reply to task %d of 3 cannot be used: it has no finish reason and no text"
                                           % number)


class TokenCountTests(InputCase):
    over = "the server reported more completion tokens than the %d asked for in %d of 3 answers: task %s. The result does "
    unknown = "the server reported no number of completion tokens in %d of 3 answers: task %s. Nothing shows"

    def run_with(self, number, *more):
        path = self.work / ("%d.jsonl" % number)
        code, out, err = self.ask(*more, answers=path)
        return code, out, err, json.loads(Path(str(path) + ".run.json").read_text())

    def test_more_tokens_than_asked_for(self):
        code, plain, err, record = self.run_with(1, "--min-passed", 2, "--max-tokens", 3)  # exactly the limit
        self.assertNotIn("completion tokens", err)
        self.assertFalse([key for key in record if "token" in key])
        got, out, err, record = self.run_with(2, "--min-passed", 2, "--max-tokens", 1)
        self.assertEqual((got, out), (code, plain))  # the result does not change
        self.assertIn(self.over % (1, 3, "1, 2, 3"), err)
        self.assertNotIn("no number of completion tokens", err)
        self.assertEqual(record["answers_over_the_token_limit"], {"count": 3, "asked_for": 1, "tasks": [
            {"task": n, "id": t["id"], "completion_tokens": 3} for n, t in enumerate(TASKS, 1)]})

    def test_a_missing_count_has_its_own_words(self):
        def reply(usage):
            return lambda r, p: r.reply(200, dict(self.fake.completion(p), usage=usage))
        self.fake.special = {1: reply(None), 2: reply({"prompt_tokens": 9}),
                             3: reply({"prompt_tokens": 9, "completion_tokens": 129, "total_tokens": 138})}
        code, out, err, record = self.run_with(1)
        self.assertEqual((code, json.loads(out)["passed"]), (0, 2))
        self.assertIn(self.over % (128, 1, "3"), err)
        self.assertIn(self.unknown % (2, "1, 2"), err)
        self.assertEqual((record["answers_over_the_token_limit"]["count"], record["answers_without_a_token_count"]), (1, 2))

    def test_the_count_of_an_answer_from_an_earlier_part_and_without_a_finish_reason(self):
        usage = {"prompt_tokens": 9, "completion_tokens": 200, "total_tokens": 209}
        self.fake.special = {1: lambda r, p: r.reply(200, dict(self.fake.completion(p, finish_reason=None), usage=usage)),
                             2: lambda r, p: r.reply(200, b"{")}
        self.refused()
        code, _, err = self.ask()
        self.assertEqual(code, 0, err)
        self.assertIn(self.over % (128, 1, "1"), err)
        self.assertEqual(json.loads(self.record.read_text())["answers_over_the_token_limit"]["tasks"],
                         [{"task": 1, "id": "queue", "completion_tokens": 200}])


if __name__ == "__main__":
    unittest.main()
