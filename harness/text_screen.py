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
# Older private records dropped contradictory response metadata before checking it.
RECORD_SCHEMA = "quantcheck.text.record.v2"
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
    usage = row.get("usage", {})
    require(isinstance(usage, dict), "invalid_usage")
    for counts in (usage, row):
        for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
            if key in counts:
                value = counts[key]
                require(type(value) is int and value >= (0 if key == "completion_tokens" else 1)
                        and result.get(key, value) == value, "invalid_usage")
                result[key] = value
    n, m, total = (result.get(k) for k in ("prompt_tokens", "completion_tokens", "total_tokens"))
    has_output = bool(row["answer"] or row.get("reasoning") or row.get("reasoning_content"))
    require(m != 0 or not has_output, "invalid_usage")
    if total is not None:
        minimum = (n or 1) + (m if m is not None else int(has_output))
        require(total >= minimum and (n is None or m is None or n + m == total),
                "invalid_usage")
    if decode is not None:
        require(llama.fits_context(n, decode), "insufficient_context")
        require(m is not None and m <= decode["max_tokens"], "invalid_usage")
    return result


def import_answers(path, tasks, build):
    """Ground each saved answer in the exact task input, even for reordered files."""
    rows = {}
    with path.open(encoding="utf-8-sig") as stream:
        for line in stream:
            row = parse(line)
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
    ordered = []
    for task in tasks:
        row = rows[task["id"]]
        require(row["prompt"] == task["prompt"] and row.get("system") == task["system"],
                "input_mismatch")
        capped = row["finish_reason"] in ("length", "max_tokens")
        features = row.get("features", {})
        require(isinstance(features, dict)
                and row.get("truncated", capped) is capped
                and features.get("hit_cap", capped) is capped, "contradictory_truncation")
        ordered.append(validate_row(row, task))
    return ordered


def make_record(tasks_hash, source, rows):
    payload = {"schema": RECORD_SCHEMA, "tasks_sha256": tasks_hash, "grader_sha256": grading_hash(),
               "source": source, "rows": rows}
    return dict(payload, sha256=sha(canonical(payload)))


def digest_field(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value) is not None


def read_record(path, tasks, tasks_hash):
    record = parse(path.read_text(encoding="utf-8"))
    checksum = record.pop("sha256")
    require(checksum == sha(canonical(record)), "damaged_record")
    require(record.get("schema") == RECORD_SCHEMA, "unsupported_record_reimport_or_rerun")
    require(set(record) == {"schema", "tasks_sha256", "grader_sha256", "source", "rows"}
            and record["tasks_sha256"] == tasks_hash
            and record["grader_sha256"] == grading_hash(), "different_suite_or_grader")
    source = record["source"]
    require(type(source) is dict, "invalid_source")
    if source.get("type") == "llama.cpp":
        require(set(source) == {"type", "decode", *LIVE_DIGESTS}
                and all(digest_field(source[key]) for key in LIVE_DIGESTS)
                and type(source["decode"]) is dict and set(source["decode"]) == set(DEFAULTS),
                "invalid_source")
        decode = source["decode"]
        require(type(decode["max_tokens"]) is int and 0 < decode["max_tokens"] < DEFAULTS["ctx"]
                and canonical(decode) == canonical(dict(DEFAULTS, max_tokens=decode["max_tokens"])),
                "invalid_decoding")
    else:
        require(source == {"type": "imported"}, "invalid_source")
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
            source = {"type": "imported"}
            rows = import_answers(args.answers, tasks, args.build)
        else:
            source, rows = live(args, tasks, base)
        record = make_record(tasks_hash, source, rows)
    report, failures, changes = compare(tasks, record, base, args.min_passed, args.fail_on_regression)
    if args.save:
        write_once(args.save, canonical(record) + b"\n")
    if args.junit:
        write_once(args.junit, junit(report, failures, changes))
    return report


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, '{"status":"invalid","reason":"arguments"}\n')


def main(argv=None):
    p = Parser(description=__doc__, allow_abbrev=False)
    p.add_argument("--tasks", type=Path, required=True, help="JSONL tasks and deterministic checks")
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--model", type=Path, help="one local GGUF with an embedded chat template")
    group.add_argument("--answers", type=Path, help="previously recorded JSONL responses")
    group.add_argument("--replay", type=Path, help="recheck an existing private record")
    p.add_argument("--build", help="select a label from compare_fp16 answers")
    p.add_argument("--llama-bin", help="directory containing llama-server")
    p.add_argument("--max-tokens", type=int, help="live generation cap, default 128")
    p.add_argument("--baseline", type=Path, help="earlier --save record from this suite")
    p.add_argument("--min-passed", type=int, help="exit 1 below this count")
    p.add_argument("--fail-on-regression", action="store_true", help="exit 1 on new failures, 2 if the baseline passed nothing")
    p.add_argument("--save", type=Path, help="new PRIVATE record with task IDs and generated answers")
    p.add_argument("--junit", type=Path, help="new JUnit XML for policy outcomes")
    args = p.parse_args(argv)
    try:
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
