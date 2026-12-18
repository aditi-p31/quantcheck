#!/usr/bin/env python3
"""Generate smoke transcripts. Score them separately with rescore_census.py.

Use --results-dir outside the frozen census. The CLI reuses installed models
unless --refresh is set. --remove-model cleans up only models this run pulled
into a previously absent tag, after successful generation and a manifest check.
"""
import argparse, hashlib, json, os, re, subprocess, sys, time, urllib.request
from pathlib import Path
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OLLAMA_BIN = os.environ.get("OLLAMA_BIN", "ollama")
OLLAMA = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434")
RESULTS = os.path.join(ROOT, "results")
SUITE = json.loads((Path(ROOT) / "smoke_suite_v1.json").read_text())["suite_tasks"]

INSTRUCTION = (
    "Please provide a self-contained Python script that solves the following "
    "problem in a markdown code block:"
)

def api(path, payload=None, timeout=900):
    req = urllib.request.Request(
        OLLAMA + path,
        data=json.dumps(payload).encode() if payload is not None else None,
        headers={"Content-Type": "application/json"},
        method="POST" if payload is not None else "GET",
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())

def sh(*args, timeout=3600):
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout)

def degeneration_features(prompt, out):
    """Cheap RQ2 signature features computed on raw model output."""
    toks = out.split()
    feats = {"out_chars": len(out), "out_words": len(toks)}
    # max repeated 6-gram share
    if len(toks) >= 12:
        grams = [" ".join(toks[i:i+6]) for i in range(len(toks)-5)]
        from collections import Counter
        top = Counter(grams).most_common(1)[0][1]
        feats["rep6_share"] = round(top * 6 / max(1, len(toks)), 3)
    else:
        feats["rep6_share"] = 0.0
    # prompt-echo overlap: fraction of prompt lines reproduced verbatim
    plines = [l.strip() for l in prompt.splitlines() if len(l.strip()) > 12]
    if plines:
        feats["echo_frac"] = round(sum(1 for l in plines if l in out) / len(plines), 3)
    else:
        feats["echo_frac"] = 0.0
    # code-shape heuristics
    feats["has_def"] = int(bool(re.search(r"(?m)^\s*def\s+\w+\s*\(.*\)\s*:", out)))
    feats["has_return"] = int("return" in out)
    return feats

def chat_request(tag, prompt):
    return {
        "model": tag,
        "messages": [{"role": "user", "content": f"{INSTRUCTION}\n```python\n{prompt}\n```\n"}],
        "stream": False,
        "options": {"temperature": 0.0, "seed": 42, "num_predict": 768, "num_ctx": 2048},
        "keep_alive": "10m",
    }


def audit_one(entry, tasks, keep=True):
    """Direct callers can opt into historical cleanup with keep=False."""
    tag = entry["tag"]
    rec = {"tag": tag, "family": entry.get("family"), "channel": entry.get("channel"),
           "quant": entry.get("quant"), "params_b": entry.get("params_b"),
           "file_size_gb": entry.get("file_size_gb"), "ts_start": time.time()}
    if tag.startswith("hf:"):
        rec["skip"] = "hf-manual"   # HF GGUFs handled by separate path later
        return rec
    if not entry.get("no_pull"):
        print(f"== {tag}: pulling", flush=True)
        t0 = time.monotonic()
        p = sh(OLLAMA_BIN, "pull", tag, timeout=7200)
        rec["pull_s"] = round(time.monotonic() - t0, 1)
        if p.returncode != 0:
            rec["error"] = "pull_failed: " + p.stderr.strip()[-200:]
            return rec
    gens, metrics = [], []
    try:
        for tid in tasks:
            prompt = TASKS[tid]["prompt"]
            t1 = time.monotonic()
            resp = api("/api/chat", chat_request(tag, prompt))
            if resp.get("error") or resp.get("done") is not True:
                raise ValueError(f"{tid}: incomplete Ollama response")
            out = resp["message"]["content"]
            if not isinstance(out, str):
                raise ValueError(f"{tid}: invalid Ollama response")
            gens.append({"task_id": tid, "solution": out})
            m = degeneration_features(prompt, out)
            m.update({"task_id": tid, "wall_s": round(time.monotonic() - t1, 2),
                      "eval_count": resp.get("eval_count"),
                      "eval_duration_ns": resp.get("eval_duration"),
                      "done_reason": resp.get("done_reason")})
            metrics.append(m)
    except Exception as e:
        rec["error"] = f"generation: {type(e).__name__}: {e}"[:300]
    finally:
        sh(OLLAMA_BIN, "stop", tag, timeout=120)
        if not keep:
            sh(OLLAMA_BIN, "rm", tag, timeout=600)
    rec["ts_end"] = time.time()
    if gens and not rec.get("error"):
        # Never overwrite the evidence for an earlier attempt.
        directory = Path(RESULTS) / "transcripts"
        directory.mkdir(parents=True, exist_ok=True)
        payload = "".join(json.dumps(g) + "\n" for g in gens).encode()
        with tempfile.NamedTemporaryFile(dir=directory, prefix="audit-", suffix=".jsonl", delete=False) as f:
            f.write(payload)
        rec["transcript"] = os.path.basename(f.name)
        rec["transcript_sha256"] = hashlib.sha256(payload).hexdigest()
        rec["task_ids"] = list(tasks)
        rec["metrics"] = metrics
        rec["trunc_frac"] = round(sum(1 for m in metrics if m.get("done_reason") == "length") / len(metrics), 3)
        rec["echo_frac_mean"] = round(sum(m["echo_frac"] for m in metrics) / len(metrics), 3)
        rec["rep6_share_mean"] = round(sum(m["rep6_share"] for m in metrics) / len(metrics), 3)
        rec["def_frac"] = round(sum(m["has_def"] for m in metrics) / len(metrics), 3)
    return rec

def local_manifest(tag):
    from intoto import short_name
    def canonical(name):
        name = name.casefold().removeprefix("registry.ollama.ai/")
        return short_name(name)
    canonical_tag = canonical(tag)
    rows = [r for r in api("/api/tags")["models"]
            if any(canonical(n) == canonical_tag for n in (r.get("name"), r.get("model")) if n)]
    if not rows:
        return None
    if len(rows) != 1 or not re.fullmatch(r"[a-f0-9]{64}", rows[0]["digest"]):
        raise ValueError("ambiguous or invalid Ollama tag digest")
    return rows[0]["digest"]


def run_identity(tag, manifest, tasks):
    version = api("/api/version")["version"]
    template = api("/api/show", {"model": tag})["template"]
    if not manifest or not version or not isinstance(template, str):
        raise ValueError("cannot identify tag, template or runtime")
    requests = [(tid, chat_request(tag, TASKS[tid]["prompt"])) for tid in tasks]
    settings = {"ollama_version": version, "manifest_sha256": manifest,
                "server_sha256": hashlib.sha256(OLLAMA.encode()).hexdigest(),
                "template_sha256": hashlib.sha256(template.encode()).hexdigest(),
                "requests_sha256": hashlib.sha256(json.dumps(requests, sort_keys=True).encode()).hexdigest(),
                "harness_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
    return settings


def reusable(previous, identity, tasks):
    if (not previous or previous.get("error") or previous.get("skip")
            or previous.get("identity") != identity or previous.get("task_ids") != tasks):
        return False
    try:
        name = previous["transcript"]
        if Path(name).name != name:
            return False
        path = Path(RESULTS) / "transcripts" / name
        if path.is_symlink():
            return False
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != previous["transcript_sha256"]:
            return False
        entries = [json.loads(line) for line in raw.splitlines()]
        return ([g["task_id"] for g in entries] == tasks
                and all(isinstance(g["solution"], str) for g in entries)
                and [m["task_id"] for m in previous["metrics"]] == tasks)
    except (OSError, KeyError, TypeError, ValueError):
        return False


def run_entry(entry, tasks, previous, original, pull, remove):
    """Return None only for a verified cache hit. Ignore legacy tag-only successes."""
    tag = entry["tag"]
    elapsed = None
    if pull:
        print(f"== {tag}: pulling {'missing tag' if not original else 'requested refresh'}", flush=True)
        started = time.monotonic()
        result = sh(OLLAMA_BIN, "pull", tag, timeout=7200)
        elapsed = round(time.monotonic() - started, 1)
        if result.returncode:
            raise RuntimeError("pull failed: " + result.stderr.strip()[-200:])
    manifest = local_manifest(tag) if pull else original
    if not manifest:
        raise ValueError(f"{tag} is unavailable locally")
    identity = run_identity(tag, manifest, tasks)
    hit = reusable(previous, identity, tasks)
    if not hit:
        rec = audit_one(dict(entry, no_pull=True), tasks, keep=True)
        rec["identity"] = identity
        if elapsed is not None:
            rec["pull_s"] = elapsed
        if rec.get("error"):
            return rec
    if run_identity(tag, local_manifest(tag), tasks) != identity:
        raise RuntimeError("tag or runtime changed during audit")
    if remove and pull and not original:
        result = sh(OLLAMA_BIN, "rm", tag, timeout=600)
        if result.returncode:
            raise RuntimeError("model cleanup failed: " + result.stderr.strip()[-200:])
    return None if hit else rec


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--inventory", default=os.path.join(ROOT, "inventory_candidates.json"))
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--only", default=None)
    cleanup = ap.add_mutually_exclusive_group()
    cleanup.add_argument("--keep-model", action="store_true", help="keep models (default)")
    cleanup.add_argument("--remove-model", action="store_true", help="remove newly pulled tags after success")
    ap.add_argument("--refresh", action="store_true", help="also pull tags already installed")
    ap.add_argument("--task-file", help="JSON list of task ids to run instead of the smoke suite")
    ap.add_argument("--results-dir", required=True, type=Path)
    a = ap.parse_args(argv)
    global TASKS, RESULTS
    RESULTS = str(a.results_dir.resolve())
    archived = [Path(ROOT) / name for name in
                ("results", "results-mac", "results-native", "results-metalrep", "results-sensitivity")]
    if any(Path(RESULTS).is_relative_to(folder.resolve()) for folder in archived):
        ap.error("use a separate --results-dir to protect the published census")
    if any((Path(RESULTS) / item).is_symlink() for item in ("audit_results.jsonl", "transcripts")):
        ap.error("use a results directory without linked logs or transcript folders")
    if a.limit < 0:
        ap.error("--limit must be nonnegative")
    inv = json.loads(Path(a.inventory).read_text())["artifacts"]
    inv = [e for e in inv if (not a.only or e["tag"] == a.only) and not e["tag"].startswith("hf:")]
    if not inv:
        ap.error("no matching Ollama tags in inventory")
    if len({e["tag"] for e in inv}) != len(inv):
        ap.error("duplicate tags in inventory")
    from evalplus.data import get_human_eval_plus
    TASKS = get_human_eval_plus()
    tasks = json.loads(Path(a.task_file).read_text()) if a.task_file else SUITE
    if (not isinstance(tasks, list) or not tasks or any(not isinstance(t, str) or t not in TASKS for t in tasks)
            or len(set(tasks)) != len(tasks)):
        ap.error("expected a nonempty list of unique HumanEval+ task IDs")
    out_path = Path(RESULTS) / "audit_results.jsonl"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    previous = {}
    need_newline = False
    if out_path.exists():
        with out_path.open() as log:
            for line in log:
                need_newline = not line.endswith("\n")
                if line.strip():
                    row = json.loads(line)
                    previous[row["tag"]] = row
    attempted = 0
    failed = False
    with out_path.open("a") as log:
        for entry in inv:
            tag = entry["tag"]
            try:
                original = local_manifest(tag)
                pull = not entry.get("no_pull") and (not original or a.refresh)
                rec = run_entry(entry, tasks, previous.get(tag), original, pull, a.remove_model)
            except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError) as exc:
                rec = {"tag": tag, "error": f"{type(exc).__name__}: {exc}"[:300]}
            if rec is None:
                print(f"{tag}: verified existing transcript", flush=True)
                if not pull:
                    continue
            else:
                if need_newline:
                    log.write("\n")
                    need_newline = False
                log.write(json.dumps(rec) + "\n")
                log.flush()
                failed |= bool(rec.get("error"))
                print(f"{tag}: " + rec.get("error", "ok"), flush=True)
            # Every pull counts, even when the downloaded tag matches a cached run.
            attempted += 1
            if attempted == a.limit:
                break
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
