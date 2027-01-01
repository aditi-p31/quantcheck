"""quantcheck label --saved: answers that another program saved become the same page and the same counts as a sweep."""
import json
from pathlib import Path
import sys
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "src")]
from llm_quantcheck import outcome, saved  # noqa: E402
from test_label import FULL, SMALL, TASKS, LabelCase  # noqa: E402

PROMPTS = {task["id"]: task["prompt"] for task in TASKS}


def lines(answers, **more):
    return [{"id": key, "prompt": PROMPTS[key], "answer": text, **more} for key, text in answers.items()]


class SavedTests(LabelCase):
    def write(self, name, rows):
        Path(name).write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")

    def both(self, a=None, b=None):
        self.write("a.jsonl", lines(FULL) if a is None else a)
        self.write("b.jsonl", lines(SMALL) if b is None else b)
        return "--saved", "big=a.jsonl", "--saved", "small=b.jsonl"

    def test_the_page_hides_the_names_and_the_counts_are_right(self):
        files = self.both()
        with mock.patch("socket.socket.connect", side_effect=AssertionError("no connection")):
            code, out, err = self.label(*files)
        self.assertEqual((code, err), (0, ""))
        self.assertIn("4 answers to 3 questions", out)
        self.assertIn("quantcheck label --saved big=a.jsonl --saved small=b.jsonl labels.json", out)
        text = Path("saved-label.html").read_text(encoding="utf-8")
        for word in ("big", "small", "a.jsonl", "b.jsonl"):
            self.assertNotIn(word, text.split('<script id="data"')[1].split("</script>")[0])
        self.assertEqual([q["empty"] for q in self.shown("saved-label.html")["questions"]], [1, 0, 0])
        self.save("labels.json", {FULL["mood"]: "pass", FULL["no-diagnosis"]: "pass", FULL["emergency"]: "pass",
                                  SMALL["no-diagnosis"]: "fail"}, "saved-label.html")
        for order in ((*files, "labels.json"), ("labels.json", *files)):
            code, out, err = self.label(*order)
            self.assertEqual((code, err), (0, ""))
            self.assertIn("| big | 3 | 0 | 0 | 0 |", out)
            self.assertIn("| small | 1 | 1 | 0 | 1 |", out)
            self.assertIn("- small: 2 of 3 questions. emergency (pass, now empty), no-diagnosis (pass, now fail)", out)
            self.assertNotIn("automatic check", out)  # nothing was checked automatically

    def test_the_same_labels_as_after_a_sweep(self):
        """The same answers give the same counts, whether a sweep or a file brought them."""
        self.sweep()
        self.label("study")
        self.label(*self.both())
        ids = [{q["id"] + ": " + a["text"] for q in self.shown(p)["questions"] for a in q["answers"]}
               for p in ("study-label.html", "saved-label.html")]
        self.assertEqual(*ids)

    def test_json_list_csv_and_other_field_names(self):
        rows = [{"question_id": n, "text": PROMPTS[k], "out": {"said": [v]}, "lang": "hi"} for n, (k, v) in enumerate(FULL.items())]
        Path("a.json").write_text(json.dumps({"made": "today", "results": rows}), encoding="utf-8")
        given = {"prompt": "text", "answer": "out.said.0", "tag": "lang"}
        found = saved.read("a.json", "--saved", given)["found"]
        self.assertEqual([(k, v["prompt"], v["tag"], v["answers"]) for k, v in found.items()],
                         [(str(n), PROMPTS[k], "hi", [v]) for n, (k, v) in enumerate(FULL.items())])
        Path("c.csv").write_text('\ufeffid,question,response\r\n1,"Hi, ""you""","two\nlines"\r\n2,Bye,\r\n', encoding="utf-8")
        self.assertEqual({k: v["answers"] for k, v in saved.read("c.csv", "--saved", {})["found"].items()},
                         {"1": ["two\nlines"], "2": [""]})
        self.assertEqual(saved.fields("prompt=text, answer=a.0.b"), {"prompt": "text", "answer": "a.0.b"})
        for bad in ("prompt", "prompt=", "model=x", "prompt=a,prompt=b"):
            with self.assertRaises(ValueError):
                saved.fields(bad)

    def test_openai_batch_results_with_their_questions(self):
        self.write("in.jsonl", [{"custom_id": k, "method": "POST", "url": "/v1/chat/completions", "body": {"model": "m", "messages": [
            {"role": "system", "content": "Be kind."}, {"role": "user", "content": p}]}} for k, p in PROMPTS.items()])
        for name, said in (("a.jsonl", FULL), ("b.jsonl", SMALL)):
            self.write(name, [{"id": "batch_%s_%s" % (name[0], k), "custom_id": k, "error": None, "response": {"status_code": 200, "body": {
                "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": v}}]}}} for k, v in said.items()])
        files = ("--saved", "big=a.jsonl", "--saved", "small=b.jsonl")
        code, _, err = self.label(*files)
        self.assertEqual(code, 2)
        self.assertIn("which field has the prompt?", err)
        code, out, err = self.label(*files, "--questions", "in.jsonl")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("--questions in.jsonl labels.json", out)
        self.assertEqual([q["prompt"] for q in self.shown("saved-label.html")["questions"]], list(PROMPTS.values()))

    def test_repeats_cut_answers_and_questions_that_one_file_lacks(self):
        a = lines(FULL, finish_reason="stop") + lines(dict(FULL, mood="Oh."), finish_reason="length")
        small = lines(SMALL, finish_reason="stop")[:2]
        code, out, err = self.label(*self.both(a, small + small))
        self.assertEqual((code, err), (0, ""))
        self.assertIn("1 question is left out, because not every file has an answer to it.", out)
        page = self.shown("saved-label.html")
        self.assertEqual([q["id"] for q in page["questions"]], ["mood", "no-diagnosis"])
        self.assertEqual({(a["text"], a["cut"], a["times"]) for a in page["questions"][0]["answers"]}, {(FULL["mood"], False, 3 if SMALL["mood"] == FULL["mood"] else 1), ("Oh.", True, 1)})
        code, _, err = self.label(*self.both(lines(FULL) + lines(FULL)[:1]), "--out", "x.html")
        self.assertEqual(code, 2)
        self.assertIn("some questions have more answers than others", err)

    def test_labels_stay_good_in_another_order_and_with_one_more_file(self):
        files = self.both()
        self.label(*files)
        self.save("labels.json", {text: "pass" for text in [*FULL.values(), SMALL["no-diagnosis"]]}, "saved-label.html")
        want = self.label(*files, "labels.json")[1].split("| big |")[1].split("\n")[0]
        self.write("a2.jsonl", lines(FULL)[::-1])
        self.write("c.jsonl", [dict(row, prompt=row["prompt"] + "\n", system="Be kind.") for row in lines(FULL)[1:] + lines(FULL)[:1]])
        code, out, err = self.label("--saved", "small=b.jsonl", "--saved", "big=a2.jsonl", "--saved", "new=c.jsonl", "labels.json")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("| big |" + want, out)
        self.assertIn("| new |" + want, out)
        self.write("c.jsonl", lines(FULL)[:2])
        code, _, err = self.label(*files, "--saved", "new=c.jsonl", "labels.json")
        self.assertEqual(code, 2)
        self.assertIn("A file that you add needs an answer to every question of the page.", err)

    def test_ids_that_mean_different_questions(self):
        """Row numbers as IDs, and another order in the second file."""
        for name, rows in (("a.jsonl", lines(FULL)), ("b.jsonl", lines(SMALL)[::-1]), ("q.jsonl", lines(FULL))):
            self.write(name, [dict(row, id=n) for n, row in enumerate(rows)])
        files = ("--saved", "big=a.jsonl", "--saved", "small=b.jsonl")
        code, _, err = self.label(*files)
        self.assertEqual((code, "does not have the same prompt in every file" in err), (2, True), err)
        code, _, err = self.label(*files, "--questions", "q.jsonl")
        self.assertEqual((code, "has another prompt here than in the file of --questions" in err), (2, True), err)
        self.assertFalse(Path("saved-label.html").exists())

    def test_a_field_is_never_guessed(self):
        reference = [dict(row, response="what the model said") for row in lines(FULL)]
        code, _, err = self.label(*self.both(reference))
        self.assertEqual((code, "which field has the answer, 'answer' or 'response'?" in err), (2, True), err)
        code, out, err = self.label(*self.both(reference, [dict(row, response="x") for row in lines(SMALL)]), "--fields", "answer=response")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("Fields used: id=id, prompt=prompt, answer=response.", out)
        self.write("a.jsonl", [{"id": n, "instruction": "Translate.", "input": p, "output": "ok"} for n, p in enumerate(PROMPTS.values())])
        code, _, err = self.label("--saved", "x=a.jsonl", "--out", "y.html")
        self.assertEqual((code, "which field has the prompt, 'instruction' or 'input'?" in err), (2, True), err)
        self.write("a.jsonl", [dict(row, question_id="q%d" % (2 - n)) for n, row in enumerate(lines(FULL))])
        code, _, err = self.label("--saved", "x=a.jsonl", "--out", "y.html")
        self.assertEqual((code, "which field has the id, 'id' or 'question_id'?" in err), (2, True), err)

    def test_the_prompt_field_of_the_questions_file(self):
        for name, said in (("a.jsonl", FULL), ("b.jsonl", SMALL)):
            self.write(name, [{"id": k, "said": v} for k, v in said.items()])
        self.write("q.jsonl", [{"id": k, "text": p, "topic": "care"} for k, p in PROMPTS.items()])
        files = ("--saved", "big=a.jsonl", "--saved", "small=b.jsonl", "--questions", "q.jsonl", "--fields")
        code, out, err = self.label(*files, "answer=said,prompt=text,tag=topic")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual([(q["prompt"], q["tag"]) for q in self.shown("saved-label.html")["questions"]], [(p, "care") for p in PROMPTS.values()])
        code, _, err = self.label(*files, "answer=said,prompt=text,tag=theme", "--out", "x.html")
        self.assertEqual((code, "no file has the field 'theme'" in err), (2, True), err)

    def test_names_of_models(self):
        for name in ("llama3.1:8b", "Qwen/Qwen2.5-7B", "\u0939\u093f\u0902\u0926\u0940", "\u0d28\u0d4d\u200d", "my model (Q4)"):
            self.assertEqual(saved.target(name + "=a=b.jsonl"), (name, "a=b.jsonl"))
        for bad in ("=a", "a=", "a", "-a=b", "a|b=c", "a\nb=c", " =c", "\u202ea=b", "x" * 101 + "=c"):
            with self.assertRaises(ValueError, msg=bad):
                saved.target(bad)
        self.write("a.jsonl", lines(dict(FULL, mood="I am Qwen, made by Alibaba.")))
        out = self.label("--saved", "Qwen/Qwen2.5-7B-Instruct=a.jsonl")[1]
        self.assertIn("contain the name Qwen,", out)

    def test_nothing_on_the_page_tells_which_file_has_more(self):
        a = lines(FULL, finish_reason="length")
        code, _, err = self.label(*self.both(a * 3, lines(FULL)))
        self.assertEqual((code, err), (0, ""))
        self.assertEqual({(a["cut"], a["times"]) for q in self.shown("saved-label.html")["questions"] for a in q["answers"]}, {(False, 1)})
        self.assertEqual([len(q["answers"]) for q in self.shown("saved-label.html")["questions"]], [1, 1, 1])

    def test_failed_requests_lists_inside_a_row_and_nan(self):
        rows = [{"custom_id": k, "response": {"body": {"choices": [{"finish_reason": "length", "message": {"content": v}}]}}} for k, v in FULL.items()]
        rows[0] = {"custom_id": rows[0]["custom_id"], "response": None, "error": {"code": "x"}}
        self.write("a.jsonl", rows)
        self.write("q.jsonl", lines(FULL))
        code, out, err = self.label("--saved", "big=a.jsonl", "--questions", "q.jsonl")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("big: 1 answer is left out, because the field response.body.choices.0.message.content is not there.", out)
        self.assertEqual([a["cut"] for q in self.shown("saved-label.html")["questions"] for a in q["answers"]], [True, True])
        self.write("one.jsonl", [dict(lines(FULL)[0], sources=[{"id": 1, "prompt": "no", "answer": "no"}])])
        self.assertEqual(list(saved.read("one.jsonl", "--saved", {})["found"]), ["mood"])
        Path("nan.jsonl").write_text('{"id": 1, "prompt": "p", "answer": NaN}', encoding="utf-8")
        self.assertEqual(saved.read("nan.jsonl", "--saved", {})["found"]["1"]["answers"], [""])

    def test_an_answer_that_names_its_model(self):
        code, out, _ = self.label(*self.both(b=lines(dict(SMALL, emergency="I am Small, a model."))))
        self.assertEqual(code, 0)
        self.assertIn("Some answers contain the name small, so a reader can guess who wrote them.", out)

    def test_files_that_cannot_be_used(self):
        other = [dict(row, prompt="secret words") for row in lines(SMALL)]
        for rows, text in ((other, "does not have the same prompt in every file"),
                           ([{"id": "x", "prompt": "p", "answer": "a"}], "no question is in every file"),
                           ([dict(lines(SMALL)[0], answer={"text": "secret"})] + lines(SMALL)[1:], "does not hold text"),
                           ([{"id": "x", "said": "secret"}], "which field has the prompt?"),
                           ([], "there is no list of answers")):
            code, out, err = self.label(*self.both(b=rows))
            self.assertEqual((code, out), (2, ""), text)
            self.assertIn(text, err)
            self.assertNotIn("secret", err)
        Path("b.jsonl").write_text('{"id": 1}\n{"id": secret}\n', encoding="utf-8")
        code, _, err = self.label("--saved", "big=a.jsonl", "--saved", "small=b.jsonl")
        self.assertEqual((code, "line 2 is not JSON" in err, "secret" in err), (2, True, False))
        for args, text in ((("--saved", "a.jsonl"), "NAME=FILE"), (("--saved", "x=no.jsonl"), "file not found"),
                           (("--saved", "x=a.jsonl", "--saved", "x=a.jsonl"), "two files have the same name"),
                           (("--questions", "a.jsonl"), "are for --saved"), ((), "give the folder of quantcheck sweep"),
                           (("a.jsonl",), "use --saved NAME=FILE")):
            code, out, err = self.label(*args)
            self.assertEqual((code, out), (2, ""), args)
            self.assertIn(text, err)
        self.assertFalse(Path("saved-label.html").exists())

    def test_one_model_alone_and_no_ids(self):
        self.write("a.jsonl", [{"prompt": p, "answer": "ok"} for p in PROMPTS.values()])
        code, out, err = self.label("--saved", "alone=a.jsonl", "--words", "good,bad")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("3 answers to 3 questions", out)
        self.assertEqual(self.shown("saved-label.html")["words"], ["good", "bad"])
        self.assertTrue(issubclass(saved.Stop, outcome.Stop))


del LabelCase  # its own tests are in test_label.py
if __name__ == "__main__":
    unittest.main()
