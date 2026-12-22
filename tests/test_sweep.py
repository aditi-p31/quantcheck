"""quantcheck sweep against stand-in servers on this machine. No model, no download, no other address."""
import contextlib
import csv
import io
import json
import os
from pathlib import Path
import re
import shutil
import sys
import unittest
from unittest import mock
import xml.etree.ElementTree as ET

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "src")]
import calibrate_pack  # noqa: E402
import test_compare_fp16 as llama  # noqa: E402
from llm_quantcheck import card, endpoint, hub, outcome, sweep  # noqa: E402
from pack_server import DEMO, all_but, broken, good, known_tasks  # noqa: E402
from test_quick import KEY, QuickCase  # noqa: E402

LABELS = ["f16", "q8", "q4", "q2"]


class SweepCase(QuickCase):
    def setUp(self):
        super().setUp()
        self.server = self.serve({"m:f16": all_but("snow-color-es"), "m:q8": all_but("snow-color-es"),
                                  "m:q4": all_but("small-sum"), "m:q2": broken})

    def manifest(self, *more):
        lines = ["# four builds of one made-up model", "", *("%s=%s m:%s" % (n, self.server.url, n) for n in LABELS), *more]
        Path("builds.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")

    def sweep(self, *args):
        return self.call(*args, command="sweep")

    def rows(self, folder="out"):
        with open(Path(folder, "table.csv"), encoding="utf-8", newline="") as stream:
            return {row["label"]: row for row in csv.DictReader(stream)}


class RunTests(SweepCase):
    def test_a_baseline_a_silent_target_and_a_second_start(self):
        self.manifest("gone=http://127.0.0.1:9/v1 m:q3")
        run = ("builds.txt", "--baseline", "f16", "--out-dir", "out")
        code, out, err = self.sweep(*run, "--junit", "r.xml", "--json", "r.json")
        self.assertEqual(code, 4, err)
        rows = self.rows()
        self.assertEqual(list(rows), [*LABELS, "gone"])
        self.assertEqual([rows[n]["passed"] for n in ("f16", "q8", "q4")], ["19", "19", "19"])
        # q4 has the same total as the baseline and still loses a task.
        self.assertEqual([rows[n]["newly_failed"] for n in ("f16", "q8", "q4")], ["", "0", "1"])
        self.assertEqual([rows[n]["result"] for n in ("f16", "q8", "q4", "q2", "gone")],
                         ["measured", "within_limits", "flagged", "flagged", ""])
        self.assertEqual((rows["gone"]["state"], rows["gone"]["tasks"]), ("no_answer", ""))
        self.assertIn("cannot reach the host", rows["gone"]["reason"])
        self.assertEqual((rows["q4"]["requested_model"], rows["q4"]["model"], rows["q4"]["max_tokens"]), ("m:q4", "m:q4", "96"))
        self.assertEqual(rows["gone"]["requested_model"], "m:q3")
        self.assertEqual(rows["q4"]["failed_tasks_look_for"], "arithmetic:1")
        table = Path("out/table.md").read_text(encoding="utf-8")
        self.assertIn("Result with these limits: no task may fail that passed in the baseline f16", table)
        self.assertTrue(out.startswith(table))
        self.assertEqual([json.loads(x)["label"] for x in Path("out/table.jsonl").read_text(encoding="utf-8").splitlines()],
                         [*LABELS, "gone"])
        index = json.loads(Path("out/index.json").read_text(encoding="utf-8"))
        self.assertEqual((index["schema"], index["complete"], index["tool_version"]),
                         ("quantcheck.sweep.v1", True, sweep.__version__))
        self.assertIn("not a part of the records", index["notice"])
        for name, digest in index["files"].items():
            self.assertEqual(card.sha256(Path("out", name).read_bytes()), digest)
        self.assertLessEqual({"table.csv", "table.md", "table.jsonl", "tasks.jsonl", "records/q4.private.json", "cards/q4.md"},
                             set(index["files"]))
        self.assertRegex(index["runs"][0]["started_utc"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertEqual(self.sweep("--check", "out")[0], 0)
        # Each target is asked in turn, the baseline first.
        suites = {s.get("name"): s for s in ET.parse("r.xml").getroot()}
        self.assertEqual({n: (s.get("failures"), s.get("errors")) for n, s in suites.items() if n != "q2"},
                         {"f16": ("0", "0"), "q8": ("0", "0"), "q4": ("1", "0"), "gone": ("0", "1")})
        self.assertEqual(json.loads(Path("r.json").read_text(encoding="utf-8"))["exit_code"], 4)
        for name in ("r.xml", "r.json", "out/table.csv", "out/table.md", "out/table.jsonl", "out/index.json", "out/cards/q4.md"):
            self.assertNotIn("I cannot say.", Path(name).read_text(encoding="utf-8"))

        # Second start: the missing server is there now, and nothing else is asked again.
        chats, seconds = self.server.chats(), self.rows()["q2"]["seconds"]
        late = self.serve({"m:q3": good})
        text = Path("builds.txt").read_text(encoding="utf-8").replace("http://127.0.0.1:9/v1", late.url)
        Path("builds.txt").write_text(text, encoding="utf-8")
        code, _, err = self.sweep(*run)
        self.assertEqual(code, 2)
        self.assertIn("another target with the label gone", err)
        Path("builds.txt").write_text(text.replace("gone=", "q3="), encoding="utf-8")
        code, out, err = self.sweep(*run)
        self.assertEqual(code, 1, err)
        self.assertEqual(err.count("skipped, its record exists and passes the replay"), 4)
        self.assertEqual((self.server.chats(), late.chats()), (chats, 20))
        self.assertEqual(self.rows()["q2"]["seconds"], seconds)
        index = json.loads(Path("out/index.json").read_text(encoding="utf-8"))
        self.assertEqual([(r["made"], r["skipped"]) for r in index["runs"]][1], (["q3"], LABELS))
        self.assertEqual(self.sweep("--check", "out")[0], 0)

    def test_the_same_result_as_the_text_command(self):
        self.manifest()
        self.assertEqual(self.sweep("builds.txt", "--baseline", "f16", "--min-passed", 19, "--out-dir", "out")[0], 1)
        for label in LABELS[1:]:
            code, found, _ = self.call("--tasks", "builtin:smoke", "--replay", "out/records/%s.private.json" % label,
                                       "--baseline", "out/records/f16.private.json", "--fail-on-regression",
                                       "--min-passed", 19, command="text")
            found, row = json.loads(found), self.rows()[label]
            self.assertEqual([str(found[k]) for k in ("passed", "newly_failed", "status")],
                             [row[k] for k in ("passed", "newly_failed", "result")])
            self.assertEqual(" ".join(found["gates_failed"]), row["gates_failed"])

    def test_exit_codes_without_a_baseline(self):
        target = ("--target", "f16=%s m:f16" % self.server.url)
        code, out, _ = self.sweep(*target, "--out-dir", "a")
        self.assertEqual(code, 0)
        self.assertIn("No limits were given, so there are counts and no result.", out)
        self.assertEqual(self.sweep(*target, "--out-dir", "b", "--min-passed", 19)[0], 0)
        self.assertEqual(self.sweep(*target, "--out-dir", "c", "--min-passed", 20)[0], 1)
        self.assertEqual(self.sweep(*target, "--target", "no=%s other" % self.server.url, "--out-dir", "d")[0], 4)
        self.assertIn("does not list this model", self.rows("d")["no"]["reason"])
        # New limits for old records need no new answers.
        chats = self.server.chats()
        self.assertEqual(self.sweep(*target, "--out-dir", "a", "--min-passed", 20)[0], 1)
        self.assertEqual(self.server.chats(), chats)
        self.assertEqual(self.sweep("--check", "a")[0], 0)

    def test_a_baseline_without_a_result(self):
        self.manifest("down=http://127.0.0.1:9/v1 m")
        code, _, _ = self.sweep("builds.txt", "--baseline", "down", "--out-dir", "out")
        self.assertEqual(code, 4)
        row = self.rows()["q8"]
        self.assertEqual((row["state"], row["passed"], row["result"]), ("not_compared", "19", ""))
        self.assertIn("the baseline down has no result", row["reason"])
        self.assertEqual(self.sweep("--check", "out")[0], 0)
        self.server.models["empty"] = lambda task, answer: ("", "stop")
        self.manifest("zero=%s empty" % self.server.url)
        self.assertEqual(self.sweep("builds.txt", "--baseline", "zero", "--out-dir", "two")[0], 4)
        self.assertIn("no_passing_baseline_tasks", self.rows("two")["q8"]["reason"])

    def test_wrong_input_stops_before_any_request(self):
        good_target = ("--target", "a=%s m:q8" % self.server.url)
        for more, words in (
                (("--target", "nonsense"), "--target 1: a target is an address"),
                (("--target", "ftp://x y"), "a target is an address"),
                ((*good_target, *good_target[:1], "A=%s m:q4" % self.server.url), "the same label"),
                ((*good_target, "--baseline", "b"), "--baseline is not the label"),
                ((*good_target, "--min-passed", "21"), "--min-passed must be from 1 to 20"),
                (("--target", "a=http://192.0.2.1:80/v1 m"), "uses http to another machine"),
                (("--target", "a=http://user:secret@127.0.0.1/v1 m"), "must not hold a user name"),
                (("--target", "a=%s m key-env=QC_NOT_SET" % self.server.url), "not set or is empty"),
                (("--target", "a=%s %s key-env=QC_TEST_KEY" % (self.server.url, KEY)), "the key is part of a target"),
                (("missing.txt",), "MANIFEST: file not found"),
                (("--target", "hf:owner/x.gguf"), "--target 1: "),
                ((), "no targets"),
                ((*good_target, "--pack", "nope"), "unknown pack")):
            with self.subTest(words=words):
                code, out, err = self.sweep(*more, "--out-dir", "out")
                self.assertEqual((code, out), (2, ""))
                self.assertIn(words, err)
                self.assertNotIn("secret", err)
                self.assertFalse(Path("out").exists())
        self.assertEqual(self.server.server.seen, [])
        os.mkdir("full")
        Path("full/mine.txt").write_text("x", encoding="utf-8")
        self.assertIn("not empty and holds no sweep", self.sweep(*good_target, "--out-dir", "full")[2])
        self.assertEqual(os.listdir("full"), ["mine.txt"])

    def test_other_settings_need_a_new_folder(self):
        run = ("--target", "a=%s m:q8" % self.server.url, "--out-dir", "out")
        self.assertEqual(self.sweep(*run)[0], 0)
        for more in (("--max-tokens", 50), ("--no-seed",), ("--pack", "format")):
            code, _, err = self.sweep(*run, *more)
            self.assertEqual(code, 2)
            self.assertIn("holds a sweep with another", err)
        chats = self.server.chats()
        self.assertEqual(self.sweep(*run, "--force")[0], 0)
        self.assertEqual(self.server.chats(), chats + 20)

    def test_a_damaged_record_is_made_again(self):
        run = ("--target", "a=%s m:q8" % self.server.url, "--out-dir", "out")
        self.sweep(*run)
        record = Path("out/records/a.private.json")
        record.write_bytes(record.read_bytes().replace(b"Tuesday", b"Tuesdai"))
        code, _, err = self.sweep(*run)
        self.assertEqual(code, 0)
        self.assertIn("a: the saved record is not used", err)
        self.assertIn("damaged_record", err)
        self.assertEqual(self.sweep("--check", "out")[0], 0)

    def test_a_record_of_another_target_is_not_used(self):
        self.manifest()
        run = ("builds.txt", "--baseline", "f16", "--out-dir", "out")
        self.assertEqual(self.sweep(*run)[0], 1)
        before = self.rows()["q2"]
        for name in ("records/%s.private.json", "answers/%s.private.jsonl", "answers/%s.private.jsonl.run.json"):
            shutil.copyfile("out/" + name % "f16", "out/" + name % "q2")
        code, out, _ = self.sweep("--check", "out")
        self.assertEqual(code, 1)
        self.assertIn("target of q2: model: the index has 'm:q2', the answers were asked with 'm:f16'", out)
        code, _, err = self.sweep(*run)
        self.assertEqual(code, 1)
        self.assertIn("q2: the saved record is not used (it is not the record that index.json names)", err)
        self.assertEqual(err.count("skipped"), 3)
        after = self.rows()["q2"]
        self.assertEqual([after[k] for k in ("requested_model", "model", "passed", "result")],
                         [before[k] for k in ("requested_model", "model", "passed", "result")])
        # Also if the index names the record: the answers were asked of another model.
        for name in ("records/%s.private.json", "answers/%s.private.jsonl", "answers/%s.private.jsonl.run.json"):
            shutil.copyfile("out/" + name % "f16", "out/" + name % "q2")
        index = json.loads(Path("out/index.json").read_text(encoding="utf-8"))
        entry = {e["label"]: e for e in index["targets"]}
        entry["q2"]["record_sha256"] = entry["f16"]["record_sha256"]
        Path("out/index.json").write_text(json.dumps(index), encoding="utf-8")
        err = self.sweep(*run)[2]
        self.assertIn("q2: the saved record is not used (model: the index has 'm:q2'", err)
        self.assertEqual(self.sweep("--check", "out")[0], 0)

    def test_the_same_command_again_with_result_files(self):
        run = ("--target", "a=%s m:q8" % self.server.url, "--target", "dead=http://127.0.0.1:9/v1 x", "--out-dir", "sw",
               "--junit", "r.xml", "--json", "r.json")
        code, out, _ = self.sweep(*run)
        self.assertEqual(code, 4)
        self.assertIn("Run the same command again to go on.", out)
        chats = self.server.chats()
        for more in ((), ("--min-passed", 1), ()):
            code, _, err = self.sweep(*run, *more)
            self.assertEqual(code, 4, err)
            self.assertIn("a: skipped", err)
            limits = json.loads(Path("r.json").read_text(encoding="utf-8"))["limits"]
            self.assertEqual(limits["minimum_passed"], 1 if more else None)
        self.assertEqual(self.server.chats(), chats)
        self.assertEqual(self.sweep("--check", "sw")[0], 0)
        # A file that this sweep did not write, or that was changed, stays.
        Path("r.xml").write_text("mine", encoding="utf-8")
        code, _, err = self.sweep(*run)
        self.assertEqual((code, Path("r.xml").read_text(encoding="utf-8")), (2, "mine"))
        self.assertIn("--junit: the target already exists", err)
        code, _, err = self.sweep(*run[:-4], "--junit", "sw/r.xml")
        self.assertEqual(code, 2)
        self.assertIn("must not be in the folder of --out-dir", err)

    def test_force_keeps_the_old_record_until_there_is_a_new_one(self):
        gone = self.serve({"m": good, "stops": good})
        run = ("--target", "a=%s m" % gone.url, "--target", "b=%s stops" % gone.url, "--out-dir", "out")
        self.assertEqual(self.sweep(*run)[0], 0)
        before = {p.name: p.read_bytes() for p in Path("out/records").iterdir()}
        calls = []

        def stops(task, answer):
            calls.append(1)
            return ("x", "content_filter") if len(calls) == 6 else (answer, "stop")
        gone.models.update(stops=stops)
        del gone.models["m"]
        code, out, _ = self.sweep(*run, "--force")
        self.assertEqual(code, 4)
        self.assertNotIn("--force", out.splitlines()[-1])
        self.assertEqual({p.name: p.read_bytes() for p in Path("out/records").iterdir()}, before)
        for row in self.rows().values():
            self.assertEqual((row["state"], row["passed"]), ("no_answer", ""))
            self.assertIn("The earlier record is kept", row["reason"])
        self.assertEqual(self.sweep("--check", "out")[0], 0)
        gone.close()
        code, _, err = self.sweep(*run)
        self.assertEqual((code, err.count("skipped")), (0, 2), err)
        self.assertEqual(self.sweep("--check", "out")[0], 0)

    def test_reasons_and_hints(self):
        self.server.models.update({"null": lambda task, answer: (None, "length"), "think": lambda task, answer: ("", "length")})
        code, out, err = self.sweep("--target", "n=%s null" % self.server.url, "--target", "t=%s think" % self.server.url,
                                    "--target", "d=http://127.0.0.1:9/v1 m", "--out-dir", "out")
        self.assertEqual(code, 4)
        self.assertIn("a larger --max-tokens and a new --out-dir", self.rows()["n"]["reason"])
        self.assertIn("cannot reach the host in the target", self.rows()["d"]["reason"])
        self.assertIn("\nNote: some answers of t hit the limit of 96 tokens and gave no text. A model that reasons first", out)
        for text in (out, err):
            self.assertNotIn("--url", text)
            self.assertNotIn("--save-answers", text)

    def test_a_stopped_target_goes_on_where_it_was(self):
        calls = []

        def stops(task, answer):
            calls.append(task["id"])
            return ("x", "content_filter") if len(calls) == 6 else (answer, "stop")
        self.server.models["m:stops"] = stops
        run = ("--target", "a=%s m:stops" % self.server.url, "--target", "b=%s m:q8" % self.server.url, "--out-dir", "out")
        self.assertEqual(self.sweep(*run)[0], 4)
        self.assertEqual(self.sweep("--check", "out")[0], 0)
        self.assertEqual(self.sweep(*run)[0], 0)
        self.assertEqual(len(calls), 21)

    def test_an_interrupted_sweep_goes_on(self):
        run = ("--target", "a=%s m:q8" % self.server.url, "--target", "b=%s m:q4" % self.server.url, "--out-dir", "out")
        ask, count = endpoint.main, []

        def stop(*args):
            count.append(1)
            return ask(*args) if len(count) == 1 else 130
        with mock.patch.object(endpoint, "main", stop):
            code, _, err = self.sweep(*run)
        self.assertEqual(code, 130)
        self.assertIn("Run the same command again", err)
        code, _, err = self.sweep("--check", "out")
        self.assertEqual(code, 2)
        self.assertIn("has not finished", err)
        self.assertEqual(self.sweep(*run)[0], 0)
        self.assertEqual(self.server.chats(), 40)

    def test_two_sweeps_cannot_share_a_folder(self):
        run = ("--target", "a=%s m:q8" % self.server.url, "--out-dir", "out")
        self.sweep(*run)
        with open("out/.lock", "a+b") as held:
            self.assertTrue(endpoint.lock(held.fileno()))
            code, _, err = self.sweep(*run)
        self.assertEqual(code, 2)
        self.assertIn("another sweep is working in this folder", err)

    def test_keys(self):
        locked = self.serve({"m": good}, key=KEY)
        self.manifest("remote=%s m key-env=QC_TEST_KEY" % locked.url)
        self.assertEqual(self.sweep("builds.txt", "--out-dir", "out", "--junit", "r.xml", "--json", "r.json")[0], 0)
        self.assertTrue(all(key is None for _, _, key in self.server.server.seen))
        self.assertTrue(all(key == "Bearer " + KEY for _, _, key in locked.server.seen))
        self.no_key_in_files()

    def test_own_tasks_and_private_names(self):
        prompt = next(iter(self.server.tasks))
        Path("mine.jsonl").write_text(json.dumps({"id": "private-name", "prompt": prompt, "checks": {"exact": "x"}}) + "\n",
                                      encoding="utf-8")
        self.assertEqual(self.sweep("--target", "a=%s m:q8" % self.server.url, "--tasks", "mine.jsonl", "--out-dir", "out",
                                    "--min-passed", 1, "--junit", "r.xml", "--json", "r.json")[0], 1)
        for name in ("r.xml", "r.json", "out/table.csv", "out/table.jsonl", "out/table.md", "out/index.json", "out/cards/a.md"):
            text = Path(name).read_text(encoding="utf-8")
            self.assertNotIn("private-name", text)
            self.assertNotIn(prompt, text)
            self.assertNotIn(str(self.work), text)
        self.assertEqual(self.sweep("--check", "out")[0], 0)

    def test_facts_of_an_ollama_server_are_in_the_table(self):
        server = self.serve({"m:q4": good}, pages={
            "/api/version": {"version": "0.0.0"},
            "/api/tags": {"models": [{"name": "m:q4", "digest": "ab" * 32, "details": {"quantization_level": "Q4_K_M"}}]}})
        self.assertEqual(self.sweep("--target", "%s m:q4" % server.url, "--out-dir", "out")[0], 0)
        row = self.rows()["m-q4"]
        self.assertEqual((row["server_software"], row["server_quantization"], row["server_model_digest"]),
                         ("Ollama 0.0.0", "Q4_K_M", "ab" * 32))


@unittest.skipIf(os.name == "nt", "the stand-in for llama-server is a script with a #! line")
class FileTests(QuickCase):
    """GGUF targets with the stand-in for llama-server that test_compare_fp16.py has. The model files hold no weights."""

    def setUp(self):
        super().setUp()
        os.mkdir("bin")
        for name, text in (("llama-server", llama.FAKE_SERVER),):
            Path("bin", name).write_text(text, encoding="utf-8")
            os.chmod("bin/" + name, 0o755)
        answers = {name: {task["prompt"]: list(maker(task, answer)) for task, answer in known_tasks().values()}
                   for name, maker in (("f16.gguf", good), ("q2.gguf", all_but("small-sum")))}
        Path("bin/map.json").write_text(json.dumps({"template": llama.TEMPLATE, "answers": answers}), encoding="utf-8")
        for name, kind in (("f16.gguf", 1), ("q2.gguf", 10)):
            llama.write_gguf(name, llama.model_kv(kind), llama.model_tensors(kind))

    def test_quick_on_a_file(self):
        code, out, err = self.call("--gguf", "f16.gguf", "--llama-bin", "bin", "--out-dir", "out")
        self.assertEqual(code, 0, err)
        self.assertTrue(out.startswith("Measured: 20 of 20 tasks passed"))
        self.assertIn("SHA-256 of the model file", out)
        self.assertNotIn("The model file behind it was not checked", out)
        self.assertEqual(sorted(os.listdir("out")), ["card.md", "record.private.json"])
        code, out, err = self.call("--gguf", "q2.gguf", "--llama-bin", "bin", "--baseline", "out/record.private.json")
        self.assertEqual(code, 1, err)
        self.assertIn("Newly failed against the baseline: 1. Recovered: 0.", out)

    def test_a_record_of_another_file_is_not_used(self):
        run = ("--target", "f16.gguf", "--target", "q2.gguf", "--llama-bin", "bin", "--out-dir", "out")
        self.assertEqual(self.call(*run, command="sweep")[0], 0)
        shutil.copyfile("out/records/f16.private.json", "out/records/q2.private.json")
        self.assertEqual(self.call("--check", "out", command="sweep")[0], 1)
        err = self.call(*run, command="sweep")[2]
        self.assertIn("q2: the saved record is not used (it is not the record that index.json names)", err)
        self.assertEqual(self.call("--check", "out", command="sweep")[0], 0)
        path = Path("out/index.json")
        path.write_text(path.read_text(encoding="utf-8").replace('"max_tokens": 96', '"max_tokens": 95'), encoding="utf-8")
        self.assertIn("target of f16: max_tokens: the index has 95, the answers were asked with 96",
                      self.call("--check", "out", command="sweep")[1])

    def test_a_sweep_of_files_and_a_server(self):
        server = self.serve({"m": good})
        code, _, err = self.call("--target", str(self.work / "f16.gguf"), "--target", "q2.gguf", "--target", "s=%s m" % server.url,
                                 "--baseline", "f16", "--llama-bin", "bin", "--out-dir", "out", command="sweep")
        self.assertEqual(code, 4, err)
        rows = {row["label"]: row for row in map(json.loads, Path("out/table.jsonl").read_text(encoding="utf-8").splitlines())}
        self.assertEqual([(r["state"], r["newly_failed"], r["result"]) for r in rows.values()],
                         [("answered", None, "measured"), ("answered", 1, "flagged"), ("not_compared", None, None)])
        self.assertIn("incompatible_sources", rows["s"]["reason"])
        self.assertEqual((rows["q2"]["model"], rows["q2"]["model_sha256"]), ("q2.gguf", card.sha256(Path("q2.gguf").read_bytes())))
        self.assertEqual(self.call("--check", "out", command="sweep")[0], 0)
        for name in ("index.json", "table.md", "table.csv", "table.jsonl"):
            self.assertNotIn(str(self.work), Path("out", name).read_text(encoding="utf-8"))


class CalibrateTests(SweepCase):
    def test_the_script_counts_the_models_for_each_task(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = calibrate_pack.main([self.server.url, "m:f16", "m:q8", "m:q4", "--out-dir", "out", "--show-answers"])
        self.assertEqual(code, 0, err.getvalue())
        self.assertIn("m-q4: 19 of 20 tasks passed\n", out.getvalue())
        self.assertRegex(out.getvalue(), r"\n   1  snow-color-es +failed by: m-f16, m-q8\n +m-f16 \(contains\): 'I cannot say.'")
        self.assertRegex(out.getvalue(), r"\n   2  small-sum +failed by: m-q4\n")
        self.assertRegex(out.getvalue(), r"\n   3  copy-code +\n")


class GuideTests(QuickCase):
    def test_the_example_output_is_what_the_stand_in_gives(self):
        guide = (HERE.parent / "docs/sweep.md").read_text(encoding="utf-8")
        server = self.serve(DEMO)
        manifest, last, equal, edited = [b.split("```", 1)[0] for b in guide.split("```text\n")[1:]]
        table = guide.split("```markdown\n", 1)[1].split("```", 1)[0]
        Path("builds.txt").write_text(manifest.replace("http://127.0.0.1:18080/v1", server.url), encoding="utf-8")

        def plain(text):  # the times and the seconds differ in each run
            return re.sub(r"\d{4}-\d\d-\d\dT[\d:]+Z|\| \d+\.\d+ \|$", "TIME", text, flags=re.M)
        code, out, _ = self.call("builds.txt", "--baseline", "f16", "--out-dir", "study", command="sweep")
        self.assertEqual(code, 1)
        self.assertTrue(plain(out).startswith(plain(table)))
        self.assertTrue(out.endswith(last))
        self.assertEqual(self.call("--check", "study", command="sweep")[:2], (0, equal))
        path = Path("study/table.md")
        path.write_bytes(path.read_bytes().replace(b"demo:q4_k_m | 19 of", b"demo:q4_k_m | 20 of"))
        self.assertEqual(self.call("--check", "study", command="sweep")[:2], (1, edited))

    def test_the_guide_names_every_column_and_only_real_options(self):
        guide = (HERE.parent / "docs/sweep.md").read_text(encoding="utf-8")
        for column in sweep.COLUMNS:
            self.assertIn("`%s`" % column, guide)
        options = {o for a in sweep.build_parser()._actions for o in a.option_strings}
        self.assertLessEqual(set(re.findall(r"(?<![\w-])--[a-z][a-z-]*", guide)) - {"--fail-on-regression", "--replay", "--save"},
                             options)


class TargetTests(unittest.TestCase):
    def test_forms(self):
        def read(text):
            found = sweep.parse_target(text)
            return found["label"], found["kind"], found["shown"]
        self.assertEqual(read("http://127.0.0.1:1/v1 a/b:q4"), ("a-b-q4", "server", "http://127.0.0.1:1/v1 a/b:q4"))
        self.assertEqual(read("x = /home/alice/my models/a.Q4.gguf"), ("x", "file", "a.Q4.gguf"))
        self.assertEqual(read("/home/alice/a.Q4.gguf"), ("a.Q4", "file", "a.Q4.gguf"))
        self.assertEqual(read("hf:o/r/a.Q4.gguf@main"), ("a.Q4", "file", "hf:o/r/a.Q4.gguf@main"))
        for bad in ("hf:a/../b.gguf", "con=http://h/v1 m", "http://h/v1", "http://h/v1 a b", "../x=http://h/v1 m"):
            with self.assertRaises((outcome.Stop, endpoint.EndpointError, hub.HubError)):
                sweep.parse_target(bad)

    def test_a_missing_file_stops_before_the_run(self):
        args = sweep.build_parser().parse_args(["--target", "no-such.gguf", "--out-dir", "never"])
        with mock.patch.object(outcome, "needs_llama", return_value=None), self.assertRaises(outcome.Stop) as caught:
            sweep.Sweep(args, HERE.parent, False)
        self.assertIn("the GGUF file is not found", str(caught.exception))

    def test_a_file_target(self):
        """The model run is replaced, so this shows only what reaches the text command."""
        seen = []

        def text(args):
            seen.append(args)
            print(json.dumps({"status": "incomplete", "reason": "server_failure"}))
            return 3
        target = dict(sweep.parse_target("a=x.gguf"), label="a")
        with mock.patch.object(outcome.cli, "main", text), self.assertRaises(outcome.Stop) as caught:
            outcome.file_record(mock.Mock(path="t"), target["path"], "r", {"max_tokens": 96, "llama_bin": None})
        self.assertEqual(caught.exception.code, 3)
        self.assertEqual(seen, [["text", "--tasks=t", "--model=x.gguf", "--save=r", "--max-tokens=96"]])


class CheckTests(SweepCase):
    def test_an_edit_of_the_index_alone_is_named(self):
        self.manifest("gone=http://127.0.0.1:9/v1 m")
        self.assertEqual(self.sweep("builds.txt", "--out-dir", "out")[0], 4)
        path = Path("out/index.json")
        good_index = path.read_text(encoding="utf-8")

        def put(*keys_and_value):
            *keys, last, value = keys_and_value
            index = json.loads(good_index)
            place = index
            for key in keys:
                place = place[key]
            self.assertNotEqual(place.get(last), value)
            place[last] = value
            path.write_text(json.dumps(index, indent=2) + "\n", encoding="utf-8")
        for edit, words in (
                (("options", "max_tokens", 4096), "max_tokens: the index has 4096, the answers were asked with 96"),
                (("options", "seed", False), "seed: the index has False"),
                (("options", "timeout", 5.0), "table.md, line 5"),
                (("targets", 1, "target", "https://evil/v1 gpt-9"), "target of q8: it does not have the SHA-256"),
                (("targets", 1, "target", "nonsense"), "target of q8: this is not a target"),
                (("targets", 1, "target_sha256", "0" * 64), "target of q8: it does not have the SHA-256"),
                (("targets", 4, "target", "http://127.0.0.1:9/v1 other"), "target of gone: it does not have the SHA-256"),
                (("targets", 1, "record_sha256", "0" * 64), "record_sha256 of q8"),
                (("targets", 4, "record_sha256", "0" * 64), "record_sha256 of gone"),
                (("targets", 1, "seconds", 9.9), "table.csv, row q8, column seconds"),
                (("targets", 1, "verdict", "good"), "targets[1]: the key 'verdict' is not expected"),
                (("notice", "This is the owner's record."), "notice: "), (("tool", "Other"), "tool: "),
                (("verdict", "good"), "the key 'verdict' is not expected"), (("tool_version", "9"), "tool_version"),
                (("runs", 0, "made", []), "runs: the last start does not name the targets"),
                (("runs", 0, "tool_version", "9"), "tool_version of the last start"),
                (("runs", 0, "started_utc", "2020-01-01T00:00:00Z"), "table.md, line 4")):
            put(*edit)
            code, out, err = self.sweep("--check", "out")
            self.assertEqual(code, 1, (edit, out, err))
            self.assertIn(words, out)
        path.write_text(good_index, encoding="utf-8")
        self.assertEqual(self.sweep("--check", "out")[0], 0)

    def test_hand_edits_are_named(self):
        self.manifest()
        self.assertEqual(self.sweep("builds.txt", "--baseline", "f16", "--min-passed", 19, "--out-dir", "good")[0], 1)
        code, out, _ = self.sweep("--check", "good")
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("equal: the table in 3 forms and 4 cards were made again from 4 records"))
        digest = self.rows("good")["q4"]["record_sha256"]
        wrong = digest[:-1] + ("0" if digest[-1] != "0" else "1")

        def swap(name, old, new):
            path = Path("bad", name)
            text = path.read_bytes().decode()
            self.assertIn(old, text)
            path.write_bytes(text.replace(old, new, 1).encode())
        index = json.loads(Path("good/index.json").read_text(encoding="utf-8"))
        for edit, words in (
                (lambda: swap("table.csv", "q4,m:q4,m:q4,imported,answered,20,19", "q4,m:q4,m:q4,imported,answered,20,20"),
                 "table.csv, row q4, column passed: the file has '20', expected is '19'"),
                (lambda: swap("table.csv", digest, wrong), "table.csv, row q4, column record_sha256"),
                (lambda: swap("table.jsonl", '"newly_failed": 1', '"newly_failed": 0'),
                 "table.jsonl, row q4: newly_failed: the file has 0, expected is 1"),
                (lambda: swap("table.md", "| 19 of 20 | 1 |", "| 20 of 20 | 0 |"), "(q4): the file has '20 of 20', expected is '19 of 20'"),
                (lambda: swap("table.md", "`%s`" % digest, "`%s`" % wrong), "table.md, line"),
                (lambda: swap("cards/q4.md", "| Tasks passed | 19 |", "| Tasks passed | 20 |"), "cards/q4.md: Tasks passed"),
                (lambda: swap("cards/q4.md", "**Measured: 19 of", "**Measured: 20 of"), "cards/q4.md: Measured"),
                (lambda: swap("index.json", index["files"]["table.csv"], "0" * 64), "index.json, SHA-256 of table.csv"),
                (lambda: swap("index.json", '"minimum_passed": 19', '"minimum_passed": 1'), "table.csv, row f16, column"),
                (lambda: swap("answers/q4.private.jsonl", "Tuesday", "tuesday"), "SHA-256 of answers/q4.private.jsonl"),
                (lambda: Path("bad/cards/new.md").write_bytes(b"x"), "cards/new.md: the file is not in index.json")):
            shutil.copytree("good", "bad")
            edit()
            code, out, err = self.sweep("--check", "bad")
            self.assertEqual(code, 1, err)
            self.assertTrue(out.startswith("difference in "))
            self.assertIn(words, out)
            shutil.rmtree("bad")
        for name, words in (("records/q4.private.json", "damaged_record"),
                            ("answers/q4.private.jsonl.run.json", "the model name in the .run.json file")):
            shutil.copytree("good", "bad")
            swap(name, '"answer":"Tuesday"' if "records" in name else '"reply_model": "m:q4"',
                 '"answer":"Wednesday"' if "records" in name else '"reply_model": "m:q9"')
            code, out, err = self.sweep("--check", "bad")
            self.assertEqual((code, out), (2, ""))
            self.assertIn(words, err)
            shutil.rmtree("bad")
        self.assertEqual(self.sweep("--check", "good", "--force")[0], 2)
        self.assertEqual(self.sweep("--check", "nothing")[0], 2)


if __name__ == "__main__":
    unittest.main()
