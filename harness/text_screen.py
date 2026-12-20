#!/usr/bin/env python3
"""Test text tasks on one GGUF or saved answers. No downloads or generated-code execution."""
import argparse
from collections import Counter
from contextlib import redirect_stdout, redirect_stderr
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import xml.etree.ElementTree as ET

# Match compare_fp16 when Python is invoked in isolated mode (-I).
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import compare_fp16 as llama  # noqa: E402
import gguf_meta  # noqa: E402
import text_checks  # noqa: E402

SCHEMA = "quantcheck.text.v1"
# Earlier imports discarded completion evidence before validating it.
# A saved answer alone cannot establish that the service finished the job.
RECORD_SCHEMAS = {"llama.cpp": "quantcheck.text.record.v2",
                  "imported": "quantcheck.text.record.v4"}
SERVICE_LABELS = {"model": "reported_model_sha256",
                  "system_fingerprint": "reported_system_fingerprint_sha256"}
SAME_INPUTS = ("server_sha256", "template_sha256", "tokenizer_sha256", "decode")
LIVE_DIGESTS = ("model_sha256", "server_sha256", "template_sha256",
                "tokenizer_sha256", "prompt_lengths_sha256")
DEFAULTS = dict(temperature=0.0, top_k=1, seed=42, max_tokens=128, ctx=4096)


class Invalid(ValueError):
    pass


def require(ok, code):
    if not ok:
        raise Invalid(code)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, allow_nan=False, ensure_ascii=False,
                      separators=(",", ":")).encode("utf-8")


def unique(pairs):
    out = dict(pairs)
    require(len(out) == len(pairs), "duplicate_key")
    return out


def bad_constant(_):
    raise Invalid("nonfinite_json")


def parse(text):
    value = json.loads(text, object_pairs_hook=unique, parse_constant=bad_constant)
    require(type(value) is dict, "expected_object")
    return value


def write_once(path, data):
    # Publish only a complete file. A concurrent writer cannot be overwritten.
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        pending = Path(tmp) / "record"
        with pending.open("xb") as f:
            os.chmod(pending, 0o600)
            f.write(data)
        os.link(pending, path)


def grading_hash():
    return sha(Path(text_checks.__file__).read_bytes())


def validate_row(row, task, decode=None):
    require(row["id"] == task["id"], "wrong_task")
    require(isinstance(row["answer"], str), "invalid_answer")
    row["answer"].encode("utf-8")
    require(row["finish_reason"] in ("stop", "length", "max_tokens"), "invalid_finish")
    require(llama.assistant_text_only(row), "unexpected_response")
    result = {k: row[k] for k in ("id", "answer", "finish_reason")}
    # Older compare_fp16 exports include only completion_tokens. Plain service
    # exports need no token counts. Validate every count that was supplied.
    has_output = bool(row["answer"] or row.get("reasoning") or row.get("reasoning_content"))
    try:
        result.update(llama.checked_usage(row, has_output))
    except llama.LlamaError:
        raise Invalid("invalid_usage") from None
    if decode is not None:
        n, m = result.get("prompt_tokens"), result.get("completion_tokens")
        require(llama.fits_context(n, decode), "insufficient_context")
        require(m is not None and m <= decode["max_tokens"], "invalid_usage")
    return result


def label_hash(label):
    """Hash the exact UTF-8 label. A label is a service claim, not a file digest."""
    require(type(label) is str and label.isprintable() and label.strip() == label and label,
            "invalid_service_label")
    return sha(label.encode("utf-8"))


def looks_like_chat_choice(choice):
    if not isinstance(choice, dict):
        return False
    message = choice.get("message")
    return (isinstance(choice.get("delta"), dict)
            or (isinstance(message, dict) and ("role" in message or "content" in message)))


def check_native_finish(obj, finish):
    """Check an optional provider enum. A stop_reason can be a literal delimiter or token ID."""
    native = obj.get("native_finish_reason")
    if native is None:
        return
    reason = "inconsistent_native_finish"
    require(isinstance(native, str), reason)
    native = native.strip().lower()
    if finish == "stop":
        require(native in ("stop", "end_turn", "stop_sequence", "eos", "eos_token"), reason)
    else:
        require(finish in ("length", "max_tokens")
                and native in ("length", "max_tokens", "max_output_tokens"), reason)


def check_chat_choice(row):
    """Check a retained chat completion before discarding its original choice."""
    if "choices" not in row:
        return
    choices = row["choices"]
    # Some task sets include multiple-choice options under the same field name.
    if row.get("object") != "chat.completion" and not (
            isinstance(choices, list) and any(looks_like_chat_choice(c) for c in choices)):
        return
    reason = "inconsistent_chat_choice"
    require(isinstance(choices, list) and len(choices) == 1 and isinstance(choices[0], dict), reason)
    choice = choices[0]
    message = choice.get("message")
    index = choice.get("index", 0)
    require(type(index) is int and index == 0 and isinstance(message, dict)
            and isinstance(message.get("content"), str) and message["content"] == row["answer"]
            and choice.get("finish_reason") == row["finish_reason"] and message.get("audio") is None, reason)
    for obj in (choice, message):
        check_native_finish(obj, row["finish_reason"])
        require(llama.assistant_text_only(obj) and llama.completion_metadata_ok(obj)
                and not (obj.get("truncated") and row["finish_reason"] == "stop"), reason)


def import_answers(path, tasks, build):
    """Ground each saved answer in the exact task input, even for reordered files."""
    rows = {}
    # Bind the entire export, including unselected builds and original line endings.
    # Hash the same bytes we parse, without reopening a possibly replaced file.
    export = hashlib.sha256()
    with path.open("rb") as stream:
        # Retain the old text reader's support for LF, CRLF and legacy CR.
        lines = (line for chunk in stream for line in chunk.splitlines(keepends=True))
        for index, line in enumerate(lines):
            export.update(line)
            row = parse(line.decode("utf-8" if index else "utf-8-sig"))
            if build is not None:
                require(type(row.get("build")) is str, "missing_build")
                if row["build"] != build:
                    continue
            else:
                require("build" not in row, "select_build")
            key = row["id"]
            require(type(key) is str and key not in rows, "invalid_or_duplicate_id")
            rows[key] = row
    require(set(rows) == {t["id"] for t in tasks}, "unmatched_answers")
    source = {"type": "imported", "answers_sha256": export.hexdigest(),
              "build_sha256": label_hash(build) if build is not None else None}
    for field, key in SERVICE_LABELS.items():
        labels = {label_hash(r[field]) if r.get(field) is not None else None
                  for r in rows.values()}
        require(len(labels) == 1, "mixed_service_identity")
        source[key] = labels.pop()
    ordered = []
    for task in tasks:
        row = rows[task["id"]]
        require(row["prompt"] == task["prompt"] and row.get("system") == task["system"],
                "input_mismatch")
        # A flattened export might contain a plausible answer copied from a
        # streaming chunk or a failed request. Check before reducing the row.
        require(llama.completion_metadata_ok(row), "incomplete_response")
        check_native_finish(row, row["finish_reason"])
        check_chat_choice(row)
        capped = row["finish_reason"] in ("length", "max_tokens")
        features = row.get("features", {})
        require(isinstance(features, dict)
                and row.get("truncated", capped) is capped
                and features.get("hit_cap", capped) is capped, "contradictory_truncation")
        ordered.append(validate_row(row, task))
    return source, ordered


def make_record(tasks_hash, source, rows):
    payload = {"schema": RECORD_SCHEMAS[source["type"]], "tasks_sha256": tasks_hash, "grader_sha256": grading_hash(),
               "source": source, "rows": rows}
    return dict(payload, sha256=sha(canonical(payload)))


def digest_field(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value) is not None


def read_record(path, tasks, tasks_hash):
    record = parse(path.read_text(encoding="utf-8"))
    checksum = record.pop("sha256")
    require(checksum == sha(canonical(record)), "damaged_record")
    require(set(record) == {"schema", "tasks_sha256", "grader_sha256", "source", "rows"}
            and record["tasks_sha256"] == tasks_hash
            and record["grader_sha256"] == grading_hash(), "different_suite_or_grader")
    source = record["source"]
    require(type(source) is dict and source.get("type") in RECORD_SCHEMAS, "invalid_source")
    require(record["schema"] == RECORD_SCHEMAS[source["type"]], "unsupported_record_reimport_or_rerun")
    if source["type"] == "llama.cpp":
        require(set(source) == {"type", "decode", *LIVE_DIGESTS}
                and all(digest_field(source[key]) for key in LIVE_DIGESTS)
                and type(source["decode"]) is dict and set(source["decode"]) == set(DEFAULTS),
                "invalid_source")
        decode = source["decode"]
        require(type(decode["max_tokens"]) is int and 0 < decode["max_tokens"] < DEFAULTS["ctx"]
                and canonical(decode) == canonical(dict(DEFAULTS, max_tokens=decode["max_tokens"])),
                "invalid_decoding")
    else:
        optional = {"build_sha256", *SERVICE_LABELS.values()}
        require({"build_sha256", "answers_sha256"} <= set(source),
                "unsupported_record_reimport_or_rerun")
        require(set(source) == {"type", "answers_sha256", *optional}
                and digest_field(source["answers_sha256"])
                and all(source[k] is None or digest_field(source[k]) for k in optional),
                "invalid_source")
    rows = record["rows"]
    require(type(rows) is list and len(rows) == len(tasks), "incomplete_record")
    for task, row in zip(tasks, rows):
        require(type(row) is dict and row == validate_row(row, task, source.get("decode")),
                "invalid_record_row")
    if source["type"] == "llama.cpp":
        require(source["prompt_lengths_sha256"] == sha(canonical([r["prompt_tokens"] for r in rows])),
                "wrong_prompt_lengths")
    return dict(record, sha256=checksum)


def grade_rows(tasks, record):
    return [text_checks.grade(t, r["answer"], r["finish_reason"])["failed"]
            for t, r in zip(tasks, record["rows"])]


def compare(tasks, record, baseline, minimum, block):
    failed = grade_rows(tasks, record)
    passed = sum(not reasons for reasons in failed)
    report = {"schema": SCHEMA, "source": record["source"]["type"], "tasks": len(tasks),
              "passed": passed, "failed": len(tasks) - passed,
              "failure_counts": dict(Counter(reason for reasons in failed for reason in reasons)),
              "minimum_passed": minimum, "fail_on_regression": block}
    flags, changed = [], set()
    if minimum is not None and passed < minimum:
        flags.append("below_minimum")
    if baseline is not None:
        a, b = baseline["source"], record["source"]
        require(a["type"] == b["type"], "incompatible_sources")
        if a["type"] == "llama.cpp":
            require(all(a[k] == b[k] for k in SAME_INPUTS + ("prompt_lengths_sha256",)),
                    "incompatible_live_inputs")
            report["same_model"] = a["model_sha256"] == b["model_sha256"]
        elif block and a["build_sha256"] is not None:
            # Different labels can tie. The same label can also be measured again.
            # Only an identical selected build from the very same export is reuse.
            require((a["answers_sha256"], a["build_sha256"]) !=
                    (b["answers_sha256"], b["build_sha256"]), "same_export_build")
        previous = grade_rows(tasks, baseline)
        changed = {i for i, (old, new) in enumerate(zip(previous, failed)) if not old and new}
        report.update(baseline_passed=sum(not x for x in previous),
                      newly_failed=len(changed),
                      recovered=sum(bool(old) and not new for old, new in zip(previous, failed)),
                      failed_both=sum(bool(old) and bool(new) for old, new in zip(previous, failed)))
        if changed and block:
            flags.append("new_failure")
    report["gates_failed"] = flags
    report["status"] = "flagged" if flags else ("within_limits" if minimum is not None or block else "measured")
    return report, failed, changed


def junit(report, failures, changed):
    # Machine-readable policy result, with no prompt, user IDs, answers or paths.
    suite = ET.Element("testsuite", name="quantcheck.text", tests=str(len(failures) + 1))
    count = skipped = 0
    for i, reasons in enumerate(failures):
        case = ET.SubElement(suite, "testcase", classname="text", name="task_%03d" % (i + 1))
        if reasons:
            message = ",".join(reasons)
            if i in changed and report["fail_on_regression"]:
                ET.SubElement(case, "failure", message="new_failure").text = message
                count += 1
            else:
                ET.SubElement(case, "skipped", message="observed_failure_outside_gate").text = message
                skipped += 1
    minimum = ET.SubElement(suite, "testcase", classname="text", name="minimum_passed")
    if report["minimum_passed"] is None:
        ET.SubElement(minimum, "skipped", message="no_minimum_configured")
        skipped += 1
    if "below_minimum" in report["gates_failed"]:
        ET.SubElement(minimum, "failure", message="below_minimum")
        count += 1
    suite.set("failures", str(count))
    suite.set("skipped", str(skipped))
    return ET.tostring(suite, encoding="utf-8", xml_declaration=True)


def live(args, tasks, baseline):
    binary = llama.find_binary("llama-server", args.llama_bin)
    require(binary, "missing_llama_server")
    model = str(args.model.resolve(strict=True))
    header = gguf_meta.read_header(model)
    template = gguf_meta.chat_template(header)
    require(header["kv"].get("split.count", 1) == 1 and bool(header["tensors"]), "expected_single_gguf")
    require(isinstance(template, str) and template.strip(), "missing_chat_template")
    decode = dict(DEFAULTS, max_tokens=args.max_tokens or DEFAULTS["max_tokens"])
    meta = gguf_meta.summarize(header)
    require(meta["n_vocab"] and meta["tokenizer_model"], "missing_tokenizer")
    tokenizer = {k: gguf_meta._jsonable(v) for k, v in header["kv"].items()
                 if k.startswith("tokenizer.")}
    source = dict(type="llama.cpp", model_sha256=llama.sha256_file(model),
                  tokenizer_sha256=sha(canonical(tokenizer)),
                  server_sha256=llama.sha256_file(binary),
                  decode=decode)
    if baseline is not None:
        old = baseline["source"]
        require(old["type"] == "llama.cpp" and all(old[k] == source[k] for k in SAME_INPUTS
                                                         if k != "template_sha256"),
                "incompatible_live_inputs")
    results, lengths = [], []
    with tempfile.TemporaryDirectory(prefix="quantcheck-text-") as tmp:
        srv = llama.LlamaServer(binary, model, os.path.join(tmp, "server.log"),
                                decode["ctx"], decode["seed"])
        try:
            srv.start()
            # llama.cpp b10434 can drop a single terminal LF in /props.
            # Keep the embedded bytes in tokenizer_sha256 and pin the exact
            # served string separately. Never strip significant whitespace.
            served = srv.served_template()
            require(isinstance(served, str) and bool(served.strip()) and
                    (served == template or (not served.endswith(("\r", "\n"))
                                             and template == served + "\n")),
                    "served_template_changed")
            source["template_sha256"] = llama.sha256_text(served)
            if baseline is not None:
                require(old["template_sha256"] == source["template_sha256"],
                        "incompatible_live_inputs")
            for task in tasks:
                reply = srv.chat(task, decode)
                results.append(validate_row(dict(reply, id=task["id"]), task, decode))
                lengths.append(reply["prompt_tokens"])
        finally:
            srv.stop()
    require(llama.sha256_file(model) == source["model_sha256"] and
            llama.sha256_file(binary) == source["server_sha256"], "runtime_or_model_changed")
    source["prompt_lengths_sha256"] = sha(canonical(lengths))
    return source, results


def run(args):
    require(not args.fail_on_regression or args.baseline is not None, "baseline_required")
    require(args.build is None or (args.answers is not None and args.build.strip()), "unexpected_build")
    checks = (args.expect_model, args.expect_build, args.expect_answers_sha256)
    require(args.model is None or all(v is None for v in checks), "expected_service_export")
    expected = label_hash(args.expect_model) if args.expect_model is not None else None
    build = label_hash(args.expect_build) if args.expect_build is not None else None
    require(args.expect_answers_sha256 is None or digest_field(args.expect_answers_sha256),
            "invalid_expected_answers_sha256")
    require(args.model or (args.max_tokens is None and args.llama_bin is None), "expected_live_model")
    require(args.max_tokens is None or 0 < args.max_tokens < DEFAULTS["ctx"], "invalid_max_tokens")
    targets = [p for p in (args.save, args.junit) if p]
    require(len({p.resolve() for p in targets}) == len(targets), "output_collision")
    require(all(p.parent.is_dir() and not os.path.lexists(p) for p in targets), "new_outputs_required")
    tasks_hash = sha(args.tasks.read_bytes())
    tasks = text_checks.load_tasks(args.tasks)
    require(tasks_hash == sha(args.tasks.read_bytes()), "suite_changed")
    require(args.min_passed is None or 0 <= args.min_passed <= len(tasks), "invalid_minimum")
    base = read_record(args.baseline, tasks, tasks_hash) if args.baseline else None
    if args.fail_on_regression:
        # With no passing baseline tasks there is nothing to protect.
        # Reject the policy before starting a server or writing artifacts.
        require(any(not reasons for reasons in grade_rows(tasks, base)),
                "no_passing_baseline_tasks")
    if args.replay:
        record = read_record(args.replay, tasks, tasks_hash)
    else:
        if args.answers:
            source, rows = import_answers(args.answers, tasks, args.build)
        else:
            source, rows = live(args, tasks, base)
        record = make_record(tasks_hash, source, rows)
    source = record["source"]
    if any(v is not None for v in checks):
        require(source["type"] == "imported", "expected_service_export")
    if expected is not None:
        require(source["reported_model_sha256"] == expected, "unexpected_reported_model")
    if build is not None:
        require(source["build_sha256"] == build, "unexpected_build_label")
    if args.expect_answers_sha256 is not None:
        require(source["answers_sha256"] == args.expect_answers_sha256, "unexpected_answers_sha256")
    report, failures, changes = compare(tasks, record, base, args.min_passed, args.fail_on_regression)
    if expected is not None:
        report["reported_model_checked"] = True
    if build is not None:
        report["build_label_checked"] = True
    if args.expect_answers_sha256 is not None:
        report["answers_digest_checked"] = True
    if args.save:
        write_once(args.save, canonical(record) + b"\n")
    if args.junit:
        write_once(args.junit, junit(report, failures, changes))
    return report


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, '{"status":"invalid","reason":"arguments"}\n')


class PolicyValue(argparse.Action):
    """Do not silently override a policy set by a shared CI job."""
    def __call__(self, parser, namespace, values, option_string=None):
        previous = getattr(namespace, self.dest, None)
        require(previous is None or previous == values, "conflicting_policy_options")
        setattr(namespace, self.dest, values)


def main(argv=None):
    p = Parser(description=__doc__, allow_abbrev=False)
    p.add_argument("--tasks", type=Path, action=PolicyValue, required=True, help="JSONL tasks and deterministic checks")
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--model", type=Path, action=PolicyValue, help="one local GGUF with an embedded chat template")
    group.add_argument("--answers", type=Path, action=PolicyValue, help="previously recorded JSONL responses")
    group.add_argument("--replay", type=Path, action=PolicyValue, help="recheck an existing private record")
    p.add_argument("--build", action=PolicyValue, help="select a label from compare_fp16 answers")
    p.add_argument("--expect-model", action=PolicyValue, help="require this exact reported model on imported answers or their replay")
    p.add_argument("--expect-build", action=PolicyValue, help="require this selected build label on import or replay")
    p.add_argument("--expect-answers-sha256", action=PolicyValue,
                   help="require the SHA-256 of the complete original answers file on import or replay")
    p.add_argument("--llama-bin", action=PolicyValue, help="directory containing llama-server")
    p.add_argument("--max-tokens", type=int, action=PolicyValue, help="live generation cap, default 128")
    p.add_argument("--baseline", type=Path, action=PolicyValue, help="earlier --save record from this suite")
    p.add_argument("--min-passed", type=int, action=PolicyValue, help="exit 1 below this count")
    p.add_argument("--fail-on-regression", action="store_true",
                   help="exit 1 on new failures, 2 for zero baseline passes or reusing the same labelled export build")
    p.add_argument("--save", type=Path, action=PolicyValue, help="new PRIVATE record with task IDs and generated answers")
    p.add_argument("--junit", type=Path, action=PolicyValue, help="new JUnit XML for policy outcomes")
    try:
        args = p.parse_args(argv)
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            report = run(args)
        code = int(bool(report["gates_failed"]))
    except (llama.LlamaError, TimeoutError):
        report, code = {"status": "incomplete", "reason": "server_failure"}, 3
    except Invalid as exc:
        report, code = {"status": "invalid", "reason": str(exc)}, 2
    except (OSError, KeyError, IndexError, TypeError, ValueError, OverflowError, RuntimeError):
        report, code = {"status": "invalid", "reason": "check_inputs_or_output"}, 2
    print(json.dumps(report, sort_keys=True))
    return code


if __name__ == "__main__":
    sys.exit(main())
