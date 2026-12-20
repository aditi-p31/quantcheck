"""Offline text gates and single-model tests. All replies are synthetic."""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import xml.etree.ElementTree as ET

if __package__:
    from . import test_compare_fp16 as fixtures
else:
    import test_compare_fp16 as fixtures
import text_screen as screen


class TextScreenTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.tasks = [
            {"id": "secret-id", "prompt": "secret-prompt", "system": "secret-system",
             "checks": {"exact": "secret-answer"}},
            {"id": "two", "prompt": "second", "checks": {"json_equals": [1]}}]
        self.suite = self.lines("tasks", self.tasks)
        self.rows = [dict(id=t["id"], system=t.get("system"), prompt=t["prompt"],
                          answer=v, finish_reason="stop")
                     for t, v in zip(self.tasks, ("secret-answer", "[true]"))]
        self.answers = self.lines("responses", self.rows)
        self.saved = self.root / "run.json"

    def lines(self, name, rows):
        path = self.root / name
        path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        return path

    def cli(self, *args, code=0):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            actual = screen.main(["--tasks", str(self.suite), *map(str, args)])
        report = out.getvalue()
        self.assertEqual(code, actual, report)
        self.assertNotIn("secret-", report + err.getvalue())
        self.assertNotIn(str(self.root), report + err.getvalue())
        return json.loads(report)

    def save(self):
        return self.cli("--answers", self.answers, "--save", self.saved)

    def test_strict_route_holds_padded_reply_on_import_and_replay(self):
        self.tasks[0]["checks"] = {"raw_one_of": ["secret-answer", "secret-alias"]}
        self.lines("tasks", self.tasks)
        self.rows[1]["answer"] = "[1]"
        self.lines("responses", self.rows)
        self.assertEqual(self.save()["passed"], 2)
        gate = ["--baseline", self.saved, "--fail-on-regression"]
        self.rows[0]["answer"] = "secret-alias"
        self.lines("responses", self.rows)
        self.assertEqual(self.cli("--answers", self.answers, *gate)["passed"], 2)
        self.rows[0]["answer"] += "\n"
        self.lines("responses", self.rows)
        saved, xml = self.root / "candidate.json", self.root / "report.xml"
        report = self.cli("--answers", self.answers, "--save", saved, "--junit", xml, *gate, code=1)
        self.assertEqual(report["failure_counts"], {"raw_one_of": 1})
        self.assertEqual(report["gates_failed"], ["new_failure"])
        self.assertEqual(report, self.cli("--replay", saved, *gate, code=1))
        self.assertNotIn(b"secret-", xml.read_bytes())
        self.assertEqual(ET.parse(xml).find("./testcase/failure").text, "raw_one_of")

    def test_replay_regrades_private_payload(self):
        report = self.save()
        self.assertEqual(report["failure_counts"], {"json_equals": 1})
        self.assertEqual(report["status"], "measured")
        self.assertEqual(self.cli("--replay", self.saved), report)
        if os.name == "posix":
            self.assertEqual(self.saved.stat().st_mode & 0o777, 0o600)

    def test_zero_pass_baseline_cannot_clear_a_regression_gate(self):
        self.rows[0]["answer"] = "wrong"
        self.lines("responses", self.rows)
        self.assertEqual(self.save()["passed"], 0)
        xml = self.root / "result.xml"
        with patch.object(screen, "live") as live:
            for candidate in (("--replay", self.saved), ("--answers", self.answers),
                              ("--model", self.root / "candidate.gguf")):
                result = self.cli(*candidate, "--baseline", self.saved, "--fail-on-regression",
                                  "--junit", xml, code=2)
                self.assertEqual(result["reason"], "no_passing_baseline_tasks")
            self.assertFalse(xml.exists())
            live.assert_not_called()

    def test_zero_pass_baseline_can_be_measured_against_a_floor(self):
        self.rows[0]["answer"] = "wrong"
        self.lines("responses", self.rows)
        self.save()
        args = ("--answers", self.answers, "--baseline", self.saved)
        self.assertEqual(self.cli(*args)["status"], "measured")
        self.assertEqual(self.cli(*args, "--min-passed", 1, code=1)["gates_failed"],
                         ["below_minimum"])
        self.rows[0]["answer"] = "secret-answer"
        self.lines("responses", self.rows)
        self.assertEqual(self.cli(*args, "--min-passed", 1)["recovered"], 1)
        self.cli(*args, "--min-passed", 1, "--fail-on-regression", code=2)

    def test_equal_total_regresses(self):
        self.save()
        self.rows[0]["answer"] = "miss"
        self.rows[1]["answer"] = "[1]"
        path = self.lines("new", reversed(self.rows))
        xml = self.root / "audit.xml"
        r = self.cli("--answers", path, "--baseline", self.saved, "--fail-on-regression",
                     "--junit", xml, "--min-passed", 1, code=1)
        self.assertEqual(r["baseline_passed"], r["passed"])
        self.assertEqual([r[k] for k in ("newly_failed", "recovered", "failed_both")], [1, 1, 0])
        self.assertEqual(r["gates_failed"], ["new_failure"])
        self.assertEqual(ET.parse(xml).getroot().attrib["failures"], "1")
        self.assertNotIn("secret-", xml.read_text())

    def test_no_baseline_for_regression(self):
        self.cli("--answers", self.answers, "--fail-on-regression", code=2)

    def test_preexisting_failure_is_not_a_regression(self):
        self.save()
        r = self.cli("--answers", self.answers, "--baseline", self.saved, "--fail-on-regression")
        self.assertEqual(r["failed_both"], 1)
        self.assertEqual(r["newly_failed"], 0)

    def test_absolute_gate_and_junit(self):
        path = self.root / "result.xml"
        r = self.cli("--answers", self.answers, "--min-passed", 2, "--junit", path, code=1)
        self.assertEqual(r["gates_failed"], ["below_minimum"])
        self.assertEqual(ET.parse(path).getroot().attrib["failures"], "1")
        for n in (-1, 3):
            self.cli("--answers", self.answers, "--min-passed", n, code=2)

    def test_locked_outputs(self):
        self.save()
        full = self.saved.read_bytes()
        self.cli("--answers", self.answers, "--save", self.saved, code=2)
        self.assertEqual(full, self.saved.read_bytes())
        fresh = self.root / "collision"
        self.cli("--answers", self.answers, "--junit", fresh, "--save", fresh, code=2)
        self.assertFalse(fresh.exists())

    def test_partial_duplicate_and_unmatched(self):
        for rows in ([], self.rows[1:], self.rows * 2, self.rows + [dict(self.rows[0], id="extra")]):
            self.cli("--answers", self.lines("bad", rows), "--save", self.saved, code=2)
            self.assertFalse(self.saved.exists())

    def test_stale_or_malformed_answers(self):
        for key, value in (("prompt", "new"), ("system", "new"), ("answer", 0),
                           ("refusal", "secret-message"), ("finish_reason", "error"),
                           ("error", {"secret-field": 1}), ("tool_calls", ["call"])):
            with self.subTest(key=key):
                bad = [dict(self.rows[0], **{key: value}), self.rows[1]]
                self.cli("--answers", self.lines("bad", bad), code=2)

    def test_answer_with_contradictory_optional_metadata_cannot_pass(self):
        for bad in ({"role": "user"}, {"function_call": {"name": "secret-function"}},
                    {"completion_tokens": 0}, {"prompt_tokens": 0}, {"completion_tokens": True},
                    {"usage": {"completion_tokens": 0}}, {"usage": {"total_tokens": -1}},
                    {"usage": {"prompt_tokens": 5, "total_tokens": 5}},
                    {"usage": {"completion_tokens": 1}, "completion_tokens": 2},
                    {"usage": {"prompt_tokens": 8, "completion_tokens": 2, "total_tokens": 12}}):
            with self.subTest(fields=list(bad)):
                path = self.lines("bad", [dict(self.rows[0], **bad), self.rows[1]])
                self.cli("--answers", path, "--min-passed", 1, "--save", self.saved, code=2)
                self.assertFalse(self.saved.exists())

    def test_service_details_can_overlap_but_must_fit_their_parent(self):
        for fields in ({"usage": {"total_tokens": 5, "prompt_tokens_details": {"cached_tokens": 5}}},
                       {"usage": {"total_tokens": 4, "prompt_tokens_details": {"cached_tokens": 2},
                                  "completion_tokens_details": {"reasoning_tokens": 3}}},
                       {"usage": {"prompt_tokens_details": {"cached_tokens": 3}},
                        "prompt_tokens_details": {"cached_tokens": 2}},
                       {"completion_tokens_details": {"audio_tokens": False}},
                       {"completion_tokens_details": {"rejected_prediction_tokens": 1.5}},
                       {"prompt_tokens_details": {"cached_tokens": -1}},
                       {"prompt_tokens_details": []}):
            path = self.lines("bad", [dict(self.rows[0], **fields), self.rows[1]])
            self.assertEqual(self.cli("--answers", path, code=2)["reason"], "invalid_usage")
        usage = {"prompt_tokens_details": {"cached_tokens": 2, "audio_tokens": None},
                 "completion_tokens_details": {"reasoning_tokens": 2, "accepted_prediction_tokens": 2},
                 "total_tokens": 4}
        self.cli("--answers", self.lines("good", [dict(self.rows[0], usage=usage), self.rows[1]]))

    def test_partial_service_evidence_cannot_be_selected(self):
        for extra in ({"delta": {}}, {"object": "chat.completion.chunk"}, {"status": 503},
                      {"status": "in_progress"}, {"status": "canceled"}, {"status": False}):
            path = self.lines("bad", [dict(self.rows[0], **extra), self.rows[1]])
            self.assertEqual(self.cli("--answers", path, code=2)["reason"], "incomplete_response")
        for status in (None, 200, "200", "OK", "succeeded", "success", "completed"):
            rows = [dict(r, status=status, delta=None, usage={"prompt_tokens_details": None}) for r in self.rows]
            self.cli("--answers", self.lines("good", rows))

    def test_replay_and_baseline_recheck_usage_even_with_recomputed_checksum(self):
        first = dict(self.rows[0], role="assistant", usage={"prompt_tokens": 5,
                     "completion_tokens": 3, "total_tokens": 8})
        self.cli("--answers", self.lines("good", [first, self.rows[1]]), "--save", self.saved)
        self.cli("--replay", self.saved)
        original = self.saved.read_bytes()
        for update in ({"role": "user"}, {"completion_tokens": 0}, {"total_tokens": 5},
                       {"refusal": "secret-refusal"}):
            payload = json.loads(original)
            payload.pop("sha256")
            payload["rows"][0].update(update)
            payload["sha256"] = screen.sha(screen.canonical(payload))
            self.saved.write_bytes(screen.canonical(payload))
            self.cli("--replay", self.saved, code=2)
            self.cli("--answers", self.answers, "--baseline", self.saved, "--fail-on-regression", code=2)
        payload = json.loads(original)
        payload.pop("sha256")
        payload["schema"] = "quantcheck.text.v1"
        payload["sha256"] = screen.sha(screen.canonical(payload))
        self.saved.write_bytes(screen.canonical(payload))
        self.cli("--replay", self.saved, code=2)

    @unittest.skipUnless(os.name == "posix", "requires symbolic links")
    def test_private_path_in_symlink_loop_is_not_printed(self):
        link = self.root / "secret-path"
        link.symlink_to(link.name)
        for arg in ("--save", "--junit"):
            with self.subTest(output=arg):
                r = self.cli("--answers", self.answers, arg, link, code=2)
                self.assertEqual(r["status"], "invalid")

    def test_archived_b10434_exports_with_completion_counts_only(self):
        path = Path(fixtures.EXAMPLE_DIR) / "llama3.2-1b-instruct" / "answers.jsonl"
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        self.suite = self.lines("archived", [
            {"id": row["id"], "prompt": row["prompt"], "system": row["system"], "checks": {"max_words": 5000}}
            for row in rows if row["build"] == "fp16"])
        for label in ("fp16", "q2_K", "q4_K_M"):
            with self.subTest(build=label):
                saved = self.root / label
                report = self.cli("--answers", path, "--build", label, "--save", saved)
                self.assertEqual(report["tasks"], 12)
                self.assertEqual(self.cli("--replay", saved), report)

    def test_duplicate_json_field(self):
        self.answers.write_text('{"id":"x","id":"y"}\n')
        self.assertEqual(self.cli("--answers", self.answers, code=2)["reason"], "duplicate_key")

    def test_empty_and_cutoff_are_failures(self):
        self.rows[0]["finish_reason"] = "length"
        self.rows[1]["answer"] = ""
        r = self.cli("--answers", self.lines("r", self.rows))
        self.assertEqual(r["passed"], 0)
        self.assertEqual(r["failure_counts"], {"empty_answer": 1, "truncated": 1})

    def test_explicitly_select_export_build(self):
        path = self.lines("multi", [dict(r, build=label) for label in ("fp16", "new") for r in self.rows])
        self.cli("--answers", path, code=2)
        self.cli("--answers", path, "--build", "missing", code=2)
        self.assertEqual(self.cli("--answers", path, "--build", "new")["passed"], 1)

    def test_no_self_comparison_of_the_same_export_build(self):
        rows = [dict(r, build=label) for label in ("secret-old", "secret-new") for r in self.rows]
        path = self.lines("multi", rows)
        copied = self.root / "copy"
        copied.write_bytes(path.read_bytes())
        base = ("--answers", path, "--build", "secret-old")
        self.cli(*base, "--save", self.saved)
        gate = ("--baseline", self.saved, "--fail-on-regression")
        xml, out = self.root / "bad.xml", self.root / "bad.json"
        for source in (base, ("--answers", copied, "--build", "secret-old"), ("--replay", self.saved)):
            r = self.cli(*source, *gate, "--junit", xml, "--save", out, code=2)
            self.assertEqual(r["reason"], "same_export_build")
            self.assertFalse(xml.exists() or out.exists())
            self.assertEqual(self.cli(*source, "--baseline", self.saved)["status"], "measured")
        # Different labels may tie. A new export may also reuse a label.
        self.assertEqual(self.cli("--answers", path, "--build", "secret-new", *gate)["newly_failed"], 0)
        rows[0]["answer"] = "changed"
        changed = self.lines("other", rows)
        result = self.cli("--answers", changed, "--build", "secret-old", *gate, code=1)
        self.assertEqual(result["gates_failed"], ["new_failure"])

    def test_exact_file_and_build_pins_on_import_and_replay(self):
        label = "secret-test"
        rows = [dict(r, build=b, model="secret-model") for b in ("old", label) for r in self.rows]
        path = self.lines("multi", rows)
        raw = b"\xef\xbb\xbf" + b"\r\n".join(path.read_bytes().splitlines()) + b"\r\n"
        path.write_bytes(raw)
        digest = screen.sha(raw)
        pins = ("--expect-build", label, "--expect-answers-sha256", digest,
                "--expect-model", "secret-model")
        fresh, replay = ("--answers", path, "--build", label), ("--replay", self.saved)
        xml = self.root / "valid.xml"
        report = self.cli(*fresh, *pins, "--save", self.saved, "--junit", xml)
        self.assertEqual(report, self.cli(*replay, *pins))
        for flag in ("build_label_checked", "answers_digest_checked", "reported_model_checked"):
            self.assertTrue(report[flag])
            self.assertNotIn(flag, self.cli(*replay))
        private = self.saved.read_text()
        self.assertNotIn(label, private)
        for token in (digest, screen.sha(label.encode()), screen.sha(b"secret-model")):
            self.assertIn(token, private)
            self.assertNotIn(token, json.dumps(report) + xml.read_text())
        self.assertNotIn("secret-", xml.read_text())
        bad_xml, bad_save = self.root / "bad.xml", self.root / "bad.json"
        for source in (fresh, replay):
            for option, value, reason in (
                    ("--expect-build", label.upper(), "unexpected_build_label"),
                    ("--expect-build", " ", "invalid_service_label"),
                    ("--expect-answers-sha256", "a" * 64, "unexpected_answers_sha256"),
                    ("--expect-answers-sha256", digest[:-1], "invalid_expected_answers_sha256"),
                    ("--expect-answers-sha256", "A" * 64, "invalid_expected_answers_sha256")):
                r = self.cli(*source, option, value, "--save", bad_save, "--junit", bad_xml, code=2)
                self.assertEqual(r["reason"], reason)
                self.assertFalse(bad_xml.exists() or bad_save.exists())
        # Modify only an unselected build. Replay checks the original record.
        path.write_bytes(raw.replace(b'"old"', b'"another"', 1))
        self.assertEqual(self.cli(*fresh, *pins, code=2)["reason"], "unexpected_answers_sha256")
        self.assertEqual(report, self.cli(*replay, *pins))

    def test_unlabelled_export_cannot_meet_a_build_pin(self):
        self.save()
        for source in (("--answers", self.answers), ("--replay", self.saved)):
            result = self.cli(*source, "--expect-build", "secret-candidate", code=2)
            self.assertEqual(result["reason"], "unexpected_build_label")
            result = self.cli(*source, "--expect-answers-sha256", screen.sha(self.answers.read_bytes()))
            self.assertTrue(result["answers_digest_checked"])

    def test_exact_file_pin_preserves_legacy_line_endings(self):
        lines = self.answers.read_bytes().splitlines()
        for separator in (b"\r", b"\r\n", b"\n"):
            raw = separator.join(lines)
            self.answers.write_bytes(raw)
            result = self.cli("--answers", self.answers, "--expect-answers-sha256", screen.sha(raw))
            self.assertTrue(result["answers_digest_checked"])

    def test_conflicting_policy_options_cannot_override_shared_job(self):
        for flag, a, b in (("--min-passed", "2", "1"), ("--expect-build", "secret-a", "secret-b"),
                           ("--expect-model", "secret-a", "secret-b"), ("--build", "secret-a", "secret-b"),
                           ("--expect-answers-sha256", "0" * 64, "1" * 64),
                           ("--baseline", "secret-base", "another"), ("--tasks", "alt", "other")):
            for first, second in ((a, b), (b, a)):
                r = self.cli("--answers", self.answers, flag, first, flag + "=" + second,
                             "--save", self.saved, code=2)
                self.assertEqual(r["reason"], "conflicting_policy_options")
                self.assertFalse(self.saved.exists())
        ok = self.cli("--answers", self.answers, "--min-passed=1", "--min-passed", "1")
        self.assertEqual(ok["status"], "within_limits")

    def test_missing_or_invalid_private_export_identity(self):
        self.save()
        original = json.loads(self.saved.read_bytes())
        for field in ("answers_sha256", "build_sha256"):
            for missing in (True, False):
                payload = dict(original, source=original["source"].copy())
                payload.pop("sha256")
                if missing:
                    payload["source"].pop(field)
                else:
                    payload["source"][field] = "secret-bad"
                payload["sha256"] = screen.sha(screen.canonical(payload))
                self.saved.write_bytes(screen.canonical(payload))
                for source in (("--replay", self.saved), ("--answers", self.answers, "--baseline", self.saved)):
                    report = self.cli(*source, code=2)
                    self.assertEqual(report["reason"], "unsupported_record_reimport_or_rerun" if missing
                                     else "invalid_source")

    def test_mixed_service_rows_cannot_clear_a_release(self):
        # Both answers pass, but one came from the wrong deployment.
        self.rows[1]["answer"] = "[1]"
        incumbent = [dict(r, model="secret-baseline", system_fingerprint="secret-a") for r in self.rows]
        self.cli("--answers", self.lines("base", incumbent), "--save", self.saved)
        candidate = [dict(r, model="secret-candidate", system_fingerprint="secret-b") for r in self.rows]
        xml, out = self.root / "gate.xml", self.root / "candidate.json"
        flags = ("--min-passed", 2, "--fail-on-regression", "--baseline", self.saved,
                 "--junit", xml, "--save", out)
        for field in ("model", "system_fingerprint"):
            for value in (incumbent[0][field], None, ""):
                row = candidate[0].copy()
                if value == "":
                    del row[field]
                else:
                    row[field] = value
                for pair in ([row, candidate[1]], [candidate[1], row]):
                    with self.subTest(field=field, value=value, first=pair[0]["id"]):
                        report = self.cli("--answers", self.lines("pair", pair), *flags, code=2)
                        self.assertEqual(report, {"status": "invalid", "reason": "mixed_service_identity"})
                        self.assertFalse(xml.exists())
                        self.assertFalse(out.exists())
        valid = self.cli("--answers", self.lines("pair", candidate), *flags,
                         "--expect-model", "secret-candidate")
        self.assertEqual(valid["status"], "within_limits")
        self.assertTrue(valid["reported_model_checked"])
        self.assertNotIn("secret-", xml.read_text())

    def test_expected_model_on_selected_build_and_replay(self):
        path = self.lines("multi", [dict(r, build=b, model="secret-" + b, system_fingerprint="secret-fp-" + b)
                                    for r in self.rows for b in ("prod", "test")])
        fresh = ("--answers", path, "--build", "test")
        good = ("--expect-model", "secret-test")
        original = self.cli(*fresh, *good, "--save", self.saved)
        saved = self.saved.read_text()
        self.assertNotIn("secret-test", saved)
        self.assertNotIn("secret-fp-test", saved)
        self.assertIn(screen.sha(b"secret-test"), saved)
        self.assertIn(screen.sha(b"secret-fp-test"), saved)
        replay = ("--replay", self.saved)
        self.assertEqual(self.cli(*replay, *good), original)
        for args in (fresh, replay):
            out = self.root / "bad.json"
            for label in ("secret-prod", "SECRET-test"):
                report = self.cli(*args, "--expect-model", label, "--save", out, code=2)
                self.assertEqual(report["reason"], "unexpected_reported_model")
                self.assertFalse(out.exists())

    def test_unavailable_service_model_cannot_meet_a_pin(self):
        rows = [dict(self.rows[0], system_fingerprint=None, model=None), self.rows[1]]
        args = ("--answers", self.lines("unlabelled", rows))
        self.cli(*args, "--save", self.saved)
        for source in (args, ("--replay", self.saved)):
            r = self.cli(*source, "--expect-model", "secret-test", code=2)
            self.assertEqual(r["reason"], "unexpected_reported_model")

    def test_invalid_service_label_fails_closed(self):
        for field in ("model", "system_fingerprint"):
            for label in ("", " secret-model", "x\n", 3, False, [], {}):
                with self.subTest(field=field, label=label):
                    rows = [dict(r, **{field: label}) for r in self.rows]
                    r = self.cli("--answers", self.lines("bad", rows), code=2)
                    self.assertEqual(r["reason"], "invalid_service_label")
        self.cli("--answers", self.answers, "--expect-model", " ", code=2)

    def test_service_record_requires_current_scheme_and_valid_digests(self):
        self.save()
        original = json.loads(self.saved.read_bytes())
        self.assertEqual(original["schema"], "quantcheck.text.record.v4")
        for key in ("legacy", "preview", "reported_model_sha256", "reported_system_fingerprint_sha256"):
            payload = dict(original, source=original["source"].copy())
            payload.pop("sha256")
            if key == "legacy":
                payload.update(schema="quantcheck.text.record.v2", source={"type": "imported"})
            elif key == "preview":
                payload.update(schema="quantcheck.text.record.v3")
            else:
                payload["source"][key] = "secret-invalid"
            payload["sha256"] = screen.sha(screen.canonical(payload))
            self.saved.write_bytes(screen.canonical(payload))
            for args in (("--replay", self.saved), ("--answers", self.answers, "--baseline", self.saved)):
                r = self.cli(*args, code=2)
                self.assertEqual(r["reason"], "unsupported_record_reimport_or_rerun" if key in ("legacy", "preview")
                                 else "invalid_source")

    def test_service_label_expectation_does_not_apply_to_gguf(self):
        model, server = self.live_fixture()
        pins = (("--expect-model", "secret-test"), ("--expect-build", "secret-build"),
                ("--expect-answers-sha256", "0" * 64))
        with patch.object(screen.llama, "LlamaServer", return_value=server), \
                patch.object(screen.llama, "find_binary", return_value=sys.executable):
            for pin in pins:
                self.cli("--model", model, *pin, code=2)
            server.start.assert_not_called()
            self.cli("--model", model, "--save", self.saved)
        self.assertEqual(json.loads(self.saved.read_bytes())["schema"], "quantcheck.text.record.v2")
        self.cli("--replay", self.saved)
        for pin in pins:
            self.cli("--replay", self.saved, *pin, code=2)

    def test_edited_answers_and_changed_suite(self):
        self.save()
        obj = json.loads(self.saved.read_bytes())
        obj["rows"][1]["answer"] = "[1]"
        self.saved.write_text(json.dumps(obj))
        self.cli("--replay", self.saved, code=2)
        self.cli("--answers", self.answers, "--baseline", self.saved, code=2)
        backup = self.root / "backup"
        self.cli("--answers", self.answers, "--save", backup)
        self.tasks[1]["checks"] = {"exact": "changed"}
        self.lines("tasks", self.tasks)
        self.cli("--replay", backup, code=2)

    def test_rule_implementation_changed(self):
        self.save()
        with patch.object(screen, "grading_hash", return_value="0" * 64):
            self.cli("--replay", self.saved, code=2)

    def test_isolated_python_import_and_replay(self):
        self.save()
        path = Path(fixtures.ROOT) / "harness" / "text_screen.py"
        output = subprocess.check_output([sys.executable, "-I", "-B", str(path), "--tasks", str(self.suite),
                                          "--replay", str(self.saved)], cwd=self.root)
        self.assertEqual(json.loads(output)["passed"], 1)

    def test_offline_demo(self):
        path = Path(fixtures.ROOT) / "examples/text/demo.py"
        report = json.loads(subprocess.check_output([sys.executable, "-B", str(path)], cwd=self.root))
        self.assertEqual((report["gate_exit"], report["newly_failed"], report["recovered"]), (1, 1, 1))

    def live_fixture(self):
        model = self.root / "candidate.gguf"
        fixtures.write_gguf(model, fixtures.model_kv(10), fixtures.model_tensors(10))
        server = Mock()
        server.served_template.return_value = fixtures.TEMPLATE
        server.chat.return_value = dict(answer="secret-answer", finish_reason="stop", prompt_tokens=42, completion_tokens=3)
        return model, server

    def test_live_before_and_after(self):
        model, server = self.live_fixture()
        with patch.object(screen.llama, "LlamaServer", return_value=server), \
                patch.object(screen.llama, "find_binary", return_value=sys.executable):
            self.cli("--model", model, "--save", self.saved)
            self.assertEqual(server.chat.call_count, 2)
            server.stop.assert_called_once()
            r = self.cli("--model", model, "--baseline", self.saved)
            self.assertTrue(r["same_model"])
            self.cli("--model", model, "--baseline", self.saved, "--max-tokens", 64, code=2)
            self.cli("--answers", self.answers, "--baseline", self.saved, code=2)
            self.assertEqual(server.chat.call_count, 4)

    def test_live_replay_checks_prompt_lengths_and_context_budget(self):
        model, server = self.live_fixture()
        with patch.object(screen.llama, "LlamaServer", return_value=server), \
                patch.object(screen.llama, "find_binary", return_value=sys.executable):
            original = self.cli("--model", model, "--save", self.saved)
        self.assertEqual(self.cli("--replay", self.saved), original)
        raw = self.saved.read_bytes()
        for value in (43, 4096):
            payload = json.loads(raw)
            payload.pop("sha256")
            payload["rows"][0]["prompt_tokens"] = value
            if value == 4096:
                payload["source"]["prompt_lengths_sha256"] = screen.sha(screen.canonical([4096, 42]))
            payload["sha256"] = screen.sha(screen.canonical(payload))
            self.saved.write_bytes(screen.canonical(payload))
            self.cli("--replay", self.saved, code=2)

    def test_interrupted_live_run_is_not_a_score(self):
        model, server = self.live_fixture()
        server.chat.side_effect = screen.llama.LlamaError("secret-message")
        with patch.object(screen.llama, "LlamaServer", return_value=server), \
                patch.object(screen.llama, "find_binary", return_value=sys.executable):
            self.cli("--model", model, "--save", self.saved, code=3)
            server.stop.assert_called_once()
            self.assertFalse(self.saved.exists())

    def test_mismatched_template_and_context(self):
        model, server = self.live_fixture()
        with patch.object(screen.llama, "LlamaServer", return_value=server), \
                patch.object(screen.llama, "find_binary", return_value=sys.executable):
            server.served_template.return_value = "unexpected_template"
            self.cli("--model", model, code=2)
            server.chat.assert_not_called()
            server.served_template.return_value = fixtures.TEMPLATE
            server.chat.return_value.update(prompt_tokens=4096)
            self.cli("--model", model, code=2)

    def test_terminal_lf_from_gguf_and_exact_served_template_pin(self):
        model, server = self.live_fixture()
        template = fixtures.TEMPLATE
        fixtures.write_gguf(model, fixtures.model_kv(10, template=template + "\n"),
                            fixtures.model_tensors(10))
        with patch.object(screen.llama, "LlamaServer", return_value=server), \
                patch.object(screen.llama, "find_binary", return_value=sys.executable):
            self.cli("--model", model, "--save", self.saved)
            record = json.loads(self.saved.read_text())
            self.assertEqual(record["source"]["template_sha256"], screen.llama.sha256_text(template))
            self.cli("--model", model, "--baseline", self.saved)
            server.chat.reset_mock()
            server.served_template.return_value = template + "\n"
            self.cli("--model", model, "--baseline", self.saved, code=2)
            for embedded in (template + " ", template + "\n\n", template + "\r\n", " " + template):
                fixtures.write_gguf(model, fixtures.model_kv(10, template=embedded),
                                    fixtures.model_tensors(10))
                server.served_template.return_value = template
                self.cli("--model", model, code=2)
            server.chat.assert_not_called()

    def test_changed_model(self):
        model, server = self.live_fixture()
        def answer(*args):
            model.write_bytes(b"modified")
            return server.chat.return_value
        server.chat.side_effect = answer
        with patch.object(screen.llama, "LlamaServer", return_value=server), \
                patch.object(screen.llama, "find_binary", return_value=sys.executable):
            self.cli("--model", model, code=2)

    def test_end_to_end_private_server(self):
        model, _ = self.live_fixture()
        script = self.root / "llama-server"
        script.write_text(fixtures.FAKE_SERVER)
        script.chmod(0o700)
        self.lines("map.json", [{"template": fixtures.TEMPLATE, "answers": {model.name: {
            "secret-prompt": ["secret-answer", "stop"], "second": ["[1]", "stop"]}}}])
        report = self.cli("--model", model, "--llama-bin", self.root, "--min-passed", 2)
        self.assertEqual(report["passed"], 2)

    def test_contradictory_truncation_markers(self):
        for changes in ({"features": {"hit_cap": True}}, {"truncated": True},
                        {"input_truncated": True}, {"truncated": False, "finish_reason": "length"}):
            with self.subTest(changes=changes):
                bad = self.lines("cut", [dict(self.rows[0], **changes), self.rows[1]])
                self.cli("--answers", bad, code=2)

    def test_changed_tokenizer_or_prompt_count(self):
        model, server = self.live_fixture()
        with patch.object(screen.llama, "LlamaServer", return_value=server), \
                patch.object(screen.llama, "find_binary", return_value=sys.executable):
            self.cli("--model", model, "--save", self.saved)
            server.chat.return_value.update(prompt_tokens=43)
            self.cli("--model", model, "--baseline", self.saved, code=2)
            fixtures.write_gguf(model, fixtures.model_kv(10, bos=99), fixtures.model_tensors(10))
            server.chat.return_value.update(prompt_tokens=42)
            self.cli("--model", model, "--baseline", self.saved, code=2)
            self.assertEqual(server.chat.call_count, 4)
