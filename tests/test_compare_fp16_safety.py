"""Regression tests for incomplete or mismatched evidence. No network or model needed."""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import unittest
from unittest.mock import Mock, patch

if __package__:
    from . import test_compare_fp16 as fixtures
else:
    import test_compare_fp16 as fixtures

cf = fixtures.cf


def response():
    return {"model": "test.gguf", "choices": [{"message": {"role": "assistant", "content": "test output"},
                                              "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10}}


class PromptInputTests(fixtures.TempDirCase):
    def test_reject_malformed_file_before_inference(self):
        path = Path(self.tmp) / "questions.jsonl"
        for bad in ("a malformed first line", '[{"prompt":"wrong format"}]', '{"prompt":"x","prompt":"z"}',
                    '{"prompt":"x","id":false}', '{"prompt":"x","id":""}', '{"prompt":"x","tag":123}',
                    '{"prompt":"x","system":[]}', '{"prompt":"x","id":"line\\nbreak"}',
                    '{"prompt":"\\ud800"}', '{"prompt":"x","system":" "}',
                    '{"prompt":"x","id":0}\n{"prompt":"y","id":"0"}'):
            path.write_text(bad)
            with self.subTest(bad=bad), self.assertRaises(cf.PreflightStop):
                cf.load_prompts(path)
        path.write_bytes(b"\xff")
        with self.assertRaises(cf.PreflightStop):
            cf.load_prompts(path)

    def test_numeric_zero_id_unicode_and_check_notice(self):
        path = Path(self.tmp) / "questions.jsonl"
        path.write_text('\ufeff{"id":0,"prompt":"hello\u2028world","checks":[]}\n', encoding="utf-8")
        p, = cf.load_prompts(path)
        self.assertEqual((p["id"], p["prompt"], p["has_checks"]), ("0", "hello\u2028world", True))

    def test_cleaned_log_names_must_be_unique(self):
        for a, b in [("x:y", "x y"), ("Ref", "ref"), ("\ninvalid", "abc")]:
            with self.assertRaises(cf.PreflightStop):
                cf.assign_labels([(a, "a"), (b, "b")])


class ProtocolTests(fixtures.TempDirCase):
    def test_missing_and_contradictory_metadata(self):
        for key, bad in (("choices", []), ("choices", [None]), ("choices", [{}, {}]),
                         ("message", {"content": None}), ("message", {"role": "user", "content": "hi"}),
                         ("message", {"content": "", "tool_calls": [{}]}), ("finish_reason", "error"),
                         ("finish_reason", None), ("usage", {}), ("prompt_tokens", True),
                         ("prompt_tokens", -1), ("prompt_tokens", 99999), ("completion_tokens", 0),
                         ("completion_tokens", 99999), ("completion_tokens", True), ("total_tokens", 20),
                         ("prompt_tokens_details", {"cached_tokens": 3}), ("truncated", True)):
            obj = response()
            target = (obj["choices"][0] if key in ("message", "finish_reason") else
                      obj if key in ("choices", "usage", "truncated") else obj["usage"])
            target[key] = bad
            with self.subTest(key=key, bad=bad), self.assertRaises(cf.LlamaError):
                cf._chat_answer(obj, cf.DECODE_DEFAULTS)

    def test_refusals_function_calls_and_inadequate_context_are_not_graded(self):
        for key in ("refusal", "function_call", "tool_calls", "error", "input_truncated", "truncated"):
            obj = response()
            obj["choices"][0]["message"][key] = "private"
            with self.subTest(key=key), self.assertRaises(cf.LlamaError):
                cf._chat_answer(obj, cf.DECODE_DEFAULTS)
        obj = response()
        with self.assertRaises(cf.LlamaError):
            cf._chat_answer(obj, {"ctx": 16, "max_tokens": 10})
        self.assertEqual(cf._chat_answer(obj, {"ctx": 16, "max_tokens": 9})["prompt_tokens"], 7)

    def test_partial_or_conflicting_chat_reply(self):
        for level, changes in (
            ("root", {"status": "failed"}), ("root", {"incomplete_details": {}}),
            ("root", {"object": "chat.completion.chunk"}), ("root", {"completion_tokens": 2}),
            ("choice", {"index": False}), ("choice", {"index": 1}), ("choice", {"delta": {}}),
            ("choice", {"status": "in_progress"}), ("message", {"status": "cancelled"}),
            ("message", {"audio": {}}), ("message", {"reasoning": "a", "reasoning_content": "b"}),
            ("usage", {"prompt_tokens_details": {"audio_tokens": 1}}),
            ("usage", {"completion_tokens_details": {"audio_tokens": 1}}),
            ("usage", {"completion_tokens_details": {"reasoning_tokens": 4}}),
            ("usage", {"completion_tokens_details": {"reasoning_tokens": True}}),
            ("usage", {"completion_tokens_details": {"reasoning_tokens": -1}}),
            ("usage", {"completion_tokens_details": []}),
        ):
            obj = response()
            choice = obj["choices"][0]
            parts = dict(root=obj, choice=choice, message=choice["message"], usage=obj["usage"])
            parts[level].update(changes)
            with self.subTest(level=level, changes=changes), self.assertRaises(cf.LlamaError):
                cf._chat_answer(obj, cf.DECODE_DEFAULTS)

    def test_final_response_optional_metadata_and_overlapping_details(self):
        obj = response()
        obj.update(object="chat.completion", status="completed", incomplete_details=None)
        choice = obj["choices"][0]
        choice.update(index=0, delta=None, finish_reason="length")
        choice["message"].update(reasoning_content="private", reasoning="private", audio=None)
        obj["usage"].update(prompt_tokens_details={"audio_tokens": None, "cached_tokens": 0},
                            completion_tokens_details={"reasoning_tokens": 2, "audio_tokens": 0,
                                                       "accepted_prediction_tokens": 2})
        row = cf._chat_answer(obj, cf.DECODE_DEFAULTS)
        self.assertEqual(row, {"answer": "test output", "reasoning": "private",
                               "prompt_tokens": 7, "completion_tokens": 3, "finish_reason": "length"})

    def test_true_empty_answer_remains_a_flag(self):
        obj = response()
        obj["choices"][0]["message"]["content"] = ""
        obj["usage"].update(completion_tokens=0, total_tokens=7)
        row = cf._chat_answer(obj, cf.DECODE_DEFAULTS)
        self.assertTrue(cf.answer_features(row["answer"], row["finish_reason"])["empty"])

    def test_no_proxy_or_redirect(self):
        with patch.object(cf.http.client, "HTTPConnection") as client:
            with self.assertRaises(cf.LlamaError):
                cf._http("http://other.invalid:8080/v1/chat/completions")
            client.assert_not_called()
            reply = client.return_value.getresponse.return_value.__enter__.return_value
            reply.status = 302
            with self.assertRaises(cf.LlamaError):
                cf._http("http://127.0.0.1:8080/props")
            client.assert_called_once_with("127.0.0.1", 8080, timeout=cf.REQUEST_TIMEOUT)

    def server(self):
        return cf.LlamaServer("fixture", self.gguf("test.gguf"), os.path.join(self.tmp, "test.log"), 4096, 42)

    def mock_chat_server(self):
        srv = self.server()
        srv.proc = Mock()
        srv.proc.poll.return_value = None
        srv.base = "http://127.0.0.1:9000"
        return srv

    def test_chat_response_ids_optional_and_scoped_to_server(self):
        expected = cf._chat_answer(response(), cf.DECODE_DEFAULTS)
        fresh = ({"id": "first"}, {"id": "second"})
        for fields in (({}, {}), fresh, fresh):
            srv = self.mock_chat_server()
            with patch.object(cf, "_http", side_effect=[dict(response(), **f) for f in fields]):
                for prompt in ("one", "two"):
                    self.assertEqual(srv.chat({"prompt": prompt}, cf.DECODE_DEFAULTS), expected)

    def test_chat_response_ids_reject_reuse_changes_and_invalid_values(self):
        first = {"id": "first"}
        cases = [(first, first), (first, {"id": "second"}, first), (first, {}), ({}, first)]
        cases.extend(({"id": v},) for v in (None, 7, [], "", " ", " x", "x ", "x\ny"))
        for fields in cases:
            srv = self.mock_chat_server()
            replies = [dict(response(), **f) for f in fields]
            with self.subTest(fields=fields), patch.object(cf, "_http", side_effect=replies):
                for i in range(len(replies) - 1):
                    srv.chat({"prompt": str(i)}, cf.DECODE_DEFAULTS)
                with self.assertRaisesRegex(cf.LlamaError, "^invalid or repeated chat response ID$"):
                    srv.chat({"prompt": "next"}, cf.DECODE_DEFAULTS)

    def test_wrong_model_or_fingerprint(self):
        srv = self.server()
        srv.proc = Mock()
        srv.proc.poll.return_value = None
        srv.base = "http://127.0.0.1:9000"
        with patch.object(cf, "_http") as http:
            http.return_value = {"model_path": self.gguf("wrong.gguf"), "chat_template": "valid"}
            with self.assertRaisesRegex(cf.LlamaError, "GGUF"):
                srv._verify_server()
            http.return_value = response()
            p = {"prompt": "synthetic"}
            self.assertEqual(srv.chat(p, cf.DECODE_DEFAULTS)["answer"], "test output")
            http.return_value["system_fingerprint"] = "other"
            with self.assertRaisesRegex(cf.LlamaError, "identity"):
                srv.chat(p, cf.DECODE_DEFAULTS)
            http.return_value["model"] = "something-else.gguf"
            with self.assertRaisesRegex(cf.LlamaError, "model"):
                srv.chat(p, cf.DECODE_DEFAULTS)

    def test_startup_error_cleans_process_and_key(self):
        srv = self.server()
        with patch.object(cf, "free_port", return_value=9000), patch.object(cf.subprocess, "Popen") as start, \
                patch.object(cf, "_http", side_effect=[{"status": "ok"}, {"chat_template": "valid"}]):
            process = start.return_value
            process.poll.return_value = None
            process.wait.side_effect = [subprocess.TimeoutExpired("server", 30), 0]
            with self.assertRaisesRegex(cf.LlamaError, "served GGUF"):
                srv.start()
            process.terminate.assert_called_once()
            process.kill.assert_called_once()
            args = start.call_args[0][0]
            self.assertFalse(Path(args[args.index("--api-key-file") + 1]).exists())
            self.assertIsNone(srv.log)
            self.assertNotIn(srv._key, Path(srv.log_path).read_text())

    def test_failure_to_launch_closes_log(self):
        srv = self.server()
        with patch.object(cf, "free_port", return_value=9000), \
                patch.object(cf.subprocess, "Popen", side_effect=OSError("fixture")):
            with self.assertRaises(OSError):
                srv.start()
        self.assertIsNone(srv.log)
        self.assertIsNone(srv._auth)


class ComparisonTests(fixtures.TempDirCase):
    def setUp(self):
        super().setUp()
        self.ref = self.gguf("private-ref.gguf")
        self.q = self.gguf("private-q.gguf", kv=fixtures.model_kv(15), tensors=fixtures.model_tensors(12))
        self.source = Path(self.tmp) / "private-source.txt"
        self.source.write_text("private-text")
        self.prompts = Path(self.tmp) / "prompts.jsonl"
        self.prompts.write_text('{"prompt":"private-prompt","system":"private-system",'
                                '"id":"private-id","tag":"private-tag","checks":[]}\n')
        self.log = fixtures.read(os.path.join(fixtures.PPL_DIR, "qwen3b-F16.log"))

    def invoke(self, *extra, out="out", chat=None):
        self.out = Path(self.tmp) / out
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.object(cf, "find_binary", return_value="fixture"), \
                patch.object(cf, "llama_version", return_value="private-version"), \
                patch.object(cf, "run_logged", return_value=(0, self.log)) as calls, \
                patch.object(cf, "LlamaServer") as server, \
                contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            server.return_value.served_template.return_value = fixtures.TEMPLATE
            server.return_value.chat.side_effect = chat or (lambda *args: {
                "answer": "private-answer", "reasoning": None, "completion_tokens": 3,
                "prompt_tokens": 7, "finish_reason": "stop"})
            code = cf.run(["--reference", self.ref, "--quantized", self.q, "--text", str(self.source),
                           "--out-dir", str(self.out), *extra])
        self.stdout, self.stderr = stdout.getvalue(), stderr.getvalue()
        self.calls = calls
        return code

    def test_failed_second_response_writes_no_partial_export(self):
        first, second = response(), response()
        second.update(status="failed", incomplete_details={"reason": "private-detail"})
        replies = iter([first, second])

        def chat(*args):
            return cf._chat_answer(next(replies), cf.DECODE_DEFAULTS)

        self.assertEqual(self.invoke("--prompts", str(self.prompts), chat=chat), cf.EXIT_LLAMA)
        report = (self.out / "report.json").read_text()
        self.assertNotIn("answers_sha256", json.loads(report))
        self.assertNotIn("private-detail", report + self.stdout + self.stderr)
        for name in ("answers.jsonl", "side_by_side.md"):
            self.assertFalse((self.out / name).exists())

    def test_private_bound_answers(self):
        self.assertEqual(self.invoke("--prompts", str(self.prompts)), cf.EXIT_OK)
        rep = json.loads((self.out / "report.json").read_text())
        answers = (self.out / "answers.jsonl").read_bytes()
        self.assertEqual(rep["answers_sha256"], hashlib.sha256(answers).hexdigest())
        self.assertEqual(rep["answers_count"], 2)
        self.assertTrue(rep["prompts"]["checks_skipped"])
        self.assertIn("text_screen.py", self.stderr)
        self.assertTrue(all(json.loads(row)["prompt_tokens"] == 7 for row in answers.splitlines()))
        if os.name == "posix":
            for path in self.out.rglob("*"):
                self.assertEqual(path.stat().st_mode & 0o077, 0, path)

    def test_public_report_and_output_use_aggregate_allowlist(self):
        self.assertEqual(self.invoke("--prompts", str(self.prompts), "--share-only"), cf.EXIT_OK)
        summary = self.out / "summary.json"
        self.assertEqual(list(self.out.iterdir()), [summary])
        self.assertEqual(json.loads(summary.read_text()), json.loads(self.stdout))
        self.assertEqual(json.loads(self.stdout)["n_prompts"], 1)
        for sensitive in ("private", "sha256", self.tmp, "flags_by_prompt_id", "fixture"):
            self.assertNotIn(sensitive, self.stdout + self.stderr)

    def test_private_failure_messages_not_shared(self):
        for case, extra, expected in (
            ("input", ["--prompts", "private-absent.jsonl"], cf.EXIT_PREFLIGHT),
            ("parser", ["--threshold", "private-invalid"], cf.EXIT_PREFLIGHT),
            ("runtime", [], cf.EXIT_LLAMA),
            ("logits", ["--keep-logits", "--kl"], cf.EXIT_PREFLIGHT)
        ):
            self.log = "private-incomplete"
            self.assertEqual(self.invoke("--share-only", *extra, out=case), expected)
            self.assertEqual(json.loads(self.stdout)["exit_code"], expected)
            self.assertNotIn("private", self.stdout + self.stderr)
            self.assertNotIn(self.tmp, self.stdout + self.stderr)

    def test_nonfinite_threshold(self):
        for value in ("nan", "inf"):
            with self.assertRaises(SystemExit):
                self.invoke("--threshold", value)

    def test_conflicting_settings_stop_before_creating_outputs(self):
        for args in (("--threshold", "10", "--threshold=20"),
                     ("--prompts", str(self.prompts), "--prompts", str(self.source), "--fail-on-prompt-flags"),
                     ("--reference", "private-other.gguf"),
                     ("--seed=42", "--seed", "0")):
            with self.subTest(option=args[0]):
                with self.assertRaises(SystemExit) as stop:
                    self.invoke(*args)
                self.assertEqual(stop.exception.code, cf.EXIT_PREFLIGHT)
                self.assertFalse(self.out.exists())
                self.assertEqual(self.invoke("--share-only", *args), cf.EXIT_PREFLIGHT)
                self.calls.assert_not_called()
                self.assertFalse(self.out.exists())
                self.assertEqual(json.loads(self.stdout)["exit_code"], cf.EXIT_PREFLIGHT)
                self.assertNotIn("private", self.stdout + self.stderr)
                self.assertNotIn(self.tmp, self.stdout + self.stderr)

    def test_equal_settings_and_multiple_builds_remain_valid(self):
        second = self.gguf("other.gguf", kv=fixtures.model_kv(10), tensors=fixtures.model_tensors(10))
        self.assertEqual(self.invoke("--quantized", second, "--threshold=1.10", "--threshold", "1.1",
                                     "--prompts", str(self.prompts), "--prompts", str(self.prompts)), cf.EXIT_OK)
        report = json.loads((self.out / "report.json").read_bytes())
        self.assertEqual(len(report["builds"]), 2)
        self.assertEqual(report["settings"]["threshold"], 1.1)
        self.assertEqual(report["answers_count"], 3)

    def test_partial_or_invalid_perplexity_fails_closed(self):
        saved = self.log
        for i, invalid in enumerate((saved.replace("[1]", "[3]"), saved.replace("n_ctx=512", "n_ctx=256"),
                                     saved.replace("PPL = 11.5495", "PPL = inf"),
                                     saved.replace("PPL = 11.5495", "PPL = 0"),
                                     "Final estimate: PPL = 10 +/- 1", saved + saved)):
            self.log = invalid
            self.assertEqual(self.invoke(out="out%d" % i), cf.EXIT_LLAMA)

    def test_preserve_logits_on_collision(self):
        old = Path(self.tmp) / "reference_logits.bin"
        old.write_bytes(b"previous run")
        self.assertEqual(self.invoke("--kl", "--logits-dir", self.tmp), cf.EXIT_PREFLIGHT)
        self.assertEqual(old.read_bytes(), b"previous run")
        self.calls.assert_not_called()

    def test_input_modified_during_run(self):
        def change(*args):
            self.source.write_text("replaced input")
            return {"answer": "x", "reasoning": None, "prompt_tokens": 7, "completion_tokens": 1,
                    "finish_reason": "stop"}
        self.assertEqual(self.invoke("--prompts", str(self.prompts), chat=change), cf.EXIT_LLAMA)
        self.assertNotIn("answers_sha256", json.loads((self.out / "report.json").read_text()))

    def test_same_template_different_counts_or_wrong_override(self):
        rows = [{"answer": "x", "reasoning": None, "prompt_tokens": count, "completion_tokens": 1,
                 "finish_reason": "stop"} for count in (7, 8)]
        self.assertEqual(self.invoke("--prompts", str(self.prompts), chat=rows), cf.EXIT_LLAMA)
        self.assertFalse((self.out / "answers.jsonl").exists())
        self.assertEqual(self.invoke("--prompts", str(self.prompts), "--chat-template-file",
                                     str(self.source), out="override"), cf.EXIT_LLAMA)

    def test_prompt_budget_checked_before_run_and_against_actual_lengths(self):
        args = ["--prompts", str(self.prompts), "--prompt-ctx", "16", "--share-only"]
        self.assertEqual(self.invoke(*args, "--max-tokens", "16"), cf.EXIT_PREFLIGHT)
        self.calls.assert_not_called()
        self.assertEqual(self.invoke(*args, "--max-tokens", "10", out="too-small"), cf.EXIT_LLAMA)
        self.assertNotIn("builds", json.loads(self.stdout))
        self.assertEqual(self.invoke(*args, "--max-tokens", "9", out="fits"), cf.EXIT_OK)

    def test_prompt_only_policy_failure_is_visible_in_both_reports(self):
        first = {"answer": "private-answer", "reasoning": None, "prompt_tokens": 7,
                 "completion_tokens": 3, "finish_reason": "stop"}
        empty = dict(first, answer="", completion_tokens=0)
        for share in (True, False):
            for enforce in (True, False):
                args = ["--prompts", str(self.prompts)]
                if share:
                    args.append("--share-only")
                if enforce:
                    args.append("--fail-on-prompt-flags")
                code = self.invoke(*args, out=f"out-{share}-{enforce}", chat=[first, empty])
                self.assertEqual(code, cf.EXIT_FLAGGED if enforce else cf.EXIT_OK)
                path = self.out / ("summary.json" if share else "report.json")
                b, = json.loads(path.read_bytes())["builds"]
                self.assertFalse(b["flagged"])
                self.assertIs(b["gate_failed"], enforce)
                self.assertEqual(b["gates_failed"], ["prompt_flags"] if enforce else [])
                if share:
                    self.assertNotIn("private", self.stdout + self.stderr)

    def test_both_policy_failures_are_listed_without_labels(self):
        first = {"answer": "private", "reasoning": None, "prompt_tokens": 7,
                 "completion_tokens": 3, "finish_reason": "stop"}
        with patch.object(cf, "judge", return_value=(True, "private reason")):
            rc = self.invoke("--share-only", "--prompts", str(self.prompts), "--fail-on-prompt-flags",
                             chat=[first, dict(first, answer="", completion_tokens=0)])
        self.assertEqual(rc, cf.EXIT_FLAGGED)
        build, = json.loads(self.stdout)["builds"]
        self.assertTrue(build["flagged"] and build["gate_failed"])
        self.assertEqual(build["gates_failed"], ["perplexity_threshold", "prompt_flags"])
        self.assertNotIn("private", self.stdout + self.stderr)

    def test_missing_or_changed_tokenizer_normalization_stops_before_measurement(self):
        for n, field in enumerate(("remove_extra_whitespaces", "add_space_prefix", "add_eos_token")):
            kv = [("tokenizer.ggml." + field, 7, True)]
            self.q = self.gguf("changed.gguf", kv=fixtures.model_kv(15, extra=kv),
                               tensors=fixtures.model_tensors(12))
            self.assertEqual(self.invoke(out=f"bad{n}"), cf.EXIT_PREFLIGHT)
            self.calls.assert_not_called()
            self.assertIn(field, (self.out / "report.md").read_text())

    def test_same_build_and_missing_vocabulary_stop(self):
        self.assertEqual(self.invoke("--quantized", "again=" + self.q), cf.EXIT_PREFLIGHT)
        self.calls.assert_not_called()
        self.q = self.gguf("missing.gguf", kv=[item for item in fixtures.model_kv(15)
                                               if item[0] != "tokenizer.ggml.tokens"],
                           tensors=fixtures.model_tensors(12))
        self.assertEqual(self.invoke(out="again"), cf.EXIT_PREFLIGHT)
        self.calls.assert_not_called()


if __name__ == "__main__":
    unittest.main()
