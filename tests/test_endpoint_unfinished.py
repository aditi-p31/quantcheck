"""Answers that a server ended without a finish reason, as Ollama 0.32.6 did for a model that repeated one token.

They are scored as failed and marked. The replies in fixtures/endpoint_replies.json say where they come from.
"""
import hashlib
import json
from pathlib import Path
import unittest

from test_endpoint import ANSWERS, KEY, ROOT, TASKS, EndpointCase, endpoint

BUNDLED = ROOT / "examples/text/tasks.jsonl"
REPLIES = json.loads((Path(__file__).resolve().parent / "fixtures/endpoint_replies.json").read_text(encoding="utf-8"))
ZEROS = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
LINE = "quantcheck endpoint: %s answers ended without a finish reason: task %s. They count as failed (truncated)."


class UnfinishedCase(EndpointCase):
    def open_end(self, text=None, usage=ZEROS, **message):
        """A reply without a finish reason. The text satisfies the check of its task unless another one is given."""
        def reply(request, prompt):
            whole = self.fake.completion(prompt, finish_reason=None, message=dict(
                {"role": "assistant", "content": ANSWERS[prompt] if text is None else text}, **message))
            request.reply(200, dict(whole, usage=usage))
        return reply

    def rows(self, path=None):
        return [json.loads(line) for line in (path or self.answers).read_text(encoding="utf-8").splitlines()]

    def saved(self, path=None):
        return json.loads(Path(str(path or self.answers) + ".run.json").read_text(encoding="utf-8"))

    def cannot_continue(self, number, reply, words):
        """The run stops at task 2, says why, and no later run with the same name can hide it."""
        self.answers = self.work / ("%d.jsonl" % number)
        self.record, self.partial = (Path(str(self.answers) + s) for s in (".run.json", ".partial"))
        first = self.fake.count + 1
        self.fake.special[first + 1] = reply
        line = self.refused("--min-passed", 1)
        self.assertIn(words, line)
        self.assertIn("The run cannot be continued. Start again with a new name", line)
        self.assertNotIn("saved in the .partial file", line)
        saved = self.partial.read_bytes()
        self.assertEqual(saved.splitlines()[-1], b'{"ended_without_text":2}')
        for more in (), ("--max-tokens", 99):
            self.assertIn("the server ended the answer to task 2 without a text", self.refused(*more))
        self.assertEqual((self.fake.count, self.partial.read_bytes()), (first + 1, saved))
        return line


class StoredReplyTests(UnfinishedCase):
    """The 16 bundled tasks. All replies but the stored ones are plain answers."""

    def replay(self, server, **options):
        replies = {json.loads(line)["prompt"]: REPLIES[server]["replies"].get(json.loads(line)["id"])
                   for line in BUNDLED.read_text(encoding="utf-8").splitlines()}
        stored = json.loads(REPLIES[server]["replies"]["deduplicate"])

        def answer(request, seen):
            if seen["method"] == "GET":
                return request.reply(404)
            prompt = seen["body"]["messages"][-1]["content"]
            asked.append(prompt)
            if replies[prompt] is not None:
                return request.reply(200, replies[prompt].encode("utf-8"))
            whole = dict(stored, id="chatcmpl-%d" % len(asked), usage={"prompt_tokens": 9, "completion_tokens": 1,
                                                                      "total_tokens": 10})
            whole["choices"] = [{"index": 0, "message": {"role": "assistant", "content": "x"}, "finish_reason": "stop"}]
            return request.reply(200, whole)
        asked = []
        fake = self.serve(answer)
        path = self.work / (server + ".jsonl")
        result = self.call("endpoint", "--tasks", BUNDLED, "--url", fake.url, "--model", stored["model"],
                           "--save-answers", path)
        self.assertEqual(len(asked), 16)  # no task was asked twice
        self.assertEqual(self.call("text", "--tasks", BUNDLED, "--answers", path), (result[0], result[1], ""))
        return path, stored, result

    def test_the_real_ollama_reply_is_scored_as_failed_and_marked(self):
        path, stored, (code, out, err) = self.replay("ollama")
        self.assertEqual(code, 0, err)
        report = json.loads(out)
        self.assertEqual((report["tasks"], report["failure_counts"]["truncated"]), (16, 1))
        self.assertIn(LINE % ("1 of 16", "15"), err)
        rows = {r["id"]: r for r in self.rows(path)}
        row = rows["deduplicate"]
        self.assertEqual((row["finish_reason"], row["answer"]), ("length", stored["choices"][0]["message"]["content"]))
        self.assertEqual(row["collected"], {"schema": endpoint.SCHEMA, "artifact_verified": False, "no_finish_reason": {
            "scored_as": "length", "choices": stored["choices"], "usage": ZEROS}})
        self.assertIsNone(row["collected"]["no_finish_reason"]["choices"][0]["finish_reason"])
        self.assertFalse({"choices", "usage"} & row.keys())
        self.assertEqual(sum("no_finish_reason" in r["collected"] for r in rows.values()), 1)
        self.assertEqual(rows["es-handoff"]["choices"], json.loads(
            REPLIES["ollama"]["replies"]["es-handoff"])["choices"])
        self.assertEqual(self.saved(path)["answers_without_finish_reason"], {"count": 1, "scored_as": "length", "tasks": [
            {"task": 15, "id": "deduplicate", "reported": {"finish_reason": None, "usage": ZEROS}}]})

    def test_the_token_limit_of_llama_cpp_gives_the_same_verdict(self):
        verdicts = []
        for server in ("ollama", "llama.cpp"):
            path, _, (_, out, err) = self.replay(server)
            row = [r for r in self.rows(path) if r["id"] == "deduplicate"][0]
            grade = self.grade(row)
            verdicts.append((grade, json.loads(out)["failure_counts"]["truncated"]))
        self.assertEqual(verdicts, [(["truncated", "exact", "line_count"], 1)] * 2)
        self.assertNotIn("finish reason", err)
        self.assertNotIn("answers_without_finish_reason", self.saved(path))
        self.assertIn("choices", row)

    def grade(self, row):
        checks = endpoint.doctor.load(ROOT, "text_checks")
        task = [t for t in checks.load_tasks(BUNDLED) if t["id"] == row["id"]][0]
        return checks.grade(task, row["answer"], row["finish_reason"])["failed"]


class ScoringTests(UnfinishedCase):
    def test_a_text_that_satisfies_the_checks_does_not_pass(self):
        self.assertEqual(json.loads(self.ask()[1])["passed"], 2)
        for number, usage in enumerate((ZEROS, None, {"prompt_tokens": 9, "completion_tokens": 3, "total_tokens": 12}, "odd")):
            with self.subTest(usage=usage):
                self.fake.special[self.fake.count + 1] = self.open_end(usage=usage)
                path = self.work / ("%d.jsonl" % number)
                code, out, err = self.ask("--min-passed", 2, answers=path)
                report = json.loads(out)
                self.assertEqual((code, report["passed"], report["gates_failed"]), (1, 1, ["below_minimum"]), err)
                self.assertEqual(report["failure_counts"], {"truncated": 1, "exact": 1})
                self.assertEqual(self.rows(path)[0]["answer"], "BILLING")
                self.assertEqual(self.saved(path)["answers_without_finish_reason"]["tasks"][0]["reported"],
                                 {"finish_reason": None, "usage": usage})

    def test_a_missing_name_is_not_saved_as_null(self):
        def reply(request, prompt):
            whole = self.fake.completion(prompt)
            del whole["choices"][0]["finish_reason"], whole["usage"]
            request.reply(200, whole)
        self.fake.special[2] = reply
        code, out, err = self.ask()
        self.assertEqual((code, json.loads(out)["passed"]), (0, 1), err)
        self.assertIn(LINE % ("1 of 3", "2"), err)
        self.assertEqual(self.saved()["answers_without_finish_reason"]["tasks"], [{"task": 2, "id": "code", "reported": {}}])
        sent = self.rows()[1]["collected"]["no_finish_reason"]
        self.assertFalse("usage" in sent or "finish_reason" in sent["choices"][0])

    def test_without_a_text(self):
        """Blank text or reasoning shows that the model answered. Without either the run stops."""
        self.fake.special[1] = self.open_end("\n \n")
        self.fake.special[2] = self.open_end("", reasoning="wait wait wait")
        code, out, err = self.ask()
        self.assertEqual((code, json.loads(out)["failure_counts"]), (0, {"truncated": 2, "empty_answer": 2, "exact": 1}), err)
        self.assertIn(LINE % ("2 of 3", "1, 2"), err)

    def test_neither_a_finish_reason_nor_a_text(self):
        # What Ollama 0.32.6 sends by its source if every token was empty. Not seen on a real server.
        empty = {"id": "c1", "object": "chat.completion", "model": "", "system_fingerprint": "fp_ollama", "choices": [
            {"index": 0, "message": {"role": "", "content": ""}, "finish_reason": None}], "usage": ZEROS}
        no_name = {"index": 0, "message": {"role": "assistant", "content": ""}}
        null = {"index": 0, "message": None, "finish_reason": None}
        replies = (lambda r, p: r.reply(200, empty), self.open_end(""), self.open_end("", content=None),
                   *(lambda r, p, choice=choice: r.reply(200, dict(self.fake.completion(p), choices=[choice]))
                     for choice in (no_name, null, {"index": 0, "finish_reason": None}, {"index": 0})))
        for number, reply in enumerate(replies):
            with self.subTest(number=number):
                line = self.cannot_continue(number, reply, "reply to task 2 of 3 cannot be used: it has no finish reason "
                                            "and no text")
                self.assertIn("only empty tokens can cause this", line)

    def test_a_missing_text_with_a_finish_reason_can_be_asked_again(self):
        """The guide says so, and that the files do not show the first reply."""
        for number, reason in enumerate(("stop", "length")):
            with self.subTest(reason=reason):
                path = self.work / ("%d.jsonl" % number)
                self.fake.special[self.fake.count + 2] = lambda r, p, end=reason: r.reply(200, self.fake.completion(
                    p, finish_reason=end, message={"role": "assistant", "content": None, "reasoning": "hmm"}))
                code, _, err = self.ask(answers=path)
                self.assertEqual(code, 2, err)
                self.assertIn("it has reasoning but no answer", err)
                self.assertEqual(self.ask(answers=path)[0], 0)
                self.assertNotIn("hmm", path.read_text(encoding="utf-8") + json.dumps(self.saved(path)))

    def test_no_text_but_reasoning_or_something_else(self):
        """A second try could pass here too and leave no trace of the first one."""
        def no_name(request, prompt):
            request.reply(200, dict(self.fake.completion(prompt, finish_reason=None, message={
                "content": None, "reasoning": "hmm"}), model=""))
        thinking = "it has no finish reason, and it has reasoning but no answer. The task was not asked again"
        other = ("it has no finish reason and no text. Its message holds something else, which this command cannot score. "
                 "The task was not asked again")
        cases = ((thinking, self.open_end("", content=None, reasoning="hmm")),
                 (thinking, self.open_end("", content=None, reasoning_content="hmm", notes="x")), (thinking, no_name),
                 (other, self.open_end("", notes="hmm")), (other, self.open_end("", content=None, notes=["hmm"])),
                 (other, self.open_end("", content=[{"type": "text", "text": "Tx-0084B"}])),
                 (other, self.open_end("", input_truncated=True)))
        for number, (words, reply) in enumerate(cases):
            with self.subTest(number=number):
                self.cannot_continue(number, reply, "the reply to task 2 of 3 cannot be used: " + words)

    def test_such_an_end_of_the_first_answer_is_noted_too(self):
        self.fake.special[1] = self.open_end("")
        self.refused()
        self.assertEqual(len(self.partial.read_bytes().splitlines()), 2)  # the header and the note
        self.assertIn("ended the answer to task 1 without a text", self.refused())
        self.assertEqual(self.fake.count, 1)
        self.partial.write_bytes(self.partial.read_bytes().replace(b'text":1', b'text":"1"'))
        self.assertIn("the .partial file is damaged", self.refused())

    def test_many_are_counted_and_the_line_stays_short(self):
        many = [{"id": "t%d" % n, "prompt": TASKS[0]["prompt"], "checks": {"exact": "BILLING"}} for n in range(12)]
        self.tasks.write_text("".join(json.dumps(t) + "\n" for t in many), encoding="utf-8")
        self.fake.special = {n: self.open_end() for n in range(1, 13)}
        code, out, err = self.ask()
        self.assertEqual((code, json.loads(out)["passed"]), (0, 0))
        self.assertIn(LINE % ("12 of 12", "1, 2, 3, 4, 5, 6, 7, 8, 9, 10 and 2 more"), err)
        self.assertEqual(self.saved()["answers_without_finish_reason"]["count"], 12)
        self.assertEqual(self.fake.count, 12)

    def test_a_cut_reply_still_stops_the_run(self):
        whole = json.dumps(self.fake.completion(TASKS[1]["prompt"], finish_reason=None)).encode()
        for number, (length, words) in enumerate(((None, "cannot be read as JSON"), (len(whole), "connection was cut"))):
            self.answers = self.work / ("%d.jsonl" % number)
            self.fake.special[self.fake.count + 2] = lambda r, p, n=length: r.reply(200, whole[:-9], length=n)
            self.assertIn(words, self.refused())

    def test_the_key_is_not_saved_with_such_an_answer(self):
        self.fake.special[1] = self.open_end(debug=KEY)
        self.assertIn("repeats the key", self.refused("--key-env", "QC_TEST_KEY"))


class RepeatErrorTests(UnfinishedCase):
    """The stored replies of Ollama 0.40.25. The first try got HTTP 500 and no text, the second one a finished answer."""

    def stored(self, name):
        kept = REPLIES["ollama-0.40.25"][name]
        return lambda request, prompt: request.reply(kept["status"], kept["body"].encode("utf-8"))

    def test_the_task_is_not_asked_again(self):
        line = self.cannot_continue(0, self.stored("first_try"),
                                    "ended the answer to task 2 of 3 because the model repeated one token (HTTP 500)")
        self.assertIn("a new name for --save-answers, if possible on a newly started server.", line)
        self.assertIn("With --max-tokens 99 or less the limit should end the answer first", line)
        self.assertIn("Use the same limit for the baseline run.", line)
        self.assertEqual(self.fake.count, 2)

    def test_the_second_reply_is_kept_as_reported(self):
        """Its token counts hold an object of their own: 63 of 64 prompt tokens came from the cache of the server."""
        line = [x for x in BUNDLED.read_text(encoding="utf-8").splitlines() if json.loads(x)["id"] == "deduplicate"][0]
        self.tasks.write_text(line + "\n", encoding="utf-8")
        self.fake.special[1] = self.stored("second_try")
        code, out, err = self.ask()
        self.assertEqual((code, json.loads(out)["tasks"], json.loads(out)["failure_counts"].get("truncated", 0)), (0, 1, 0), err)
        row, = self.rows()
        sent = json.loads(REPLIES["ollama-0.40.25"]["second_try"]["body"])
        self.assertEqual({k: row[k] for k in sent if k != "id"}, {k: v for k, v in sent.items() if k != "id"})
        self.assertEqual(row["usage"], {"prompt_tokens": 64, "prompt_tokens_details": {"cached_tokens": 63},
                                        "completion_tokens": 5, "total_tokens": 69})
        self.assertEqual((row["answer"], row["finish_reason"]), ("oak\nelm", "stop"))
        self.assertNotIn("no_finish_reason", row["collected"])


class LaterRunTests(UnfinishedCase):
    def test_a_resumed_run_keeps_the_answer_and_its_mark(self):
        self.fake.special = {1: self.open_end(), 2: lambda r, p: r.reply(200, b"{")}
        self.assertIn("1 of 3 answers are saved", self.refused())
        saved = self.partial.read_bytes().splitlines()[1]
        code, out, err = self.ask()
        self.assertEqual((code, json.loads(out)["passed"]), (0, 1), err)
        self.assertEqual([r["body"]["messages"][-1]["content"] for r in self.fake.chats()],
                         [TASKS[i]["prompt"] for i in (0, 1, 1, 2)])
        self.assertEqual(self.answers.read_bytes().splitlines()[0], saved)
        self.assertIn(LINE % ("1 of 3", "1"), err)
        record = self.saved()
        self.assertEqual((record["continued"], record["answers_without_finish_reason"]["count"]), (True, 1))
        self.assertEqual(record["answers_sha256"], hashlib.sha256(self.answers.read_bytes()).hexdigest())

    def test_a_marked_answer_that_was_turned_into_a_pass_is_refused(self):
        self.fake.special = {1: self.open_end(), 2: lambda r, p: r.reply(200, b"{")}
        self.refused()
        good = self.partial.read_bytes()
        for old, new in ((b'"finish_reason":"length"', b'"finish_reason":"stop"'),
                         (b'"answer":"BILLING"', b'"answer":"other"'), (b'"choices":[{', b'"choices":[],"x":[{')):
            self.assertEqual(good.count(old), 1)
            self.partial.write_bytes(good.replace(old, new))
            self.assertIn("the .partial file is damaged", self.refused())

    def test_comparisons(self):
        """An answer without a finish reason is a failure on both sides of a comparison."""
        whole, cut = self.work / "whole.json", self.work / "cut.json"
        self.assertEqual(self.ask("--save", whole, answers=self.work / "1.jsonl")[0], 0)
        self.fake.special[4] = self.open_end()
        code, out, err = self.ask("--save", cut, "--baseline", whole, "--fail-on-regression", answers=self.work / "2.jsonl")
        report = json.loads(out)
        self.assertIn("Used as a --baseline, it cannot show a new failure of these tasks", err)
        self.assertEqual((code, report["newly_failed"], report["gates_failed"]), (1, 1, ["new_failure"]))
        self.fake.special[7] = self.open_end()
        code, out, err = self.ask("--baseline", cut, "--fail-on-regression", answers=self.work / "3.jsonl")
        report = json.loads(out)
        self.assertEqual((code, report["baseline_passed"], report["newly_failed"], report["failed_both"]), (0, 1, 0, 2))
        self.assertNotIn("--save record", err)
        code, out, _ = self.ask("--baseline", cut, "--fail-on-regression", answers=self.work / "4.jsonl")
        report = json.loads(out)
        self.assertEqual((code, report["recovered"], report["newly_failed"]), (0, 1, 0))
        # A finished wrong answer is not a new failure against such a record. The docs and the --save line say so.
        self.fake.special[13] = lambda r, p: r.reply(200, self.fake.completion(
            p, message={"role": "assistant", "content": "WRONG"}))
        code, out, _ = self.ask("--baseline", cut, "--fail-on-regression", answers=self.work / "5.jsonl")
        report = json.loads(out)
        self.assertEqual((code, report["newly_failed"], report["failed_both"]), (0, 0, 2))
        # The record of the screen keeps the finish reason it was given and nothing of the mark.
        self.assertEqual(json.loads(cut.read_text())["rows"][0], {"id": "queue", "answer": "BILLING", "finish_reason": "length"})


if __name__ == "__main__":
    unittest.main()
