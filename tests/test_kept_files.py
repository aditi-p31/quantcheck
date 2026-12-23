"""No file of a user gets lost in quick and sweep, and no result is there that was not earned.

Stand-in servers on this machine only. No model, no download.
"""
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT / "src")]
from llm_quantcheck import card, cli, endpoint, outcome, quick, sweep  # noqa: E402
from pack_server import all_but, good, known_tasks  # noqa: E402
import test_compare_fp16 as llama  # noqa: E402
import test_sweep  # noqa: E402
from test_quick import QuickCase  # noqa: E402

COMPARE = ROOT / "examples/compare/llama3.2-1b-instruct/report.json"
MINE = "a file of the user"
CHECKS = json.dumps({"id": "one", "prompt": "What is 2 + 2? Answer with the number only.", "checks": {"exact": "4"}}) + "\n"


def tree(folder):
    """Every name below a folder with its content, without following links."""
    found = {}
    for top, folders, files in os.walk(str(folder)):
        for name in folders + files:
            path = os.path.join(top, name)
            found[os.path.relpath(path, str(folder))] = (
                os.readlink(path) if os.path.islink(path) else Path(path).read_bytes() if os.path.isfile(path) else None)
    return found


def put(path, text=MINE):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(text, encoding="utf-8")


class SweepCase(test_sweep.SweepCase):
    def setUp(self):
        super().setUp()
        self.one = ("--target", "a=%s m:q8" % self.server.url, "--out-dir", "out")
        self.two = (*self.one, "--target", "b=%s m:q4" % self.server.url)

    def last(self, out):
        return out.splitlines()[-1]

    def refused(self, *args, words, command="sweep"):
        """Exit 2 with one line, no request, and nothing in the folder of the test is changed."""
        before, asked = tree(self.work), len(self.server.server.seen)
        code, out, err = self.call(*args, command=command)
        self.assertEqual((code, out), (2, ""), err)
        self.assertEqual(len(err.splitlines()), 1, err)
        self.assertIn(words, err)
        self.assertEqual((tree(self.work), len(self.server.server.seen)), (before, asked))


class OwnFolderTests(SweepCase):
    def test_a_folder_that_no_sweep_began_stays_as_it_is(self):
        for name, text in (("tasks.jsonl", MINE), ("TASKS.jsonl", MINE), ("baseline.private.json", MINE), ("records/a.private.json", MINE),
                           ("answers/a.private.jsonl", MINE), ("cards/a.md", MINE), ("unfinished/records/a.private.json", MINE),
                           (".lock", "4711"), ("index.json", MINE), ("index.json", "[]"), ("index.json", '{"version": 1}'),
                           ("index.json", '{"schema": "quantcheck.sweep.v1"}'), ("table.md", MINE)):
            for more in ((), ("--force",)):
                with self.subTest(name=name, text=text, more=more):
                    put("out/" + name, text)
                    self.refused(*self.one, *more, words="Give ")
                    shutil.rmtree("out")

    def test_the_index_of_a_sweep_in_the_folder_of_a_user(self):
        self.assertEqual(self.sweep(*self.one)[0], 0)
        put("mine/tasks.jsonl", CHECKS)
        shutil.copyfile("out/index.json", "mine/index.json")
        self.refused(*self.one[:-1], "mine", words="tasks.jsonl in --out-dir is not the file that the sweep wrote")

    def test_a_stop_at_every_step_and_a_second_start(self):
        """Ctrl-C at each file that is put in its place."""
        replace, stops = os.replace, 0
        for number in range(1, 40):
            count = []

            def stop(source, target, **more):
                count.append(1)
                if len(count) == number:
                    raise KeyboardInterrupt
                return replace(source, target, **more)
            with mock.patch.object(os, "replace", stop):
                code = self.sweep(*self.two)[0]
            if code != 130:
                break
            stops += 1
            code, _, err = self.sweep(*self.two)
            self.assertEqual(code, 0, (number, err))
            self.assertEqual(self.sweep("--check", "out")[0], 0, number)
            shutil.rmtree("out")
        self.assertGreater(stops, 10)

    def test_a_stop_in_a_second_run_and_then_another_target(self):
        """The index names the files that are there, not the ones that the stopped run replaced."""
        replace, stops = os.replace, 0
        for number in range(1, 40):
            count = []
            self.server.models["m:q8"] = good
            self.assertEqual(self.sweep(*self.two)[0], 0)

            def stop(source, target, **more):
                count.append(1)
                if len(count) == number:
                    raise KeyboardInterrupt
                return replace(source, target, **more)
            self.server.models["m:q8"] = all_but("snow-color-es")
            with mock.patch.object(os, "replace", stop):
                code = self.sweep(*self.two, "--force")[0]
            if code != 130:
                break
            stops += 1
            self.sweep("--target", "b=%s m:q4" % self.server.url, "--out-dir", "out")
            code, out, err = self.sweep("--check", "out")
            self.assertEqual(code, 0, (number, out, err))
            shutil.rmtree("out")
        self.assertGreater(stops, 10)

    def test_a_stop_before_the_first_answer(self):
        with mock.patch.object(endpoint, "main", return_value=130):
            self.assertEqual(self.sweep(*self.two)[0], 130)
        self.assertIn("has not finished", self.sweep("--check", "out")[2])
        code, _, err = self.sweep(*self.two)
        self.assertEqual((code, self.server.chats()), (0, 44), err)
        self.assertEqual(self.sweep("--check", "out")[0], 0)

    def test_a_target_that_was_stopped_in_its_last_step_is_asked_again(self):
        """A killed program leaves the mark of a finished run in the .partial file. quantcheck endpoint does not go on from it."""
        place = endpoint.Run.place
        for first in (True, False):  # killed before or after the answers have their name
            def stop(run, path, data):
                if str(path).endswith(".private.jsonl"):
                    if not first:
                        place(run, path, data)
                    shutil.copytree("out/unfinished", "killed")
                    raise KeyboardInterrupt
                return place(run, path, data)
            with mock.patch.object(endpoint.Run, "place", stop):
                self.assertEqual(self.sweep(*self.one)[0], 130)
            shutil.rmtree("out/unfinished")
            os.rename("killed", "out/unfinished")
            left = {name: data for name, data in tree("out/unfinished").items() if data}
            self.assertEqual(len(left), 2 if first else 3)
            code, _, err = self.sweep(*self.one)
            self.assertEqual(code, 0, err)
            self.assertEqual(self.sweep("--check", "out")[0], 0)
            now = tree("out/unfinished")
            self.assertEqual({name: now.get(name + ".kept-1") for name in left}, left)
            shutil.rmtree("out")

    def test_another_task_file_or_baseline_in_the_folder_is_named(self):
        self.assertEqual(self.call("--base-url", self.server.url, "--model", "m:q8", "--out-dir", "old")[0], 0)
        run = (*self.one, "--baseline", "old/record.private.json")
        self.assertEqual(self.sweep(*run)[0], 0)
        for name in ("tasks.jsonl", "baseline.private.json"):
            path = Path("out", name)
            data = path.read_bytes()

            def link():
                Path("same").write_bytes(data)
                os.symlink(os.path.abspath("same"), str(path))
            for make in (lambda: put(path), lambda: os.mkdir(str(path)), link):
                path.unlink()
                make()
                self.refused(*run, words=name + " in --out-dir is ")
                self.refused(*self.one, words=name + " in --out-dir is ")
                shutil.rmtree(str(path)) if path.is_dir() else path.unlink()
                path.write_bytes(data)
        self.assertEqual(self.sweep(*run)[0], 0)
        self.assertEqual(self.sweep("--check", "out")[0], 0)
        # Without a stored baseline a file with this name is not from the sweep either.
        self.assertEqual(self.sweep(*self.one)[0], 0)
        put("out/baseline.private.json")
        self.refused(*self.one, words="baseline.private.json in --out-dir is not the file that the sweep wrote")

    def test_a_link_at_a_name_of_the_sweep_is_not_followed(self):
        self.assertEqual(self.sweep(*self.one)[0], 0)
        for name in (".lock", "index.json", "records", "answers", "cards", "unfinished"):
            shutil.copytree("out", "whole")
            path = Path("out", name)
            if path.exists():
                os.rename(str(path), "elsewhere")
            else:
                os.mkdir("elsewhere")
            os.symlink(os.path.abspath("elsewhere"), str(path))
            for more in ((), ("--force",)):
                self.refused(*self.one, *more, words=name + " in --out-dir is a link")
            path.unlink()
            shutil.rmtree("out")
            os.rename("whole", "out")
            shutil.rmtree("elsewhere") if os.path.isdir("elsewhere") else os.unlink("elsewhere")

    def kept(self, *names):
        """The content of a user is still below the folder, at the name with .kept-1."""
        for name in names:
            path = Path("out", name + ".kept-1")
            self.assertEqual(os.readlink(str(path)) if path.is_symlink() else path.read_text(encoding="utf-8"), MINE, name)

    def test_files_that_no_sweep_wrote_are_kept(self):
        self.assertEqual(self.sweep(*self.one)[0], 0)
        names = ("records/b.private.json", "answers/b.private.jsonl", "answers/b.private.jsonl.run.json", "cards/b.md", "table.md",
                 "unfinished/records/b.private.json", "unfinished/answers/b.private.jsonl", "cards/a.md", "table.csv")
        for name in names[:-2]:
            put("out/" + name)
        for name in names[-2:]:
            Path("out", name).unlink()
            os.symlink(MINE, "out/" + name)
        code, _, err = self.sweep(*self.two)
        self.assertEqual(code, 0, err)
        self.kept(*names)
        self.assertFalse(Path(MINE).exists())
        self.assertIn("table.md in --out-dir is not a file that index.json names. It is kept as table.md.kept-1", err)
        self.assertEqual(self.sweep("--check", "out")[0], 0)
        # A next start leaves them alone, and puts nothing else aside.
        before = sorted(tree("out"))
        self.assertEqual(self.sweep(*self.two)[0], 0)
        self.assertEqual(sorted(tree("out")), before)

    def test_files_that_are_made_while_the_sweep_works_are_kept(self):
        names = ("records/a.private.json", "answers/a.private.jsonl", "cards/a.md", "table.csv", "table.jsonl", "table.md",
                 "tasks.jsonl", "index.json", "baseline.private.json")
        done = []

        def makes(task, answer):
            if not done:
                for name in names:
                    put("out/" + name)
                    done.append(name)
            return answer, "stop"
        self.server.models["makes"] = makes
        code, _, err = self.sweep("--target", "a=%s makes" % self.server.url, "--out-dir", "out")
        self.assertEqual(code, 0, err)
        self.kept(*names)
        self.assertEqual(self.sweep("--check", "out")[0], 0)

    def test_the_card_of_a_target_without_counts_goes_only_if_it_is_ours(self):
        self.assertEqual(self.sweep(*self.one)[0], 0)
        self.server.models["m:q8"] = lambda task, answer: ("x", "content_filter")
        self.assertEqual(self.sweep(*self.one, "--force")[0], 4)
        self.assertEqual(os.listdir("out/cards"), [])
        put("out/cards/a.md")
        self.assertEqual(self.sweep(*self.one, "--force")[0], 4)
        self.kept("cards/a.md")

    def test_a_folder_of_an_earlier_version_goes_on(self):
        """An index without other_files. Its table does not say that the baseline was not compared."""
        run = (*self.two, "--baseline", "a")
        self.assertEqual(self.sweep(*run)[0], 1)
        index, table = Path("out/index.json"), Path("out/table.md")
        data, text = json.loads(index.read_text(encoding="utf-8")), table.read_text(encoding="utf-8")
        del data["other_files"]
        table.write_bytes(text.replace(" (not compared)", "").encode("ascii"))
        data["files"]["table.md"] = card.sha256(table.read_bytes())
        index.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(self.sweep("--check", "out")[0], 0)
        shutil.copytree("out", "half")
        self.assertEqual(self.sweep(*run)[0], 1)
        self.assertIn("(not compared)", table.read_text(encoding="utf-8"))
        # Stopped after the first of two targets: such an index has no digests.
        data.update(complete=False, files={}, targets=data["targets"][:1])
        Path("half/index.json").write_text(json.dumps(data), encoding="utf-8")
        chats = self.server.chats()
        self.assertEqual(self.sweep(*run[:3], "half", *run[4:])[0], 1)
        self.assertEqual((self.server.chats(), self.sweep("--check", "half")[0]), (chats + 22, 0))

    def test_an_edited_list_of_other_files_is_named(self):
        self.assertEqual(self.sweep(*self.one)[0], 0)
        path = Path("out/index.json")
        path.write_text(path.read_text(encoding="utf-8").replace('"other_files": []', '"other_files": ["x"]'), encoding="utf-8")
        self.assertIn("other_files: it has a name that is not in files", self.sweep("--check", "out")[1])


class ComparisonTests(SweepCase):
    def test_a_target_is_not_its_own_baseline(self):
        self.refused(*self.one, "--baseline", "a", words="--baseline is the only target, so nothing would be compared")

    def test_the_saved_record_of_a_target_is_not_its_baseline(self):
        """The stand-in gives every reply one id. Without --force nothing would be asked, with it the baseline would be replaced."""
        self.assertEqual(self.sweep(*self.one)[0], 0)
        record = "out/records/a.private.json"
        os.symlink(record, "link.json")
        os.link(record, "hard.json")
        for name in (record, "./out/../" + record, self.work / record, "link.json", "hard.json"):
            for run in (self.one, self.two, (*self.one, "--force")):
                self.refused(*run, "--baseline", name, words="--baseline is the file in which this --out-dir keeps the record of the "
                                                             "target a. ")
        # Another target can be compared with it, and a new folder is the way that the line names.
        run = ("--target", "b=%s m:q4" % self.server.url, "--baseline", record, "--out-dir")
        self.assertEqual([self.sweep(*run, name)[0] for name in ("new", "out")], [1, 1])

    def test_a_target_whose_record_is_a_copy_of_the_baseline_is_asked_again(self):
        self.assertEqual(self.sweep(*self.one)[0], 0)
        put("copy.json", json.dumps(json.loads(Path("out/records/a.private.json").read_text(encoding="utf-8")), indent=2))
        run, plain = (*self.one, "--baseline", "copy.json"), self.server.models["m:q8"]

        def asks(code, number, *more):
            """The exit code of this start and how many answers it asked for."""
            before = self.server.chats()
            found, _, err = self.sweep(*run, *more)
            self.assertEqual((found, self.server.chats() - before), (code, number), err)
            return err
        # No start that ends without a new answer makes the old record count.
        with mock.patch.object(endpoint, "main", return_value=130):
            self.assertIn("a: its saved record is the same as the baseline, so it is asked again", asks(130, 0))
        self.server.models["m:q8"] = lambda task, answer: ("x", "content_filter")
        asks(4, 1)
        asks(4, 1, "--force")
        self.assertEqual(self.rows()["a"]["state"], "no_answer")
        self.server.models["m:q8"] = all_but("snow-color-es", "small-sum")
        asks(1, 22)
        self.assertEqual(self.rows()["a"]["newly_failed"], "1")
        self.assertIn("skipped, its record exists", asks(1, 0))
        # The same answers again, from a run of their own. The next start leaves them alone.
        self.server.models["m:q8"] = plain
        asks(0, 22, "--force")
        self.assertIn("skipped, its record exists", asks(0, 0))
        self.assertEqual(self.sweep("--check", "out")[0], 0)

    def test_a_card_of_a_record_and_the_same_record(self):
        self.assertEqual(self.sweep(*self.one)[0], 0)
        record = "out/records/a.private.json"
        os.symlink(record, "link.json")
        for name in (record, "link.json"):
            self.refused("--tasks", "builtin:smoke", "--baseline", name, record, command="card",
                         words="RESULT and --baseline are the same file, so nothing would be compared. Give the record of another run")

    def test_the_baseline_is_never_called_within_the_limits(self):
        self.server.models["same"] = all_but("snow-color-es")
        run = ("--target", "a=%s m:q8" % self.server.url, "--target", "b=%s same" % self.server.url, "--baseline", "a")
        code, out, err = self.sweep(*run, "--out-dir", "o")
        self.assertEqual(code, 0, err)
        self.assertTrue(self.last(out).endswith("every target that was compared is within the limits of this sweep. The baseline a "
                                                "itself was not compared."), self.last(out))
        self.assertIn("| a (baseline) | m:q8 | m:q8 | 21 of 22 | - | measured (not compared) |", out)
        self.assertIn(" 0 | within_limits | ", out)
        self.assertIn("Records saved: 2. Targets with an answer: 2 of 2. Comparisons made: 1 of 1.", self.sweep("--check", "o")[1])
        code, out, _ = self.sweep(*run, "--min-passed", 22, "--out-dir", "o")
        self.assertEqual(code, 1)
        self.assertIn("| flagged (not compared) |", out)
        self.assertTrue(self.last(out).endswith("The baseline a itself was not compared."), self.last(out))

    def test_two_labels_for_one_model_are_named(self):
        code, out, _ = self.sweep("--target", "a=%s m:q8" % self.server.url, "--target", "b=%s/ m:q8" % self.server.url,
                                  "--baseline", "a", "--out-dir", "o")
        self.assertEqual(code, 0)
        self.assertIn("The same model as the baseline: b. This shows only whether a second run gives the same answers.", self.last(out))

    def test_records_answers_and_comparisons_are_counted_apart(self):
        run = (*self.two, "--target", "c=http://127.0.0.1:9/v1 m")
        self.assertEqual(self.sweep(*run)[0], 4)
        self.assertIn("Records saved: 2. Targets with an answer: 2 of 3. Comparisons made: none, there is no baseline.",
                      self.sweep("--check", "out")[1])
        self.assertEqual(self.sweep(*run, "--baseline", "c")[0], 4)
        self.assertIn("Records saved: 2. Targets with an answer: 2 of 3. Comparisons made: 0 of 2.", self.sweep("--check", "out")[1])
        del self.server.models["m:q4"]
        self.assertEqual(self.sweep(*run, "--baseline", "a", "--force")[0], 4)  # the older record of b stays
        self.assertIn("Records saved: 2. Targets with an answer: 1 of 3. Comparisons made: 0 of 2.", self.sweep("--check", "out")[1])

    def cached(self):
        """A server behind a cache: the same request gets the old reply, with its old id."""
        server, replies, plain = self.serve({"m": good}), {}, {}
        answer = server.answer

        def ask(request, body):
            if body is None:
                return answer(request, body)
            key, reply = json.dumps(body, sort_keys=True), request.reply
            if key not in replies:
                request.reply = lambda code, data=None: plain.update(code=code, data=dict(data, id="id-%d" % len(replies)))
                answer(request, body)
                replies[key] = dict(plain)
            reply(**replies[key])
        server.answer = ask
        return server

    def test_answers_that_no_server_computed_again_are_no_comparison(self):
        server = self.cached()
        run = ("--target", "a=%s m" % server.url, "--target", "b=%s m" % server.url, "--baseline", "a", "--out-dir", "o")
        code, out, _ = self.sweep(*run)
        self.assertEqual(code, 4)
        row = self.rows("o")["b"]
        self.assertEqual((row["state"], row["result"], row["passed"]), ("not_compared", "", "22"))
        self.assertIn("with the same reply ids, so no server computed them again", row["reason"])
        self.assertIn("does not help for b. Follow the reason above, with a new --out-dir.", self.last(out))
        self.assertNotIn("another --baseline", self.last(out))
        self.assertIn("Comparisons made: 0 of 1.", self.sweep("--check", "o")[1])
        ask = ("--base-url", server.url, "--model", "m", "--out-dir")
        self.assertEqual(self.call(*ask, "one")[0], 0)
        code, out, err = self.call(*ask, "two", "--baseline", "one/record.private.json", "--json", "r.json")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("With --baseline this run would test nothing", err)
        self.assertEqual(json.loads(Path("r.json").read_text(encoding="utf-8"))["targets"][0]["state"], "no_answer")
        self.assertNotIn("card.md", os.listdir("two"))

    def test_the_same_answers_with_one_reply_id_are_named(self):
        """The stand-in gives every reply one id, so nothing shows whether the answers were computed again."""
        words = "all answers are byte for byte those behind the baseline. There is only one reply id"
        ask = ("--base-url", self.server.url, "--model", "m:q8", "--out-dir")
        self.assertEqual(self.call(*ask, "one")[0], 0)
        code, _, err = self.call(*ask, "two", "--baseline", "one/record.private.json")
        self.assertEqual((code, words in err), (0, True))
        code, _, err = self.sweep(*self.one, "--baseline", "one/record.private.json")
        self.assertEqual((code, "a: " + words in err), (0, True))
        code, _, err = self.sweep(*self.two[:2], "--target", "b=%s m:q8" % self.server.url, "--baseline", "a", "--out-dir", "o")
        self.assertEqual((code, "b: " + words in err, "a: " + words in err), (0, True, False))


class ChangedInputTests(SweepCase):
    """The files of the user change while the server answers."""

    def after(self, number, change):
        calls = []

        def answer(task, right):
            calls.append(1)
            if len(calls) == number:
                change()
            return ("5" if task["id"] == "small-sum" else right), "stop"
        return answer

    def test_one_task_file_for_a_whole_run(self):
        prompts = list(known_tasks())[:2]
        text, easy = ("".join(json.dumps({"id": "t%d" % i, "prompt": p, "checks": check}) + "\n" for i, p in enumerate(prompts))
                      for check in ({"exact": "4711"}, {"max_chars": 4000}))
        for number in (1, 2, 3, 4):
            Path("mine.jsonl").write_text(text, encoding="utf-8")
            self.server.models["x"] = self.after(number, lambda: Path("mine.jsonl").write_text(easy, encoding="utf-8"))
            run = ("--tasks", "mine.jsonl", "--min-passed", 1)
            if number < 3:
                code, out, err = self.call("--base-url", self.server.url, "--model", "x", *run, "--out-dir", "q%d" % number)
                self.assertEqual(code, 1, err)
                self.assertIn("Measured: 0 of 2 tasks passed", out)
                Path("mine.jsonl").write_text(text, encoding="utf-8")
                self.server.models["x"] = self.after(number, lambda: Path("mine.jsonl").write_text(easy, encoding="utf-8"))
            folder = "s%d" % number
            code, _, err = self.sweep("--target", "a=%s x" % self.server.url, "--target", "b=%s x" % self.server.url, *run,
                                      "--out-dir", folder)
            self.assertEqual(code, 1, err)
            self.assertEqual([r["passed"] for r in self.rows(folder).values()], ["0", "0"])
            self.assertEqual(Path(folder, "tasks.jsonl").read_text(encoding="utf-8"), text)
            self.assertEqual(self.sweep("--check", folder)[0], 0)

    def test_the_task_file_changes_between_two_readings_at_the_start(self):
        """The bytes that are hashed are the bytes that are graded."""
        put("mine.jsonl", CHECKS)
        read = card.read

        def once(path, what):
            data = read(path, what)
            if what == "--tasks":
                put("mine.jsonl", CHECKS.replace('"4"', '"5"'))
            return data
        with mock.patch.object(card, "read", once):
            suite = outcome.Suite(ROOT, "mine.jsonl")
        self.assertEqual((suite.tasks[0]["checks"]["exact"], Path(suite.path).read_text(encoding="utf-8")), ("4", CHECKS))
        folder = suite.folder
        del suite
        self.assertFalse(os.path.exists(folder))

    def test_one_baseline_file_for_a_whole_run(self):
        ask = ("--base-url", self.server.url, "--model")
        self.server.models.update(low=all_but("small-sum", "copy-code"), full=good)
        for name in ("low", "full"):
            self.assertEqual(self.call(*ask, name, "--out-dir", name)[0], 0)

        def change():
            shutil.copyfile("low/record.private.json", "base.json")
        for number in (1, 22):
            shutil.copyfile("full/record.private.json", "base.json")
            self.server.models["x"] = self.after(number, change)
            code, out, err = self.call(*ask, "x", "--baseline", "base.json", "--out-dir", "q%d" % number)
            self.assertEqual(code, 1, err)
            self.assertIn("Newly failed against the baseline: 1.", out)
            shutil.copyfile("full/record.private.json", "base.json")
            digest = card.sha256(Path("base.json").read_bytes())
            self.server.models["x"] = self.after(number, change)
            code, _, err = self.sweep("--target", "a=%s x" % self.server.url, "--baseline", "base.json", "--out-dir", "s%d" % number)
            self.assertEqual(code, 1, err)
            self.assertEqual(self.rows("s%d" % number)["a"]["baseline_record_sha256"], digest)
            self.assertEqual(self.sweep("--check", "s%d" % number)[0], 0)

    def test_a_record_that_changes_while_later_targets_are_asked(self):
        """The record of the baseline is replaced by a weaker one while the next target answers."""
        self.server.models.update(low=all_but("small-sum", "copy-code"), full=good)
        self.assertEqual(self.sweep("--target", "z=%s low" % self.server.url, "--out-dir", "low")[0], 0)

        def change():
            for name in ("records/%s.private.json", "answers/%s.private.jsonl", "answers/%s.private.jsonl.run.json"):
                shutil.copyfile("low/" + name % "z", "out/" + name % "f")
        self.server.models["x"] = self.after(5, change)
        run = ("--target", "f=%s full" % self.server.url, "--target", "x=%s x" % self.server.url, "--baseline", "f", "--out-dir", "out")
        code, out, _ = self.sweep(*run)
        self.assertEqual(code, 4)
        rows = self.rows()
        self.assertEqual([(r["state"], r["result"]) for r in rows.values()], [("no_answer", ""), ("not_compared", "")])
        self.assertIn("its saved files were changed while the sweep was working", rows["f"]["reason"])
        self.assertIn("Run the same command again to go on", self.last(out))
        code, _, err = self.sweep(*run)
        self.assertEqual((code, self.rows()["x"]["newly_failed"]), (1, "1"), err)
        self.assertEqual(self.sweep("--check", "out")[0], 0)

    def test_a_switched_model_stops_both_commands(self):
        """The server names another model after some answers. The last line sends nobody back to the same command."""
        plain = self.server.answer

        def switched(request, body):
            if body and self.server.chats() > 5:
                reply = request.reply
                request.reply = lambda code, data=None: reply(code, dict(data, model="other"))
            return plain(request, body)
        self.server.answer = switched
        code, out, err = self.call("--base-url", self.server.url, "--model", "m:q8", "--out-dir", "q")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("Start again with a new --out-dir", err)
        self.server.server.seen.clear()
        code, out, _ = self.sweep(*self.one)
        self.assertEqual(code, 4)
        self.assertIn("does not help for a. Follow the reason above, with a new --out-dir.", self.last(out))


    def test_a_server_that_is_another_one_at_the_second_start(self):
        """Nothing was sent then. The last line says to bring the first server back, and not only to repeat the command."""
        page = self.server.pages["/api/version"] = {"version": "0.1.0"}
        self.server.pages["/api/tags"] = {"models": []}
        ask = ("--base-url", self.server.url, "--model", "m:q8", "--out-dir", "q")
        for name, run in (("sweep", self.one), ("quick", ask)):
            self.server.models["m:q8"] = self.after(4, lambda: self.server.models.update({"m:q8": None}))
            self.assertNotEqual(self.call(*run, command=name)[0], 0)
            self.server.models["m:q8"] = good
            page["version"] = "0.2.0"
            chats = self.server.chats()
            code, out, err = self.call(*run, command=name)
            self.assertEqual((code, self.server.chats()), (4 if name == "sweep" else 2, chats))
            self.assertIn("For a, first remove the cause that the reason above names. Then the same command goes on."
                          if name == "sweep" else "Remove this cause first. Then the same command goes on from the saved answers.",
                          self.last(out) if name == "sweep" else err)
            page["version"] = "0.1.0"
            self.assertEqual(self.call(*run, command=name)[0], 0)
            self.assertEqual(self.server.chats(), chats + 18)


class ResultNameTests(SweepCase):
    def test_a_name_that_quick_uses_itself(self):
        ask = ("--base-url", self.server.url, "--model", "m:q8", "--out-dir")
        os.mkdir("out")
        os.symlink("out", "link")
        for name in ("record.private.json", "card.md", "answers.jsonl", "answers.jsonl.partial", "answers.jsonl.run.json", "run.json",
                     "result_files.json"):
            for path in ("out/" + name, "out/" + name.upper(), "link/" + name, "./out/../out/" + name, self.work / "out" / name):
                for option in ("--json", "--junit"):
                    self.refused(*ask, "out", option, path, command="quick", words=option + ": this command needs this name")
            self.refused(*ask, "link", "--json", "out/" + name, command="quick", words="--json: this command needs this name")
        self.refused(*ask, "new", "--json", "new", command="quick", words="--json: this command needs this name")
        self.refused(*ask, "new", "--json", "r.json", "--junit", "R.json", command="quick", words="two outputs have the same name")
        self.assertEqual(self.call(*ask, "out", "--json", "out/summary.json", "--junit", "out/summary.xml")[0], 0)
        self.assertLessEqual({"summary.json", "summary.xml", "card.md"}, set(os.listdir("out")))

    def test_a_name_in_the_folder_of_a_sweep(self):
        for path in ("out", "OUT", "./x/../out"):
            os.makedirs("x", exist_ok=True)
            self.refused(*self.one, "--json", path, words="must not be in the folder of --out-dir")
        os.mkdir("out")
        os.symlink("out", "link")
        for path in ("out/r.json", "out/table.csv", "link/index.json", "out/.lock"):
            self.refused(*self.one, "--junit", path, words="must not be in the folder of --out-dir")
        self.refused(*self.one, "--json", "r.json", "--junit", "R.json", words="two outputs have the same name")

    def test_every_file_that_was_asked_for_is_there(self):
        for limit, want in ((1, 0), (22, 1)):
            for command, run in (("sweep", self.one[:2]), ("quick", ("--base-url", self.server.url, "--model", "m:q8"))):
                name = "%s%d" % (command, want)
                code, _, err = self.call(*run, "--min-passed", limit, "--out-dir", name, "--json", name + ".json", "--junit", name + ".xml",
                                         command=command)
                self.assertEqual(code, want, err)
                self.assertEqual(json.loads(Path(name + ".json").read_text(encoding="utf-8"))["exit_code"], want)
                self.assertIn("<testsuites", Path(name + ".xml").read_text(encoding="utf-8"))

    def test_a_file_that_is_made_during_the_run_stays(self):
        def makes(path):
            return lambda task, answer: (put(path), (answer, "stop"))[1]
        self.server.models.update(x=makes("r.json"), y=makes("q/result_files.json"))
        code, _, err = self.sweep("--target", "a=%s x" % self.server.url, "--out-dir", "s", "--json", "r.json")
        self.assertEqual(code, 2)
        self.assertIn("a file with the name of --junit or --json was made during the run", err)
        self.assertEqual(Path("r.json").read_text(encoding="utf-8"), MINE)
        code, _, err = self.call("--base-url", self.server.url, "--model", "y", "--out-dir", "q", "--junit", "r.xml")
        self.assertEqual(code, 0, err)
        self.assertEqual(Path("q/result_files.json").read_text(encoding="utf-8"), MINE)

    def test_a_link_or_a_folder_at_the_list_of_quick_stays(self):
        run = ("--base-url", self.server.url, "--model", "m:q8", "--out-dir", "q")
        put("mine.json", '{"schema": "quantcheck.quick.result_files.v1", "sha256": []}')
        os.mkdir("q")
        os.symlink(os.path.abspath("mine.json"), "q/result_files.json")
        self.refused(*run, command="quick", words="result_files.json in the --out-dir folder was not written by this version")
        os.unlink("q/result_files.json")
        os.mkdir("q/result_files.json")
        self.refused(*run, command="quick", words="result_files.json in the --out-dir folder was not written by this version")


class OptionTests(SweepCase):
    SERVER_ONLY = (("--no-seed",), ("--strip-thinking",), ("--allow-http",), ("--timeout", 5), ("--max-tokens-field", "max_tokens"),
                   ("--key-header", "api-key"))

    def test_options_of_a_server_with_a_file(self):
        put("a.gguf")
        for option in self.SERVER_ONLY:
            code, out, err = self.call("--gguf", "a.gguf", *option)
            self.assertEqual((code, out), (2, ""))
            self.assertIn("do not fit --gguf: %s. Leave them out" % option[0], err)
            words = "--key-header needs a target with key-env=NAME" if option[0] == "--key-header" else \
                option[0] + " works only for a server"
            with mock.patch.object(outcome, "needs_llama", return_value=None):
                self.refused("--target", "a.gguf", "--out-dir", "out", *option, words=words)
        # With a server beside the file, an option that only the server uses says nothing wrong about the file.
        for option in self.SERVER_ONLY[:2]:
            with mock.patch.object(outcome, "needs_llama", return_value=None):
                self.refused("--target", "f=a.gguf", *self.one, *option, words=option[0] + " works only for a server")


class PlainLineTests(SweepCase):
    def test_every_stop_names_the_option_and_what_to_give(self):
        self.assertEqual(self.call("--base-url", self.server.url, "--model", "m:q8", "--out-dir", "old")[0], 0)
        record, answers = "old/record.private.json", "old/answers.jsonl"
        damaged = json.loads(Path(record).read_text(encoding="utf-8"))
        damaged["rows"][0]["answer"] = "x"
        put("damaged.json", json.dumps(damaged))
        put("mine.jsonl", CHECKS)
        put("wrong.jsonl", CHECKS.replace("exact", "nope"))
        put("list.json", "{}{}")
        Path("latin").write_bytes(b"\xe9\xff")
        os.mkdir("empty")
        self.assertEqual(self.sweep("--target", "a=%s m:q8" % self.server.url, "--out-dir", "cut")[0], 0)
        for name in ("table.md", "index.json", "record", "card"):
            shutil.copytree("cut", "cut-" + name)
        os.unlink("cut-table.md/table.md")
        os.unlink("cut-record/records/a.private.json")
        put("cut-index.json/index.json")
        put("cut-card/cards/a.md")
        packs, whole = "Give one of these names, with --pack in quick and sweep or as --tasks builtin:NAME", "Check a complete copy of the folder"
        ask, one = ("--base-url", self.server.url, "--model", "m:q8", "--out-dir", "new"), ("--target", "a=%s m:q8" % self.server.url)
        for command, args, option, step in (
                ("quick", (*ask, "--baseline", answers), "--baseline", "it is not a record. Give the record.private.json"),
                ("quick", (*ask, "--baseline", "damaged.json"), "--baseline", "Give the record.private.json"),
                ("quick", (*ask, "--baseline", "none"), "--baseline", "file not found. Give the record.private.json"),
                ("quick", (*ask, "--baseline", "old"), "--baseline", "this is a folder, not a file. Give the record.private.json"),
                ("quick", (*ask, "--baseline", record, "--tasks", "mine.jsonl"), "--baseline", "Ask the old build again"),
                ("quick", (*ask, "--tasks", "none"), "--tasks", "Give a task file"),
                ("quick", (*ask, "--json", "none/r.json"), "--json", "Give a file name in a folder"),
                ("quick", (*ask[:-1], "none/new"), "--out-dir", "Make it first"),
                ("sweep", (*one, "--out-dir", "new", "--baseline", answers), "--baseline", "it is not a record. Give the"),
                ("sweep", (*one, "--out-dir", "new", "--baseline", "damaged.json"), "--baseline", "Give the record.private.json"),
                ("sweep", (*one, "--out-dir", "none/new"), "--out-dir", "Make it first"),
                ("sweep", ("none", "--out-dir", "new"), "MANIFEST", "Give a text file with one target on each line"),
                ("sweep", ("--target", "a=http://192.0.2.1/v1 m", "--out-dir", "new"), "target a", "--allow-http"),
                ("sweep", ("latin", "--out-dir", "new"), "MANIFEST", "not UTF-8 text. Give a text file with one target on each line"),
                ("sweep", (*one, "--out-dir", "new", "--baseline", "none"), "--baseline", "Give one of them, or the record.private.json"),
                *((command, (*run, option, name), option, packs) for command, run in (("quick", ask), ("sweep", (*one, "--out-dir", "new")))
                  for option, name in (("--pack", "nope"), ("--tasks", "builtin:nope"))),
                *(("sweep", ("--check", "cut-" + name), "--check", whole) for name in ("table.md", "index.json", "record", "card")),
                ("sweep", ("--check", "empty"), "--check", "Give the --out-dir of a sweep"),
                ("card", ("--tasks", "builtin:nope", record), "--tasks", packs),
                *(("card", ("--tasks", name, record), "--tasks", words + ". Give the task file of the record") for name, words in (
                    ("latin", "could not read tasks as UTF-8"), ("wrong.jsonl", "with known rules"), ("list.json", "unique keys"))),
                *(("card", ("--tasks", "builtin:smoke", "--check", name, record), "--check", "with the text that quantcheck card printed")
                  for name in ("latin", "list.json", "cut-card/cards/a.md", record + "x")),
                ("card", ("--tasks", "mine.jsonl", record), "--tasks", "Give the task file of the record"),
                ("card", ("--tasks", "builtin:smoke", "damaged.json"), "RESULT", "as quantcheck text --save wrote them"),
                ("card", ("--tasks", "builtin:smoke", answers), "RESULT", "Give the file that quantcheck text --save wrote"),
                ("card", ("--tasks", "builtin:smoke", "--baseline", answers, record), "--baseline", "this file is not a record. Give"),
                ("card", ("--tasks", "empty", record), "--tasks", "not a file. Give the task file of the record"),
                ("card", ("none",), "RESULT", "Give the file or the folder that an earlier run wrote"),
                ("card", ("empty",), "RESULT", "Give the folder that quantcheck compare or quantcheck screen wrote"),
                ("card", ("--check", "none", "--tasks", "builtin:smoke", record), "--check", "Give --check a file with the text"),
                ("card", ("--tasks", "builtin:smoke", "--fail-on-regression", record), "--fail-on-regression", "Add --baseline"),
                ("card", ("--tasks", "builtin:smoke", "--min-passed", 99, record), "--min-passed", "from 1 to the number of tasks")):
            with self.subTest(command=command, args=args[-3:]):
                self.refused(*args, command=command, words=step)
                err = self.call(*args, command=command)[2]
                self.assertIn(option, err)
                self.assertNotIn("--url", err)
                self.assertNotIn("llama-server", err)
                self.assertNotRegex(err, r"\b[a-z]+_[a-z_]+\W*$")  # a code alone is no end of a line


class ReportTests(QuickCase):
    """A comparison report whose numbers contradict each other gets no card."""

    def card_of(self, change):
        report = json.loads(COMPARE.read_text(encoding="utf-8"))
        change(report)
        folder = Path(tempfile.mkdtemp(dir=str(self.work)))
        (folder / "report.json").write_text(json.dumps(report), encoding="utf-8")
        return self.call(folder, command="card")

    def test_numbers_that_do_not_fit(self):
        def build(change):
            return lambda report: change(report["builds"][0])
        for change, words in (
                (build(lambda b: b["prompt_summary"].update(n_flagged=0)), "number of prompts with a flag of build 1"),
                (build(lambda b: b["prompt_summary"].update(n_flagged=8)), "number of prompts with a flag of build 1"),
                (build(lambda b: b["prompt_summary"]["flags_by_prompt_id"].popitem()), "number of prompts with a flag of build 1"),
                (build(lambda b: b["prompt_summary"]["flags_by_prompt_id"].update({"coach-04": []})), "no usable prompt flags"),
                (build(lambda b: b["prompt_summary"]["flag_counts"].update(short=9)), "count of each flag of build 1"),
                (build(lambda b: b["prompt_summary"].update(same_as_reference=13)), "no usable prompt flags"),
                (build(lambda b: b["kl"].update(same_top_p_percent=159.7)), "no usable percent"),
                (build(lambda b: b["kl"].update(same_top_p_percent=99.0)), "percent of the same top token of build 1"),
                (build(lambda b: b["kl"].update(mean_kld=0.01)), "mean KL divergence of build 1"),
                (build(lambda b: b["perplexity"].update(chunks_scored=3)), "number of scored chunks of build 1"),
                (lambda r: r["settings"].update(chunks=2000), "number of chunks of the reference"),
                (lambda r: r["settings"].update(ctx=4096), "context size of the reference"),
                (lambda r: r["prompts"].update(n_prompts=120), "number of prompts"), (lambda r: r.pop("prompts"), "has no prompts")):
            with self.subTest(words=words):
                code, out, err = self.card_of(change)
                self.assertEqual((code, out), (2, ""))
                self.assertIn(words, err)
                self.assertIn("Give the folder of a finished run as quantcheck compare wrote it.", err)

    def test_a_true_report_and_one_without_the_lists(self):
        code, out, _ = self.card_of(lambda report: None)
        self.assertEqual(code, 0)

        def older(report):
            report["prompts"].pop("items")
            for entry in report["builds"]:
                entry.pop("kl_sections")
                for name in ("flags_by_prompt_id", "flag_counts", "same_as_reference"):
                    entry["prompt_summary"].pop(name)
        code, old, _ = self.card_of(older)
        self.assertEqual(code, 0)
        rows = [line for line in out.splitlines() if line.startswith("| build")]
        self.assertGreater(len(rows), 1)
        self.assertEqual([line for line in old.splitlines() if line.startswith("| build")], rows)


@unittest.skipIf(os.name == "nt", "the stand-in for llama-server is a script with a #! line")
class FileTests(QuickCase):
    """Two GGUF targets with the stand-in for llama-server that test_compare_fp16.py has. The files hold no weights."""

    def test_a_file_and_its_own_saved_record(self):
        """Another file is put at the name of the target. A record of the old one never stands for it."""
        os.mkdir("bin")
        put("bin/llama-server", llama.FAKE_SERVER)
        os.chmod("bin/llama-server", 0o755)

        def model(number, make):
            answers = {task["prompt"]: list(make(task, answer)) for task, answer in known_tasks().values()}
            put("bin/map.json", json.dumps({"template": llama.TEMPLATE, "answers": {"q4.gguf": answers}}))
            llama.write_gguf("q4.gguf", llama.model_kv(number), llama.model_tensors(number))

        def sweep(*args):
            code, out, err = self.call("--target", "q4.gguf", "--llama-bin", "bin", *args, command="sweep")
            return code, (out or err).splitlines()[-1]
        model(1, good)
        self.assertEqual([sweep("--out-dir", name)[0] for name in ("study", "second")], [0, 0])
        record = "study/records/q4.private.json"
        shutil.copyfile(record, "copy.json")
        self.assertEqual(Path(record).read_bytes(), Path("second/records/q4.private.json").read_bytes())
        # Two true runs can give the same bytes. That is no reason to stop.
        for _ in range(2):
            code, last = sweep("--out-dir", "second", "--baseline", record)
            self.assertEqual(code, 0, last)
            self.assertIn("The same model as the baseline: q4.", last)
        model(2, all_but("small-sum"))
        before = tree(self.work)
        for more in ((), ("--force",)):
            code, last = sweep("--out-dir", "study", "--baseline", record, *more)
            self.assertEqual(code, 2, last)
            self.assertIn("Give a new --out-dir.", last)
        self.assertEqual(tree(self.work), before)
        for name, baseline in (("study", "copy.json"), ("study", "copy.json"), ("new", "copy.json")):
            code, last = sweep("--out-dir", name, "--baseline", baseline)
            self.assertEqual((code, last), (1, "Exit 1: Flagged with the limits of this sweep: q4."))

    def test_the_same_file_under_two_names(self):
        os.mkdir("bin")
        put("bin/llama-server", llama.FAKE_SERVER)
        os.chmod("bin/llama-server", 0o755)
        answers = {name: {task["prompt"]: list(good(task, answer)) for task, answer in known_tasks().values()}
                   for name in ("a.gguf", "b.gguf")}
        put("bin/map.json", json.dumps({"template": llama.TEMPLATE, "answers": answers}))
        llama.write_gguf("a.gguf", llama.model_kv(1), llama.model_tensors(1))
        shutil.copyfile("a.gguf", "b.gguf")
        code, out, err = self.call("--target", "a.gguf", "--target", "b.gguf", "--baseline", "a", "--llama-bin", "bin", "--out-dir", "out",
                                   command="sweep")
        self.assertEqual(code, 0, err)
        self.assertIn("The same model as the baseline: b.", out.splitlines()[-1])
        self.assertIn("Comparisons made: 1 of 1.", self.call("--check", "out", command="sweep")[1])


if __name__ == "__main__":
    unittest.main()
