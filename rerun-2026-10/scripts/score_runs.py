#!/usr/bin/env python3
"""Score recorded HumanEval+ runs with EvalPlus in an isolated environment.

Usage: score_runs.py DIR [workers] [--out OUT.jsonl]
EvalPlus executes generated code. Only run it in a disposable environment.
"""
import argparse
import hashlib
import json
import multiprocessing
import os
from pathlib import Path
import subprocess
import sys
import tempfile

BIN = os.path.dirname(sys.executable)
_TASKS = None


def digest(data):
    return hashlib.sha256(data).hexdigest()


def _unique_fields(pairs):
    row = {}
    for name, value in pairs:
        if name in row:
            raise ValueError(f"duplicate JSON field: {name}")
        row[name] = value
    return row


def score(tpath, tasks, expected_ids=None, expected_digest=None):
    """Return a complete task map, or None on invalid input or incomplete scoring."""
    try:
        raw = Path(tpath).read_bytes()
        if expected_digest and digest(raw) != expected_digest:
            return None
        gens = {}
        for line in raw.splitlines():
            if not line.strip():
                continue
            row = json.loads(line, object_pairs_hook=_unique_fields)
            tid, solution = row["task_id"], row["solution"]
            if tid in gens or tid not in tasks or not isinstance(solution, str):
                return None
            gens[tid] = solution
        if not gens or (expected_ids is not None and list(gens) != expected_ids):
            return None
        with tempfile.TemporaryDirectory() as td:
            samples = Path(td) / "samples.jsonl"
            with samples.open("w") as f:
                for tid in tasks:
                    solution = gens.get(tid, "pass  # placeholder-unattempted")
                    f.write(json.dumps({"task_id": tid, "solution": solution}) + "\n")
            # EvalPlus 0.3.1 writes the sanitized file even if no changes were needed.
            subprocess.run([os.path.join(BIN, "evalplus.sanitize"), "--samples", str(samples)],
                           check=True, capture_output=True, timeout=1800)
            sanitized = Path(td) / "samples-sanitized.jsonl"
            if not sanitized.is_file():
                return None
            subprocess.run([os.path.join(BIN, "evalplus.evaluate"), "--dataset", "humaneval",
                            "--samples", str(sanitized), "--parallel", "1"],
                           check=True, capture_output=True, timeout=1800)
            result_path = Path(td) / "samples-sanitized_eval_results.json"
            ev = json.loads(result_path.read_text(), object_pairs_hook=_unique_fields)["eval"]
        out = {}
        for tid in gens:
            entries = ev[tid]
            if isinstance(entries, list):
                if len(entries) != 1:
                    return None
                entries = entries[0]
            statuses = (entries["base_status"], entries["plus_status"])
            if any(value not in ("pass", "fail", "timeout") for value in statuses):
                return None
            out[tid] = statuses == ("pass", "pass")
        return out
    except (OSError, KeyError, TypeError, ValueError, subprocess.CalledProcessError) as exc:
        print(f"Scoring failed for {tpath}: {exc}", file=sys.stderr)
        return None


def _init_worker(tasks):
    global _TASKS
    _TASKS = tasks


def _score_one(job):
    path, ids, fingerprint = job
    try:
        return score(path, _TASKS, ids, fingerprint)
    except subprocess.TimeoutExpired:
        return None


def score_jobs(jobs, tasks, workers):
    """Preserve input order. Avoid a child process entirely for one worker."""
    if workers < 1:
        raise ValueError("workers must be positive")
    if workers == 1:
        _init_worker(tasks)
        yield from map(_score_one, jobs)
    elif jobs:
        with multiprocessing.get_context("spawn").Pool(
                workers, initializer=_init_worker, initargs=(tasks,)) as pool:
            yield from pool.imap(_score_one, jobs)


def read_rows(path):
    with path.open() as f:
        return [json.loads(line, object_pairs_hook=_unique_fields) for line in f if line.strip()]


def transcript_job(directory, record, suite):
    """Historical census transcripts may have been renamed after a full run."""
    name = record["transcript"]
    if Path(name).name != name:
        raise ValueError("transcript must be a file name")
    path = directory / "transcripts" / name
    if suite and not path.exists() and "identity" not in record:
        path = path.with_suffix(".smoke.jsonl")
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"missing or linked transcript: {path}")
    metrics = [m["task_id"] for m in record.get("metrics", [])]
    if suite and "task_ids" not in record and metrics and metrics != suite:
        # Historical 49-task miss audit and native 164-task runs have no task_ids field.
        heldout = json.loads((Path(__file__).resolve().parents[2] / "heldout_49.json").read_text())
        full = [f"HumanEval/{i}" for i in range(164)]
        if metrics not in (heldout, full):
            raise ValueError(f"unknown or partial legacy task list for {name}")
        suite = metrics
    ids = record.get("task_ids", suite or metrics)
    if (not isinstance(ids, list) or not ids or len(set(ids)) != len(ids)
            or ("metrics" in record and ids != metrics) or len(ids) != record.get("n_tasks", len(ids))):
        raise ValueError(f"incomplete task list for {name}")
    fingerprint = digest(path.read_bytes())
    if "identity" in record and (not record.get("task_ids") or not metrics or not record.get("transcript_sha256")):
        raise ValueError(f"missing provenance for {name}")
    if fingerprint != record.get("transcript_sha256", fingerprint):
        raise ValueError(f"transcript checksum mismatch for {name}")
    return path, ids, fingerprint


def _score_key(record, job, scorer):
    payload = [record, job[1], job[2], scorer]
    return digest(json.dumps(payload, sort_keys=True).encode())


def _completed(fields, scores):
    row = dict(fields, per_task=scores, n_pass=sum(scores.values()), n=len(scores))
    row["score_sha256"] = digest(json.dumps(row, sort_keys=True).encode())
    return row


def _valid_scores(scores, ids):
    return (isinstance(scores, dict) and list(scores) == ids
            and all(type(value) is bool for value in scores.values()))


def _reference_check(tasks, pending):
    """Exercise both EvalPlus stages on the union of tasks this batch will score."""
    ids = sorted({tid for _, job in pending for tid in job[1]})
    if any(tid not in tasks for tid in ids):
        return False
    with tempfile.TemporaryDirectory() as work:
        path = Path(work) / "reference.jsonl"
        with path.open("w") as f:
            for tid in ids:
                task = tasks[tid]
                solution = task["prompt"] + task["canonical_solution"]
                f.write(json.dumps({"task_id": tid, "solution": solution}) + "\n")
        try:
            checks = score(path, tasks, ids)
        except subprocess.TimeoutExpired:
            return False
    return _valid_scores(checks, ids) and all(checks.values())


def _write_scores(out, rows):
    """Replace only this tool's own score file, with one current row per key."""
    tmp = tempfile.NamedTemporaryFile(mode="w", dir=out.parent, delete=False)
    try:
        with tmp:
            for row in rows:
                tmp.write(json.dumps(row) + "\n")
        os.replace(tmp.name, out)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def rescore(directory, out, workers, suite=None):
    """Process the latest attempt for each input and condition."""
    import evalplus
    from evalplus.data import get_human_eval_plus
    if workers < 1:
        raise ValueError("workers must be positive")
    if sys.platform == "darwin":
        os.environ.setdefault("EVALPLUS_MAX_MEMORY_BYTES", "-1")
    tasks = get_human_eval_plus()
    scorer = [evalplus.__version__, digest(Path(__file__).read_bytes()),
              digest(json.dumps(tasks, sort_keys=True, default=repr).encode()),
              os.getenv("EVALPLUS_MAX_MEMORY_BYTES"), os.getenv("EVALPLUS_TIMEOUT_PER_TASK"), workers]
    source = directory / ("audit_results.jsonl" if suite else "runs.jsonl")
    if out.is_symlink() or out.resolve() == source.resolve():
        raise ValueError("choose a separate output file")
    previous = {}
    if out.exists():
        for row in read_rows(out):
            if "score_key" not in row:
                raise ValueError("legacy or unrelated output file, choose a new output path")
            if row["score_key"] in previous:
                raise ValueError("duplicate score key, choose a fresh output path")
            previous[row["score_key"]] = row
    records = {}
    for row in read_rows(source):
        key = ((row["tag"], row.get("condition"), row.get("source_file")) if suite else
               (row["id"], row["setting"]))
        records[key] = row
    failed = False
    done, pending = [], []
    for key, record in records.items():
        if record.get("skip") or record.get("error") or not record.get("transcript"):
            # Frozen census contains failed downloads and manual HF skips without any transcript.
            print(f"{key}: no completed run, skipped", file=sys.stderr)
            archived_hf_skip = suite and record["tag"].startswith("hf:") and not record.get("transcript")
            if not record.get("skip") and not archived_hf_skip:
                failed = True
            continue
        try:
            job = transcript_job(directory, record, suite)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            print(f"{key}: {exc}", file=sys.stderr)
            failed = True
            continue
        score_key = _score_key(record, job, scorer)
        old = previous.get(score_key, {})
        per_task = old.get("per_task")
        fields = {"tag": record.get("tag") or record.get("file") or record.get("path"),
                  "transcript": job[0].name, "transcript_sha256": job[2], "score_key": score_key}
        if suite:
            fields.update({k: record[k] for k in ("condition", "source_file") if k in record})
        else:
            fields.update({k: record.get(k) for k in ("id", "setting", "kind", "role", "trunc_frac")})
        if _valid_scores(per_task, job[1]) and old == _completed(fields, per_task):
            done.append(old)
            continue
        pending.append((fields, job))
    print(f"{len(done)} reused, {len(pending)} to score", flush=True)
    if pending and not _reference_check(tasks, pending):
        print("Reference solutions failed. Check the EvalPlus setup. No new scores written.", file=sys.stderr)
        if out.exists():
            _write_scores(out, done)
        return 1
    results = score_jobs([job for _, job in pending], tasks, workers)
    for scores, (fields, job) in zip(results, pending):
        if not _valid_scores(scores, job[1]):
            print(f"{job[0]}: scoring failed", file=sys.stderr)
            failed = True
            continue
        row = _completed(fields, scores)
        done.append(row)
        print(f"{job[0].name}: {row['n_pass']}/{row['n']}", flush=True)
    if pending or failed or not done or len(previous) != len(done):
        _write_scores(out, done)
    return int(failed or not done)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("workers", nargs="?", type=int, default=1)
    parser.add_argument("--out", type=Path)
    a = parser.parse_args(argv)
    return rescore(a.directory, a.out or a.directory / "scored.jsonl", a.workers)


if __name__ == "__main__":
    sys.exit(main())
