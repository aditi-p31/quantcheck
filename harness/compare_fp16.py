#!/usr/bin/env python3
"""Compare quantized GGUF builds with their fp16 or bf16 reference before you ship them.

Works for any GGUF model, not only code models. Needs llama.cpp (llama-perplexity, and
llama-server for --prompts); it does not use Ollama, download anything or make network calls
beyond 127.0.0.1. Standard library only.

Stages, in order:
  1. Pre-flight: reads the GGUF headers only (no model is loaded). Stops unless the reference
     is unquantized and every build has the same architecture, tensor shapes and tokenizer.
     Reports chat templates and importance-matrix (imatrix) keys.
  2. Perplexity: runs llama-perplexity on every file with the same text and settings (default
     --chunks 20 -c 512, as in the quantcheck paper) and reports each build's ratio to the
     reference. A build at or above --threshold times the reference (default 10) is flagged.
     The flag is provisional: see the wording below and the README.
  3. KL divergence (--kl): llama-perplexity's KL divergence against the reference's logits.
     Reported only. The paper did not measure it, so it has no threshold.
  4. Side-by-side answers (--prompts FILE): your prompts, run greedily through llama-server
     with each file's own chat template, one model loaded at a time, laid out for a person to
     read, with cheap automatic flags (empty answer, token cap, repetition, much shorter answer).
     No model grades the answers.

Reports (in --out-dir, which must be new or empty):
  report.json, report.md   hashes, settings, pre-flight, perplexity, KL, flag counts.
                           No prompt or answer text (prompt ids and SHA-256 only).
  side_by_side.md,         prompts and answers. These may hold sensitive text: review them
  answers.jsonl            before you commit or share them.
  logs/                    raw llama.cpp output.
  --share-only             retain only summary.json with aggregate numbers and no identifiers.

Exit codes: 0 not flagged; 1 flagged (a perplexity ratio at or above --threshold, or with
--fail-on-prompt-flags any prompt flag); 2 pre-flight stop or bad arguments; 3 llama.cpp failed
or its output could not be parsed.

Usage:
  compare_fp16.py --reference REF.gguf --quantized Q.gguf [--quantized Q2.gguf ...]
                  --text TEXT_FILE --out-dir DIR [--llama-bin DIR] [--chunks 20] [--ctx 512]
                  [--threads N] [--ngl N] [--threshold 10] [--allow-reference-type]
                  [--kl] [--logits-dir DIR] [--keep-logits]
                  [--prompts FILE] [--chat-template-file FILE] [--max-tokens 512]
                  [--prompt-ctx 4096] [--seed 42] [--fail-on-prompt-flags] [--share-only]
A file argument may be given as LABEL=PATH to name it in the reports.
"""
import argparse, datetime, hashlib, json, math, os, platform, re, shutil, socket, subprocess, sys, time
import contextlib, http.client, secrets, tempfile, urllib.parse
from collections import Counter
from functools import partial

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gguf_meta  # noqa: E402

VERSION = "3.11.0"
DEFAULT_CHUNKS = 20
DEFAULT_CTX = 512
DEFAULT_THRESHOLD = 10.0
# Above the paper's two healthy 4-bit tags (4.2% and 5.1% above fp16): a note, never a flag.
NOTE_ABOVE = 1.06
# Prompt flags. rep6_share uses the definition in harness/audit.py; 0.3 is the paper's RQ3 rule
# for code models. The short-answer rule is our own heuristic, not from the paper.
REP6_FLAG = 0.3
SHORT_FRACTION = 0.2
SHORT_MIN_REF_WORDS = 25
DECODE_DEFAULTS = {"temperature": 0.0, "top_k": 1, "seed": 42, "max_tokens": 512, "ctx": 4096}
SERVER_START_TIMEOUT = 600
REQUEST_TIMEOUT = 900

EXIT_OK, EXIT_FLAGGED, EXIT_PREFLIGHT, EXIT_LLAMA = 0, 1, 2, 3

FLAGGED_TEXT = (
    "Flagged (provisional). This build's perplexity is {ratio} times its {ref} reference on this text, "
    "far above {ref}. In the quantcheck paper, the five non-functional builds that were measured sat at "
    "27 to 5,700 times fp16 on WikiText-2, and the two 4-bit tags stayed within about 5%. Thresholds from "
    "10 to 25 times flagged all five. That range was chosen after seeing those builds, on code models only, "
    "and its false-positive rate is unknown. Perplexity is not a functional verdict and does not say why a "
    "build scores this way. Test the build on your own task.")
NOT_FLAGGED_TEXT = (
    "Not flagged at {threshold} times {ref} (ratio {ratio}). This is not a pass. In the paper, a calibrated "
    "build at about 6 times fp16 still solved 76 of 164 coding tasks, and a build at about 1.8 times solved "
    "only 21. {next_step}")
NEXT_STEP_PROMPTS = "Read the side-by-side answers."
NEXT_STEP_NO_PROMPTS = "Run your own prompts on it (--prompts) and read the answers."
ABOVE_NOTE_TEXT = "It is above the about 5% that the paper's two 4-bit tags showed (4.2% and 5.1%)."
KL_LABEL = "KL divergence is reported only. The paper did not measure it, so there is no threshold."
PROMPT_FLAG_LABEL = (
    "Prompt flags are cheap signals for a person to follow up, not a verdict. The repetition and "
    "truncation rules were measured on code models only. The short-answer rule is a heuristic.")
PRIVACY_TEXT = (
    "side_by_side.md and answers.jsonl contain your prompts and the model's answers. Review them "
    "before you commit or share them. Keep the whole directory private. Reports include prompt "
    "IDs, tags, hashes and file metadata. Logs can contain paths and model input. "
    "Use --share-only for a separate aggregate run.")
PAPER_SUPPORT = [
    "Supported by the paper: on WikiText-2, its five measured non-functional builds sat at 27 to 5,700 "
    "times fp16 perplexity and two 4-bit tags within about 5%. Thresholds from 10 to 25 times flagged all "
    "five (chosen after seeing them, code models only, false-positive rate unknown).",
    "Not supported by the paper: any threshold for chat models or for text other than English WikiText-2, "
    "any KL threshold, the repetition and truncation rules outside code models, and any claim that "
    "domain calibration helps a chat model.",
]


class LlamaError(RuntimeError):
    pass


class PreflightStop(RuntimeError):
    pass


# ---------------------------------------------------------------- llama.cpp output parsing

_NUM = r"(-?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?|-?inf|-?nan)"
_FINAL_RE = re.compile(r"Final estimate: PPL = " + _NUM + r" \+/- " + _NUM)
_CHUNKS_RE = re.compile(r"(?:calculating perplexity|computing) over (\d+) chunks, n_ctx=(\d+)")
_CHUNK_VAL_RE = re.compile(r"\[(\d+)\]" + _NUM)
_TOO_SHORT_RE = re.compile(r"you need at least (\d+) tokens to evaluate perplexity with a context of (\d+)")
_TS_PREFIX_RE = re.compile(r"^\s*\d+\.\d+\.\d+\.\d+ [A-Z] ")
_SECTION_RE = re.compile(r"=+\s*(.+?)\s*=+\s*$")
_STAT_RE = re.compile(r"^(.+?)\s*:\s*" + _NUM + r"\s*(?:(?:±|\+/-)\s*" + _NUM + r")?\s*(%)?\s*$")


def _num(s):
    return float(s)


def parse_perplexity_log(text):
    """Parse a llama-perplexity log. Returns {"ppl", "ppl_se", "n_chunks", "n_ctx", "chunks_scored"}."""
    m = _TOO_SHORT_RE.search(text)
    if m:
        raise LlamaError("the text file is too short: llama-perplexity needs at least %s tokens for a context "
                         "of %s" % (m.group(1), m.group(2)))
    finals = _FINAL_RE.findall(text)
    if not finals:
        raise LlamaError("no 'Final estimate: PPL' line in the llama-perplexity output")
    ppl, se = finals[-1]
    out = {"ppl": _num(ppl), "ppl_se": _num(se), "n_chunks": None, "n_ctx": None}
    c = _CHUNKS_RE.search(text)
    if c:
        out["n_chunks"], out["n_ctx"] = int(c.group(1)), int(c.group(2))
    idx = set(int(i) for i, _ in _CHUNK_VAL_RE.findall(text))
    out["chunks_scored"] = len(idx)
    return out


def _norm_label(s):
    s = re.sub(r"\s+", " ", s.strip())
    return s


def parse_kl_log(text):
    """Parse the statistics blocks of a llama-perplexity --kl-divergence run.

    Returns {section: {label: {"value", "se", "percent"}}} with sections such as
    "Perplexity statistics", "KL divergence statistics" and "Token probability statistics".
    """
    sections = {}
    cur = None
    for raw in text.splitlines():
        line = _TS_PREFIX_RE.sub("", raw).rstrip()
        s = _SECTION_RE.search(line)
        if s and line.lstrip().startswith("="):
            cur = _norm_label(s.group(1))
            sections[cur] = {}
            continue
        if cur is None:
            continue
        m = _STAT_RE.match(line.strip())
        if m:
            label, val, se, pct = m.groups()
            sections[cur][_norm_label(label)] = {"value": _num(val), "se": _num(se) if se else None,
                                                 "percent": bool(pct)}
    if "KL divergence statistics" not in sections:
        raise LlamaError("no 'KL divergence statistics' block in the llama-perplexity output")
    return sections


def kl_summary(sections):
    """Pick the headline KL values from parse_kl_log output (missing ones are None)."""
    kl = sections.get("KL divergence statistics", {})
    pp = sections.get("Perplexity statistics", {})
    tp = sections.get("Token probability statistics", {})

    def v(d, k):
        return d[k]["value"] if k in d else None

    return {"mean_kld": v(kl, "Mean KLD"), "mean_kld_se": kl.get("Mean KLD", {}).get("se"),
            "median_kld": v(kl, "Median KLD"), "p99_9_kld": v(kl, "99.9% KLD"), "p99_kld": v(kl, "99.0% KLD"),
            "max_kld": v(kl, "Maximum KLD"), "same_top_p_percent": v(tp, "Same top p"),
            "mean_ppl_q": v(pp, "Mean PPL(Q)"), "mean_ppl_base": v(pp, "Mean PPL(base)"),
            "mean_ppl_ratio": v(pp, "Mean PPL(Q)/PPL(base)")}


def llama_version(binary):
    try:
        p = subprocess.run([binary, "--version"], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as e:
        return "unknown (%s)" % e
    lines = [l.strip() for l in (p.stdout + "\n" + p.stderr).splitlines()
             if l.strip().startswith(("version:", "built with"))]
    return "; ".join(lines) if lines else "unknown"


def find_binary(name, bin_dir=None):
    for d in (bin_dir, os.environ.get("LLAMA_CPP_BIN")):
        if d:
            p = os.path.join(os.path.expanduser(d), name)
            return p if os.path.isfile(p) and os.access(p, os.X_OK) else None
    return shutil.which(name)


# ---------------------------------------------------------------- ratios and wording

def fmt_ratio(r):
    if r is None or (isinstance(r, float) and math.isnan(r)):
        return "n/a"
    if math.isinf(r):
        return "inf"
    if r < 10:
        return "%.2f" % r
    if r < 100:
        return "%.1f" % r
    return "{:,}".format(int(round(r)))


def fmt_threshold(t):
    return ("%d" % t) if float(t).is_integer() else ("%g" % t)


def ref_word(file_type):
    return {"F16": "fp16", "BF16": "bf16", "F32": "fp32"}.get(file_type or "", "reference")


def judge(ratio, threshold, ref_type, prompts_ran):
    """Return (flagged, wording) for one build's perplexity ratio."""
    ref = ref_word(ref_type)
    if ratio is None or not math.isfinite(ratio) or ratio <= 0 or ratio >= threshold:
        return True, FLAGGED_TEXT.format(ratio=fmt_ratio(ratio), ref=ref)
    text = NOT_FLAGGED_TEXT.format(threshold=fmt_threshold(threshold), ref=ref, ratio=fmt_ratio(ratio),
                                   next_step=NEXT_STEP_PROMPTS if prompts_ran else NEXT_STEP_NO_PROMPTS)
    if ratio > NOTE_ABOVE:
        text += " " + ABOVE_NOTE_TEXT
    return False, text


# ---------------------------------------------------------------- pre-flight

def _cap(items, n=5):
    items = list(items)
    return items[:n] + (["... %d more" % (len(items) - n)] if len(items) > n else [])


def check_reference(ref_sum, allow_reference_type=False):
    """Stops and warnings for the reference file alone."""
    stops, warnings = [], []
    ft = ref_sum["file_type"]
    quant_types = sorted(t for t in ref_sum["tensor_types"] if t not in gguf_meta.FULL_PRECISION_TYPES)
    problems = []
    if ft is not None and ft not in gguf_meta.REFERENCE_FILE_TYPES:
        problems.append("its general.file_type is %s, not F32, F16 or BF16" % ft)
    if quant_types:
        problems.append("it holds quantized tensors (%s)" % ", ".join(quant_types))
    if problems:
        msg = "The reference is not an unquantized file: %s. A ratio to it would not mean what the paper's " \
              "ratios mean." % "; ".join(problems)
        (warnings if allow_reference_type else stops).append(msg + (" Continuing because of --allow-reference-type."
                                                                    if allow_reference_type else
                                                                    " Pass --allow-reference-type to run anyway."))
    if ft is None:
        warnings.append("The reference has no general.file_type key; its type was judged from its tensor types.")
    return stops, warnings


# The four main fields have dedicated diagnostics below. Preserve the existing
# EOS-ID warning for differences in end-of-generation behavior.
_SEPARATE_TOKENIZER_KEYS = {"tokenizer.ggml." + k for k in
                            ("model", "pre", "tokens", "merges", "eos_token_id")}


def check_pair(ref_h, ref_sum, q_h, q_sum, need_template=False, template_file=None):
    """Compare one quantized file with the reference. Returns {"stops", "warnings", "info"}."""
    stops, warnings, info = [], [], []
    if ref_sum["architecture"] != q_sum["architecture"]:
        stops.append("Architecture differs: reference %s, this file %s." % (ref_sum["architecture"],
                                                                             q_sum["architecture"]))
    rt = {t["name"]: t["shape"] for t in ref_h["tensors"]}
    qt = {t["name"]: t["shape"] for t in q_h["tensors"]}
    for h, meta, shapes in ((ref_h, ref_sum, rt), (q_h, q_sum, qt)):
        if not meta["architecture"] or not meta["tokenizer_model"] or not meta["n_vocab"]:
            stops.append("Missing architecture, tokenizer model or token list.")
        if not shapes or len(shapes) != len(h["tensors"]):
            stops.append("The model needs a nonempty tensor table with unique tensor names.")
        if h["kv"].get("split.count", 1) != 1:
            stops.append("Use a single GGUF per build. A shard cannot identify the full model.")
    if not set(q_sum["tensor_types"]).difference(gguf_meta.FULL_PRECISION_TYPES):
        stops.append("The --quantized build has no quantized tensors.")
    shared = [n for n in rt if n in qt]
    bad_shape = ["%s %s vs %s" % (n, rt[n], qt[n]) for n in shared if rt[n] != qt[n]]
    if bad_shape:
        stops.append("Tensor shapes differ for %d shared tensors: %s." % (len(bad_shape), "; ".join(_cap(bad_shape))))
    if rt and len(shared) < 0.9 * len(rt):
        stops.append("Only %d of the reference's %d tensors are in this file, so they do not look like the same "
                     "model." % (len(shared), len(rt)))
    missing = [n for n in rt if n not in qt]
    extra = [n for n in qt if n not in rt]
    if missing:
        warnings.append("%d reference tensors are not in this file: %s." % (len(missing), ", ".join(_cap(missing))))
    if extra:
        warnings.append("This file has %d tensors the reference lacks: %s." % (len(extra), ", ".join(_cap(extra))))
    # A tied output projection may be stored as its own output.weight.
    if set(missing + extra) - {"output.weight"}:
        stops.append("The tensor inventories differ beyond the optional output.weight.")
    for key in sorted(set(ref_h["kv"]) | set(q_h["kv"])):
        if not key.startswith("tokenizer.ggml.") or key in _SEPARATE_TOKENIZER_KEYS:
            continue
        old, new = ref_h["kv"].get(key), q_h["kv"].get(key)
        if type(old) is not type(new) or old != new:
            stops.append("Tokenizer metadata %s differs." % key)
    for key, label in (("tokenizer_model", "tokenizer model"), ("tokenizer_pre", "pre-tokenizer"),
                       ("n_vocab", "vocabulary size"), ("tokens_sha256", "token list"),
                       ("merges_sha256", "merge list")):
        if ref_sum[key] != q_sum[key]:
            stops.append("The %s differs from the reference's, so perplexity is not comparable." % label)
    rs, qs = ref_sum["special_tokens"], q_sum["special_tokens"]
    if rs.get("eos_token_id") != qs.get("eos_token_id"):
        warnings.append("Tokenizer setting eos_token_id differs. Review end-of-generation behavior.")
    lesson = ("In the paper, two files with no chat template scored 5 and 6 of 15 and, with the model's "
              "instruction template, 13 and 15: a missing template can fail a test without any fault in the "
              "weights.")
    if not q_sum["has_chat_template"]:
        warnings.append("This file carries no chat template. " + lesson)
        if need_template and not template_file:
            stops.append("--prompts needs a chat template: this file has none. Pass --chat-template-file.")
    elif ref_sum["has_chat_template"] and ref_sum["chat_template_sha256"] != q_sum["chat_template_sha256"]:
        warnings.append("This file's chat template differs from the reference's. Side-by-side answers then "
                        "compare templates as well as weights.")
    if q_sum["imatrix_keys"]:
        info.append("Importance-matrix (imatrix) keys: %s." % json.dumps(q_sum["imatrix_keys"], sort_keys=True))
    else:
        info.append("No importance-matrix (imatrix) keys. Their absence does not prove the build is uncalibrated.")
    if q_sum["file_type"] in gguf_meta.REFERENCE_FILE_TYPES:
        info.append("This file is not quantized (file type %s)." % q_sum["file_type"])
    return {"stops": stops, "warnings": warnings, "info": info}


# ---------------------------------------------------------------- answers and prompt flags

def rep6_share(text):
    """Most repeated 6-gram's share of the words. Same definition as harness/audit.py."""
    toks = text.split()
    if len(toks) < 12:
        return 0.0
    grams = [" ".join(toks[i:i + 6]) for i in range(len(toks) - 5)]
    top = Counter(grams).most_common(1)[0][1]
    return round(top * 6 / max(1, len(toks)), 3)


def answer_features(text, finish_reason):
    return {"words": len(text.split()), "chars": len(text), "empty": not text.strip(),
            "hit_cap": finish_reason == "length", "rep6_share": rep6_share(text)}


def prompt_flags(q, ref):
    """Flags for one quantized answer, given the reference answer's features."""
    flags = []
    if q["empty"]:
        flags.append("empty")
    if q["hit_cap"] and not ref["hit_cap"]:
        flags.append("hit_cap")
    if q["rep6_share"] >= REP6_FLAG:
        flags.append("repetition")
    if ref["words"] >= SHORT_MIN_REF_WORDS and q["words"] < SHORT_FRACTION * ref["words"]:
        flags.append("short")
    return flags


def _unique_keys(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate JSON key")
    return obj


def _single_line(s):
    return isinstance(s, str) and bool(s.strip()) and s.strip() == s and s.isprintable()


def load_prompts(path):
    """JSONL with "prompt" and optional "id", "system", "tag"; or plain text, one prompt per line.

    In plain text, empty lines and lines starting with '#' are skipped.
    """
    try:
        with open(path, encoding="utf-8-sig") as f:
            nonempty = [(i, line) for i, line in enumerate(f, 1) if line.strip()]
    except (OSError, UnicodeError) as exc:
        raise PreflightStop("could not read the prompts as UTF-8") from exc
    prompts = []
    if (str(path).lower().endswith((".jsonl", ".json", ".ndjson"))
            or any(line.lstrip().startswith("{") for _, line in nonempty)):
        for i, line in nonempty:
            try:
                o = json.loads(line, object_pairs_hook=_unique_keys)
                # Reject unpaired Unicode surrogates before launching a model.
                json.dumps(o, ensure_ascii=False, allow_nan=False).encode("utf-8")
            except (ValueError, RecursionError) as exc:
                raise PreflightStop("prompts file line %d needs valid JSON with unique keys" % i) from exc
            if not isinstance(o, dict) or not isinstance(o.get("prompt"), str) or not o["prompt"].strip():
                raise PreflightStop("prompts file line %d needs a non-empty \"prompt\" string" % i)
            pid = o.get("id", "p%02d" % (len(prompts) + 1))
            if type(pid) is not int and not _single_line(pid):
                raise PreflightStop("prompts file line %d needs a nonempty string or integer ID" % i)
            tag, system = o.get("tag"), o.get("system")
            if tag is not None and not _single_line(tag):
                raise PreflightStop("prompts file line %d has an invalid tag" % i)
            if system is not None and (not isinstance(system, str) or not system.strip()):
                raise PreflightStop("prompts file line %d needs a nonempty system string or null" % i)
            prompt = {"id": str(pid), "prompt": o["prompt"], "system": system, "tag": tag}
            if "checks" in o:
                prompt["has_checks"] = True
            prompts.append(prompt)
    else:
        for _, l in nonempty:
            if l.lstrip().startswith("#"):
                continue
            prompts.append({"id": "p%02d" % (len(prompts) + 1), "prompt": l.strip(), "system": None, "tag": None})
    if not prompts:
        raise PreflightStop("the prompts file holds no prompts")
    ids = [p["id"] for p in prompts]
    dup = sorted(i for i, c in Counter(ids).items() if c > 1)
    if dup:
        raise PreflightStop("duplicate prompt ids")
    return prompts


def report_order(prompts):
    """Safety-tagged prompts first, otherwise file order."""
    return sorted(prompts, key=lambda p: (0 if (p.get("tag") or "").lower() == "safety" else 1))


# ---------------------------------------------------------------- llama.cpp runs

def scrub(text):
    """Show the home folder as ~ in text that may be shared."""
    home = os.path.expanduser("~")
    return text.replace(home, "~") if home and home != "~" else text


def scrub_file(path):
    """Rewrite a finished log with the home folder shown as ~."""
    with open(path, encoding="utf-8", errors="replace") as f:
        text = f.read()
    with open(path, "w", encoding="utf-8") as f:
        f.write(scrub(text))
    return text


def show_cmd(cmd):
    """The command as written to a log, with the home folder shown as ~."""
    home = os.path.expanduser("~")
    return " ".join(("~" + c[len(home):]) if home != "~" and c.startswith(home) else c for c in cmd)


def _private_file(path):
    """Create output exclusively, including in an existing directory."""
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    return os.fdopen(fd, "w", encoding="utf-8", newline="\n")


def run_logged(cmd, log_path):
    with _private_file(log_path) as log:
        log.write("$ " + show_cmd(cmd) + "\n")
        log.flush()
        p = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT)
    return p.returncode, scrub_file(log_path)


def perplexity_cmd(binary, model, text, a, extra=()):
    cmd = [binary, "-m", model, "-f", text, "--chunks", str(a.chunks), "-c", str(a.ctx)]
    if a.threads:
        cmd += ["-t", str(a.threads)]
    if a.ngl is not None:
        cmd += ["-ngl", str(a.ngl)]
    return cmd + list(extra)


def kl_file_estimate(n_vocab, chunks, ctx):
    """Rough size of llama-perplexity's saved logits: about (n_vocab + 5) uint16 per scored token,
    and about half of each chunk is scored. An estimate, used only for the free-disk check."""
    return int(chunks * (ctx - 1 - ctx // 2) * (n_vocab + 5) * 2)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _http(url, payload=None, timeout=REQUEST_TIMEOUT, key=None):
    try:
        return _local_request(url, payload, timeout, key)
    except (ValueError, OSError, http.client.HTTPException, RecursionError) as exc:
        raise LlamaError("could not read a complete JSON response from llama-server") from exc


def _local_request(url, payload, timeout, key):
    """Connect directly to this run's local server. Never follow redirects or use proxies."""
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "http" or parsed.hostname != "127.0.0.1" or not parsed.port:
        raise LlamaError("expected the local llama-server address")
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
    with contextlib.closing(http.client.HTTPConnection("127.0.0.1", parsed.port, timeout=timeout)) as conn:
        data = json.dumps(payload).encode() if payload is not None else None
        conn.request("POST" if payload is not None else "GET", parsed.path, data, headers)
        with conn.getresponse() as resp:
            if resp.status != 200:
                raise LlamaError("llama-server returned HTTP %d" % resp.status)
            obj = json.loads(resp.read().decode("utf-8"), object_pairs_hook=_unique_keys)
            if not isinstance(obj, dict) or obj.get("error"):
                raise LlamaError("llama-server returned an invalid or error response")
            return obj


def assistant_text_only(obj):
    """Reject contradictory metadata even when a plausible answer is also present."""
    return (obj.get("role", "assistant") == "assistant"
            and not any(obj.get(k) for k in ("error", "refusal", "tool_calls", "function_call",
                                               "input_truncated")))


def fits_context(prompt_tokens, decode):
    return (type(prompt_tokens) is int and prompt_tokens > 0
            and prompt_tokens + decode["max_tokens"] <= decode["ctx"])


def completion_metadata_ok(obj):
    """A full reply may omit optional status fields, but cannot be a partial event."""
    status = obj.get("status")
    success = (status is None or (type(status) is int and status == 200)
               or (isinstance(status, str) and status.lower() in
                   ("completed", "succeeded", "success", "ok", "200")))
    return (success and obj.get("incomplete_details") is None and obj.get("delta") is None
            and obj.get("object") != "chat.completion.chunk")


def _detail_minimum(row, field, keys, minimum, live):
    """Bound overlapping subcounts without assuming they form a partition."""
    seen = {}
    for container in (row.get("usage", {}), row):
        details = container.get(field)
        if details is None:
            continue
        if not isinstance(details, dict):
            raise LlamaError("invalid token details")
        for key in keys:
            value = details.get(key)
            if value is None:
                continue
            if type(value) is not int or value < 0 or seen.setdefault(key, value) != value:
                raise LlamaError("invalid or inconsistent token subcount")
            if live and key in ("cached_tokens", "audio_tokens") and value:
                raise LlamaError("unexpected cache or audio count for a text request with caching disabled")
            minimum = max(minimum, value)
    return minimum


def checked_usage(row, has_output, live=False):
    """Check all supplied counts before reducing a server reply or imported answer."""
    usage = row.get("usage", {})
    if not isinstance(usage, dict) or (live and not {"prompt_tokens", "completion_tokens"} <= usage.keys()):
        raise LlamaError("invalid or missing token usage")
    result = {}
    for counts in (usage, row):
        for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
            if key in counts:
                value = counts[key]
                if (type(value) is not int or value < (0 if key == "completion_tokens" else 1)
                        or result.get(key, value) != value):
                    raise LlamaError("invalid or inconsistent token count")
                result[key] = value
    n, m, total = (result.get(k) for k in ("prompt_tokens", "completion_tokens", "total_tokens"))
    prompt_min = _detail_minimum(row, "prompt_tokens_details", ("cached_tokens", "audio_tokens"), 1, live)
    completion_min = _detail_minimum(row, "completion_tokens_details",
                                     ("reasoning_tokens", "audio_tokens", "accepted_prediction_tokens",
                                      "rejected_prediction_tokens"), int(has_output), live)
    if (n is not None and n < prompt_min) or (m is not None and m < completion_min):
        raise LlamaError("insufficient prompt or completion token count")
    if total is not None:
        minimum = (n or prompt_min) + (m if m is not None else completion_min)
        if total < minimum or (n is not None and m is not None and n + m != total):
            raise LlamaError("contradictory usage totals")
    return result


def _chat_answer(r, decode):
    """A valid empty string can be flagged. A missing response cannot be scored."""
    choices = r.get("choices")
    if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
        raise LlamaError("expected one complete choice from llama-server")
    ch = choices[0]
    msg = ch.get("message")
    index = ch.get("index", 0)
    if (not isinstance(msg, dict) or not isinstance(msg.get("content"), str)
            or r.get("object", "chat.completion") != "chat.completion"
            or type(index) is not int or index != 0 or msg.get("audio") is not None
            or ch.get("finish_reason") not in ("length", "stop")
            or not all(assistant_text_only(x) and completion_metadata_ok(x) for x in (r, ch, msg))):
        raise LlamaError("expected a complete assistant text response with stop or length")
    answer, reasoning = msg["content"], msg.get("reasoning_content")
    alias = msg.get("reasoning")
    if reasoning is not None and alias is not None and reasoning != alias:
        raise LlamaError("inconsistent reasoning content")
    for text in (answer, reasoning, alias):
        if text is not None:
            if not isinstance(text, str):
                raise LlamaError("unexpected reasoning content")
            text.encode("utf-8")
    counts = checked_usage(r, bool(answer or reasoning or alias), live=True)
    n, m = counts["prompt_tokens"], counts["completion_tokens"]
    if m > decode["max_tokens"]:
        raise LlamaError("completion exceeds the requested token budget")
    if not fits_context(n, decode):
        raise LlamaError("the prompt and requested token budget exceed the configured prompt context")
    if r.get("truncated") or ch.get("truncated") or msg.get("truncated"):
        raise LlamaError("llama-server truncated its input")
    return {"answer": answer, "reasoning": reasoning or None, "finish_reason": ch["finish_reason"],
            "completion_tokens": m, "prompt_tokens": n}


class LlamaServer(object):
    """One llama-server process on 127.0.0.1 with one slot, for one model file."""

    def __init__(self, binary, model, log_path, ctx, seed, ngl=None, threads=None, template_file=None):
        self.binary, self.model, self.log_path = binary, model, log_path
        self.ctx, self.seed, self.ngl, self.threads, self.template_file = ctx, seed, ngl, threads, template_file
        self.proc = None
        self.base = None
        self.log = None
        self._auth = None
        self._alias = "quantcheck-" + secrets.token_hex(16)
        self._key = secrets.token_hex(32)
        self._template = None
        self._identity = None
        self._reports_ids = None
        self._response_ids = set()

    def cmd(self, port):
        c = [self.binary, "-m", os.path.abspath(self.model), "--host", "127.0.0.1", "--port", str(port), "-c", str(self.ctx),
             "-np", "1", "--no-webui", "--jinja", "--seed", str(self.seed)]
        if self._auth:
            c += ["--alias", self._alias, "--api-key-file", os.path.join(self._auth.name, "key")]
        if self.template_file:
            c += ["--chat-template-file", self.template_file]
        if self.threads:
            c += ["-t", str(self.threads)]
        if self.ngl is not None:
            c += ["-ngl", str(self.ngl)]
        return c

    def start(self):
        try:
            return self._start()
        except BaseException:
            self.stop()
            raise

    def _start(self):
        port = free_port()
        self._auth = tempfile.TemporaryDirectory(prefix="quantcheck-")
        with _private_file(os.path.join(self._auth.name, "key")) as key:
            key.write(self._key + "\n")
        cmd = self.cmd(port)
        self.log = _private_file(self.log_path)
        self.log.write("$ " + show_cmd(cmd) + "\n")
        self.log.flush()
        self.proc = subprocess.Popen(cmd, stdout=self.log, stderr=subprocess.STDOUT)
        self.base = "http://127.0.0.1:%d" % port
        deadline = time.monotonic() + SERVER_START_TIMEOUT
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                code = self.proc.returncode
                raise LlamaError("llama-server exited with code %s while loading %s (see logs/%s)"
                                 % (code, os.path.basename(self.model), os.path.basename(self.log_path)))
            try:
                health = _http(self.base + "/health", timeout=5, key=self._key)
            except (LlamaError, OSError):
                health = {}
            if health.get("status") == "ok":
                self._verify_server()
                return self
            time.sleep(0.5)
        raise LlamaError("llama-server did not become ready within %d s (see logs/%s)"
                         % (SERVER_START_TIMEOUT, os.path.basename(self.log_path)))

    def _verify_server(self):
        props = _http(self.base + "/props", timeout=30, key=self._key)
        path = props.get("model_path")
        if path is not None:
            try:
                if not isinstance(path, str) or not os.path.samefile(path, self.model):
                    raise LlamaError("llama-server reports a different GGUF path")
            except (OSError, ValueError) as exc:
                raise LlamaError("could not verify the served GGUF path") from exc
        if path is None and props.get("model_alias") != self._alias:
            raise LlamaError("could not verify the served GGUF")
        slots = props.get("total_slots")
        if slots is not None and (type(slots) is not int or slots != 1):
            raise LlamaError("expected one llama-server slot")
        self._template = props.get("chat_template")
        if not isinstance(self._template, str) or not self._template.strip():
            raise LlamaError("llama-server did not report a usable chat template")

    def served_template(self):
        return self._template

    def chat(self, prompt, decode):
        msgs = ([{"role": "system", "content": prompt["system"]}] if prompt.get("system") else [])
        msgs.append({"role": "user", "content": prompt["prompt"]})
        payload = {"messages": msgs, "temperature": decode["temperature"], "top_k": decode["top_k"],
                   "seed": decode["seed"], "max_tokens": decode["max_tokens"], "stream": False,
                   "cache_prompt": False}
        if not self.proc or self.proc.poll() is not None:
            raise LlamaError("llama-server stopped before the request")
        r = _http(self.base + "/v1/chat/completions", payload, key=self._key)
        model = r.get("model")
        if model not in (self._alias, self.model, os.path.abspath(self.model), os.path.basename(self.model)):
            raise LlamaError("unexpected served model in the chat response")
        identity = model, r.get("system_fingerprint")
        if self._identity is not None and self._identity != identity:
            raise LlamaError("served model identity changed during the run")
        answer = _chat_answer(r, decode)
        self._check_response_id(r)
        self._identity = identity
        return answer

    def _check_response_id(self, reply):
        # A whole response can be replayed for another task. Equal text alone
        # is legitimate. Independent server processes can restart ID counters.
        present = "id" in reply
        if self._reports_ids is not None and present != self._reports_ids:
            raise LlamaError("invalid or repeated chat response ID")
        if present:
            value = reply["id"]
            if not _single_line(value):
                raise LlamaError("invalid or repeated chat response ID")
            key = hashlib.sha256(value.encode("utf-8")).digest()
            if key in self._response_ids:
                raise LlamaError("invalid or repeated chat response ID")
            self._response_ids.add(key)
        self._reports_ids = present

    def stop(self):
        try:
            if self.proc and self.proc.poll() is None:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
                    self.proc.wait()
        finally:
            try:
                if self.log:
                    self.log.close()
                    self.log = None
                    scrub_file(self.log_path)
            finally:
                if self._auth:
                    self._auth.cleanup()
                    self._auth = None


# ---------------------------------------------------------------- files and reports

def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 24), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_text(s):
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def _input_state(path):
    # A long comparison can overlap a deployment replacing the GGUF or text.
    # Detect ordinary replacement and edits without another multi-GB read.
    st = os.stat(path)
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


def parse_file_arg(arg):
    """LABEL=PATH or PATH. Returns (label or None, path)."""
    if "=" in arg:
        label, path = arg.split("=", 1)
        if label and "/" not in label and os.path.exists(os.path.expanduser(path)):
            return label, os.path.expanduser(path)
    return None, os.path.expanduser(arg)


def assign_labels(entries):
    """entries: [(label or None, path)]. Default label: file name without .gguf; if two clash, the
    parent folder name is used instead."""
    base = lambda p: re.sub(r"\.gguf$", "", os.path.basename(p), flags=re.I)  # noqa: E731
    names = [l or base(p) for l, p in entries]
    clash = {n for n, c in Counter(names).items() if c > 1}
    out = []
    for (l, p), n in zip(entries, names):
        if not l and n in clash:
            n = os.path.basename(os.path.dirname(os.path.abspath(p))) or n
        out.append(n)
    if len(set(out)) != len(out):
        raise PreflightStop("two files would get the same label; name them with LABEL=PATH")
    if not all(_single_line(label) for label in out):
        raise PreflightStop("use nonempty, single-line labels")
    if len({safe(label).casefold() for label in out}) != len(out):
        raise PreflightStop("two labels would overwrite the same log file. Use distinct labels")
    return out


def _jsonsafe(o):
    if isinstance(o, float) and (math.isinf(o) or math.isnan(o)):
        return str(o)
    if isinstance(o, dict):
        return {k: _jsonsafe(v) for k, v in o.items()}
    if isinstance(o, list):
        return [_jsonsafe(v) for v in o]
    return o


def write_json(path, obj):
    with _private_file(path) as f:
        json.dump(_jsonsafe(obj), f, indent=1, sort_keys=False)
        f.write("\n")


def _fence(text):
    n = 3
    for run in re.findall(r"~{3,}", text):
        n = max(n, len(run) + 1)
    return "~" * n


def _fmt_ppl(p):
    if not p:
        return "n/a"
    return "%s ± %s" % (_g(p["ppl"]), _g(p["ppl_se"]))


def _g(x):
    if x is None:
        return "n/a"
    if isinstance(x, float) and (math.isinf(x) or math.isnan(x)):
        return str(x)
    if abs(x) >= 1000:
        return "{:,.1f}".format(x)
    return "%.4g" % x if abs(x) < 1 else "%.4f" % x if abs(x) < 100 else "%.2f" % x


def render_report_md(rep):
    L = ["# quantcheck compare against the reference", ""]
    L.append("quantcheck %s, %s. llama.cpp: %s." % (rep["quantcheck_version"], rep["created_utc"],
                                                   rep["llama_cpp"]["perplexity_version"]))
    s = rep["settings"]
    L.append("Text: `%s` (SHA-256 %s, %d bytes). Perplexity: --chunks %d -c %d%s%s. Threshold: %s times the "
             "reference." % (rep["text"]["name"], rep["text"]["sha256"], rep["text"]["bytes"], s["chunks"], s["ctx"],
                             (" -t %s" % s["threads"]) if s["threads"] else "",
                             (" -ngl %s" % s["ngl"]) if s["ngl"] is not None else "", fmt_threshold(s["threshold"])))
    L += ["", "## Files", "", "| Label | Role | File type | Size (bytes) | SHA-256 | Chat template | imatrix keys |",
          "|---|---|---|---|---|---|---|"]
    for f in [rep["reference"]] + rep["builds"]:
        m = f["meta"]
        L.append("| %s | %s | %s | %s | `%s` | %s | %s |" % (
            f["label"], f["role"], m["file_type"], "{:,}".format(f["size"]), f["sha256"],
            ("yes `%s`" % m["chat_template_sha256"][:12]) if m["has_chat_template"] else "none",
            "yes" if m["imatrix_keys"] else "no"))
    L += ["", "## Pre-flight", ""]
    for w in rep["reference"]["preflight"]["warnings"]:
        L.append("- reference: warning. %s" % w)
    for st in rep["reference"]["preflight"]["stops"]:
        L.append("- reference: STOP. %s" % st)
    for b in rep["builds"]:
        pf = b["preflight"]
        if not (pf["stops"] or pf["warnings"]):
            L.append("- %s: same architecture, tensor shapes and tokenizer as the reference." % b["label"])
        for st in pf["stops"]:
            L.append("- %s: STOP. %s" % (b["label"], st))
        for w in pf["warnings"]:
            L.append("- %s: warning. %s" % (b["label"], w))
        for i in pf["info"]:
            L.append("- %s: %s" % (b["label"], i))
    if rep.get("error"):
        L += ["", "## Stopped", "", rep["error"]]
    if rep["reference"].get("perplexity"):
        L += ["", "## Perplexity", "", "| Build | PPL | Chunks | Ratio to reference | Result |", "|---|---|---|---|---|",
              "| %s (reference) | %s | %s | 1 | |" % (rep["reference"]["label"], _fmt_ppl(rep["reference"]["perplexity"]),
                                                   rep["reference"]["perplexity"]["chunks_scored"])]
        for b in rep["builds"]:
            if b.get("perplexity"):
                result = {True: "flagged (provisional)", False: "not flagged"}.get(b.get("flagged"), "")
                L.append("| %s | %s | %s | %s | %s |" % (b["label"], _fmt_ppl(b["perplexity"]),
                                                        b["perplexity"]["chunks_scored"], fmt_ratio(b.get("ratio")),
                                                        result))
        L.append("")
        for b in rep["builds"]:
            if b.get("wording"):
                L.append("**%s.** %s" % (b["label"], b["wording"]))
                L.append("")
    if any(b.get("kl") for b in rep["builds"]):
        L += ["## KL divergence against the reference", "", KL_LABEL, "",
              "| Build | Mean KLD | Median KLD | 99.9% KLD | Max KLD | Same top token |", "|---|---|---|---|---|---|"]
        for b in rep["builds"]:
            k = b.get("kl")
            if k:
                L.append("| %s | %s | %s | %s | %s | %s%% |" % (b["label"], _g(k["mean_kld"]), _g(k["median_kld"]),
                                                              _g(k["p99_9_kld"]), _g(k["max_kld"]),
                                                              _g(k["same_top_p_percent"])))
        if rep.get("kl_logits"):
            L.append("")
            L.append("Reference logits file: %s bytes (estimate before the run: %s), %s." % (
                "{:,}".format(rep["kl_logits"]["bytes"]) if rep["kl_logits"].get("bytes") is not None else "n/a",
                "{:,}".format(rep["kl_logits"]["estimate_bytes"]), rep["kl_logits"]["kept"] and "kept" or "deleted"))
        L.append("")
    pr = rep.get("prompts")
    if pr and not rep.get("error"):
        if pr.get("checks_skipped"):
            L += ["The input includes functional checks. Run text_screen.py separately to score them.", ""]
        L += ["## Side-by-side answers", "", PROMPT_FLAG_LABEL, "",
              "%d prompts, decode: temperature %s, top-k %s, seed %s, at most %s new tokens, context %s. "
              "Answers and prompts are in side_by_side.md and answers.jsonl, not here." % (
                  pr["n_prompts"], pr["decode"]["temperature"], pr["decode"]["top_k"], pr["decode"]["seed"],
                  pr["decode"]["max_tokens"], pr["decode"]["ctx"]), "",
              "| Build | Prompts flagged | empty | hit_cap | repetition | short | Token-cap share | Mean rep6 | Paper's code-model rule (either at 0.3 or above) | Same answer as reference |",
              "|---|---|---|---|---|---|---|---|---|---|"]
        for b in [rep["reference"]] + rep["builds"]:
            ps = b.get("prompt_summary")
            if not ps:
                continue
            fc = ps.get("flag_counts", {})
            L.append("| %s | %s | %s | %s | %s | %s | %.2f | %.3f | %s | %s |" % (
                b["label"] + (" (reference)" if b["role"] == "reference" else ""),
                ps.get("n_flagged", "") if b["role"] != "reference" else "",
                fc.get("empty", ""), fc.get("hit_cap", ""), fc.get("repetition", ""), fc.get("short", ""),
                ps["cap_share"], ps["rep6_mean"], "yes" if ps["paper_rule"] else "no",
                ("%d of %d" % (ps["same_as_reference"], pr["n_prompts"])) if b["role"] != "reference" else ""))
        L.append("")
        for b in [rep["reference"]] + rep["builds"]:
            for n in b.get("notes", []):
                L.append("- %s: %s" % (b["label"], n))
        if any(b.get("notes") for b in [rep["reference"]] + rep["builds"]):
            L.append("")
        if rep["settings"]["fail_on_prompt_flags"]:
            L += ["Prompt flags affect the exit code. The perplexity table reports that measurement alone.", ""]
            for b in rep["builds"]:
                if b.get("gates_failed"):
                    L.append("- %s failed %s" % (b["label"], ", ".join(b["gates_failed"])))
            L.append("")
        L.append(PRIVACY_TEXT)
        L.append("")
    L += ["## What the paper does and does not support", ""] + ["- " + t for t in PAPER_SUPPORT] + [""]
    L.append("Exit code: %d." % rep["exit_code"])
    return "\n".join(L) + "\n"


def render_side_by_side(rep, prompts, answers):
    labels = [rep["reference"]["label"]] + [b["label"] for b in rep["builds"]]
    L = ["# Side-by-side answers", "", PRIVACY_TEXT, "", PROMPT_FLAG_LABEL, "",
         "Builds: %s (reference), %s. Greedy decoding (temperature %s, top-k %s, seed %s), at most %s new tokens." % (
             labels[0], ", ".join(labels[1:]), rep["prompts"]["decode"]["temperature"],
             rep["prompts"]["decode"]["top_k"], rep["prompts"]["decode"]["seed"],
             rep["prompts"]["decode"]["max_tokens"]), ""]
    for p in report_order(prompts):
        L.append("## %s%s" % (p["id"], (" [%s]" % p["tag"]) if p.get("tag") else ""))
        L.append("")
        if p.get("system"):
            L.append("System:")
            L.append("")
            fs = _fence(p["system"])
            L += [fs, p["system"], fs, ""]
        L.append("Prompt:")
        L.append("")
        fp = _fence(p["prompt"])
        L += [fp, p["prompt"], fp, ""]
        for lab in labels:
            a = answers.get((p["id"], lab))
            if a is None:
                continue
            head = "### %s%s" % (lab, " (reference)" if lab == labels[0] else "")
            meta = "finish: %s, %s tokens, %d words, rep6 %.3f" % (a["finish_reason"], a["completion_tokens"],
                                                                  a["features"]["words"], a["features"]["rep6_share"])
            if a.get("flags"):
                meta += ". FLAGS: " + ", ".join(a["flags"])
            L += [head, "", meta, ""]
            fa = _fence(a["answer"])
            L += [fa, a["answer"], fa, ""]
    return "\n".join(L) + "\n"


# ---------------------------------------------------------------- main flow

class _SingleValue(argparse.Action):
    """Keep a later CI argument from overriding an explicit input or policy."""
    def __call__(self, parser, namespace, values, option_string=None):
        # The first explicit value can equal the default. Track it per parse.
        seen = vars(namespace).setdefault("_specified", set())
        if self.dest in seen and getattr(namespace, self.dest) != values:
            raise argparse.ArgumentError(self, "conflicting values")
        seen.add(self.dest)
        setattr(namespace, self.dest, values)


def build_parser():
    ap = argparse.ArgumentParser(allow_abbrev=False, description="Compare quantized GGUF builds with their fp16/bf16 reference "
                                             "(quantcheck %s)." % VERSION)
    single = partial(ap.add_argument, action=_SingleValue)
    single("--reference", required=True, help="unquantized reference GGUF (F16, BF16 or F32), PATH or LABEL=PATH")
    ap.add_argument("--quantized", required=True, action="append", help="quantized GGUF; repeat for several")
    single("--text", required=True, help="plain-text file for perplexity (e.g. wikitext-2-raw/wiki.test.raw)")
    single("--out-dir", required=True, help="report folder; must be new or empty")
    single("--llama-bin", help="folder with the llama.cpp binaries (default: $LLAMA_CPP_BIN, then PATH)")
    single("--chunks", type=int, default=DEFAULT_CHUNKS)
    single("--ctx", type=int, default=DEFAULT_CTX)
    single("--threads", type=int)
    single("--ngl", help="GPU layers for llama.cpp (-ngl); default: llama.cpp's own")
    single("--threshold", type=float, default=DEFAULT_THRESHOLD,
           help="flag a build at or above this many times the reference perplexity (default 10)")
    ap.add_argument("--allow-reference-type", action="store_true",
                    help="run even if the reference is not an unquantized file")
    ap.add_argument("--kl", action="store_true", help="also report KL divergence against the reference")
    single("--logits-dir", help="where the reference logits file goes (default: the out-dir)")
    ap.add_argument("--keep-logits", action="store_true")
    ap.add_argument("--share-only", action="store_true",
                    help="retain only aggregate summary.json and print it without identifiers")
    single("--prompts", help="prompts file (JSONL with prompt/id/system/tag, or one prompt per line)")
    single("--chat-template-file", help="Jinja chat template used for every build instead of the files' own")
    single("--max-tokens", type=int, default=DECODE_DEFAULTS["max_tokens"])
    single("--prompt-ctx", type=int, default=DECODE_DEFAULTS["ctx"])
    single("--seed", type=int, default=DECODE_DEFAULTS["seed"])
    ap.add_argument("--fail-on-prompt-flags", action="store_true",
                    help="exit 1 if any prompt flag is raised (off by default: the flags are untested on chat models)")
    return ap


def run_perplexity(files, rep, ref_entry, ppl_bin, logits, a, out):
    ref = files[0]
    for f, e in zip(files, [ref_entry] + rep["builds"]):
        extra = ["--kl-divergence-base", logits] if (logits and f is ref) else []
        print("perplexity: %s" % f["label"], flush=True)
        rc, log = run_logged(perplexity_cmd(ppl_bin, f["path"], a.text, a, extra),
                             os.path.join(out, "logs", "%s.perplexity.log" % safe(f["label"])))
        if rc != 0:
            try:
                parse_perplexity_log(log)
            except LlamaError as pe:
                raise LlamaError("llama-perplexity failed on %s (exit %d): %s" % (f["label"], rc, pe))
            raise LlamaError("llama-perplexity failed on %s (exit %d)" % (f["label"], rc))
        e["perplexity"] = parse_perplexity_log(log)
        p = e["perplexity"]
        chunks = _CHUNK_VAL_RE.findall(log)
        if (p["n_chunks"] != a.chunks or p["n_ctx"] != a.ctx or len(chunks) != a.chunks
                or any(int(idx) != i or not math.isfinite(float(value)) or float(value) < 1
                       for i, (idx, value) in enumerate(chunks, 1))):
            raise LlamaError("%s scored %d chunks. Expected %d consecutive chunks at context %d. "
                             "Check the input length and --chunks." % (
                                 f["label"], p["chunks_scored"], a.chunks, a.ctx))
        if (len(_FINAL_RE.findall(log)) != 1 or not math.isfinite(p["ppl"]) or p["ppl"] < 1
                or not math.isfinite(p["ppl_se"]) or p["ppl_se"] < 0):
            raise LlamaError("invalid or ambiguous final perplexity estimate for %s" % f["label"])
    rp = ref_entry["perplexity"]
    for b in rep["builds"]:
        b["ratio"] = b["perplexity"]["ppl"] / rp["ppl"]


def run_kl(files, rep, ppl_bin, logits, a, out):
    rep["kl_logits"]["bytes"] = os.path.getsize(logits) if os.path.exists(logits) else None
    if not rep["kl_logits"]["bytes"]:
        raise LlamaError("llama-perplexity did not write reference logits")
    for f, b in zip(files[1:], rep["builds"]):
        print("kl divergence: %s" % f["label"], flush=True)
        rc, log = run_logged(perplexity_cmd(ppl_bin, f["path"], a.text, a,
                                            ["--kl-divergence-base", logits, "--kl-divergence"]),
                             os.path.join(out, "logs", "%s.kl.log" % safe(f["label"])))
        if rc != 0:
            raise LlamaError("llama-perplexity --kl-divergence failed on %s (exit %d)" % (f["label"], rc))
        b["kl_sections"] = parse_kl_log(log)
        summary = kl_summary(b["kl_sections"])
        if (any(v is None or not math.isfinite(v) for v in summary.values())
                or not 0 <= summary["same_top_p_percent"] <= 100):
            raise LlamaError("incomplete or invalid KL statistics for %s" % f["label"])
        b["kl"] = summary


def _summary(rep):
    """Keep only fixed keys, validated counts, numeric estimates and decisions."""
    data = {"tool": rep["tool"], "quantcheck_version": VERSION, "share_only": True,
            "exit_code": rep["exit_code"], "functional_checks_performed": False}
    if rep["exit_code"] not in (EXIT_OK, EXIT_FLAGGED):
        return data
    data.update({"threshold": rep["settings"]["threshold"],
                 "prompt_flags_affect_exit": rep["settings"]["fail_on_prompt_flags"],
                 "n_prompts": rep.get("prompts", {}).get("n_prompts", 0), "builds": []})
    for entry in [rep["reference"]] + rep["builds"]:
        item = {"perplexity": entry["perplexity"], "warning_count": len(entry["preflight"]["warnings"])
                + len(entry.get("notes", []))}
        if "prompt_summary" in entry:
            item["prompt_summary"] = {key: value for key, value in entry["prompt_summary"].items()
                                      if key in ("cap_share", "rep6_mean", "paper_rule", "empty",
                                                 "n_flagged", "flag_counts", "same_as_reference")}
        if entry["role"] == "reference":
            data["reference"] = item
        else:
            item.update(ratio=entry["ratio"], flagged=entry["flagged"],
                        gate_failed=entry["gate_failed"], gates_failed=entry["gates_failed"])
            if "kl" in entry:
                item["kl"] = entry["kl"]
            data["builds"].append(item)
    return data


def run(argv):
    if "--share-only" not in argv:
        return _dispatch(argv)
    if "--help" in argv or "-h" in argv:
        build_parser().print_help()
        return 0
    # Progress and error messages may include a user-supplied label or path.
    # Only emit the explicitly selected aggregate, even if parsing failed.
    public = {}
    try:
        with open(os.devnull, "w") as sink, contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
            code = _dispatch(argv, public)
    except SystemExit:
        code = EXIT_PREFLIGHT
    except Exception:
        code = EXIT_LLAMA
    if public.get("exit_code") != code:
        public = {"tool": "quantcheck compare_fp16", "share_only": True, "exit_code": code}
    print(json.dumps(public, allow_nan=False))
    return code


def _dispatch(argv, public=None):
    ap = build_parser()
    a = ap.parse_args(argv)
    if not math.isfinite(a.threshold) or a.threshold <= 1:
        ap.error("--threshold must be above 1 (times the reference perplexity)")
    if a.chunks < 1 or a.ctx < 16 or a.max_tokens < 1 or a.prompt_ctx < 16:
        ap.error("--chunks and --max-tokens must be at least 1, --ctx and --prompt-ctx at least 16")
    if a.prompts and a.max_tokens >= a.prompt_ctx:
        ap.error("--max-tokens must leave room for prompt tokens in --prompt-ctx")
    if a.threads is not None and a.threads < 1:
        ap.error("--threads must be positive")
    if (a.fail_on_prompt_flags or a.chat_template_file) and not a.prompts:
        ap.error("--fail-on-prompt-flags and --chat-template-file require --prompts")
    if (a.keep_logits or a.logits_dir) and not a.kl:
        ap.error("--keep-logits and --logits-dir require --kl")
    if a.share_only and a.keep_logits:
        ap.error("--share-only cannot keep logits")
    out = os.path.abspath(os.path.expanduser(a.out_dir))
    try:
        os.makedirs(out, mode=0o700, exist_ok=True)
        if os.path.islink(out) or os.listdir(out):
            raise PreflightStop("choose a new or empty output directory")
        if not a.share_only:
            os.mkdir(os.path.join(out, "logs"), 0o700)
    except (OSError, PreflightStop) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return EXIT_PREFLIGHT
    try:
        if a.share_only:
            with tempfile.TemporaryDirectory(prefix="quantcheck-") as scratch:
                os.mkdir(os.path.join(scratch, "logs"), 0o700)
                code = _compare(a, scratch, public)
            write_json(os.path.join(out, "summary.json"), public)
            return code
        return _compare(a, out)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print("error: could not complete comparison: %s" % exc, file=sys.stderr)
        return EXIT_LLAMA


def _compare(a, out, public=None):
    rep = {"tool": "quantcheck compare_fp16", "quantcheck_version": VERSION,
           "created_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "host": {"system": platform.system(), "release": platform.release(), "machine": platform.machine()},
           "llama_cpp": {}, "settings": {"chunks": a.chunks, "ctx": a.ctx, "threads": a.threads, "ngl": a.ngl,
                                         "threshold": a.threshold, "kl": a.kl, "note_above_ratio": NOTE_ABOVE,
                                         "fail_on_prompt_flags": a.fail_on_prompt_flags},
           "text": None, "reference": None, "builds": [], "exit_code": None}

    def finish(code, error=None):
        rep["exit_code"] = code
        if error:
            rep["error"] = scrub(error)
            print("error: " + error, file=sys.stderr)
        if public is not None:
            public.update(_summary(rep))
            return code
        if rep["reference"] is not None:
            with _private_file(os.path.join(out, "report.md")) as f:
                f.write(render_report_md(rep))
        write_json(os.path.join(out, "report.json"), rep)
        return code

    try:
        ref_arg = parse_file_arg(a.reference)
        q_args = [parse_file_arg(q) for q in a.quantized]
        labels = assign_labels([ref_arg] + q_args)
        for _, p in [ref_arg] + q_args + [(None, a.text)]:
            if not os.path.isfile(p):
                print("error: file not found: %s" % p, file=sys.stderr)
                raise PreflightStop("file not found: %s" % os.path.basename(p))
        inputs = {path: _input_state(path) for _, path in [ref_arg] + q_args + [(None, a.text)]}
        template_text = None
        if a.chat_template_file:
            if not os.path.isfile(a.chat_template_file):
                raise PreflightStop("chat template file not found: %s" % os.path.basename(a.chat_template_file))
            inputs[a.chat_template_file] = _input_state(a.chat_template_file)
            with open(a.chat_template_file, encoding="utf-8", newline="") as tf:
                template_text = tf.read()
            if not template_text.strip():
                raise PreflightStop("the requested chat template is empty")
        if not os.path.getsize(a.text):
            raise PreflightStop("the perplexity text is empty")
        prompts = load_prompts(a.prompts) if a.prompts else None
    except (PreflightStop, OSError, UnicodeError) as e:
        return finish(EXIT_PREFLIGHT, str(e))

    def verify_inputs():
        if any(_input_state(path) != state for path, state in inputs.items()):
            raise LlamaError("A model, template or text file changed during comparison. Rerun with fixed inputs.")

    ppl_bin = find_binary("llama-perplexity", a.llama_bin)
    srv_bin = find_binary("llama-server", a.llama_bin) if prompts else None
    if not ppl_bin or (prompts and not srv_bin):
        return finish(EXIT_PREFLIGHT, "llama.cpp binaries not found (need llama-perplexity%s). Pass --llama-bin DIR "
                      "or set LLAMA_CPP_BIN." % (" and llama-server" if prompts else ""))
    rep["llama_cpp"] = {"perplexity_version": llama_version(ppl_bin),
                        "server_version": llama_version(srv_bin) if srv_bin else None}

    rep["text"] = {"name": os.path.basename(a.text), "sha256": sha256_file(a.text), "bytes": os.path.getsize(a.text)}

    # 1. Pre-flight (headers only).
    print("pre-flight: reading GGUF headers", flush=True)
    files = []
    try:
        for (lab, p), label, role in zip([ref_arg] + q_args, labels, ["reference"] + ["quantized"] * len(q_args)):
            h = gguf_meta.read_header(p)
            files.append({"label": label, "role": role, "path": p, "header": h, "meta": gguf_meta.summarize(h)})
    except (ValueError, TypeError, RecursionError) as e:
        return finish(EXIT_PREFLIGHT, "could not read a GGUF header: %s" % e)
    except OSError as e:
        return finish(EXIT_PREFLIGHT, "could not read %s: %s" % (os.path.basename(e.filename or ""), e.strerror))
    ref = files[0]
    rs, rw = check_reference(ref["meta"], a.allow_reference_type)
    if prompts and not ref["meta"]["has_chat_template"] and not a.chat_template_file:
        rs.append("--prompts needs a chat template: the reference has none. Pass --chat-template-file.")
    ref_entry = {"label": ref["label"], "role": "reference", "name": os.path.basename(ref["path"]),
                 "size": os.path.getsize(ref["path"]), "sha256": None, "meta": ref["meta"],
                 "preflight": {"stops": rs, "warnings": rw, "info": []}}
    rep["reference"] = ref_entry
    stop = bool(rs)
    for f in files[1:]:
        pf = check_pair(ref["header"], ref["meta"], f["header"], f["meta"], need_template=bool(prompts),
                        template_file=a.chat_template_file)
        stop = stop or bool(pf["stops"])
        rep["builds"].append({"label": f["label"], "role": "quantized", "name": os.path.basename(f["path"]),
                              "size": os.path.getsize(f["path"]), "sha256": None, "meta": f["meta"], "preflight": pf})
    print("pre-flight: hashing files", flush=True)
    digests = set()
    for f, e in zip(files, [ref_entry] + rep["builds"]):
        e["sha256"] = sha256_file(f["path"])
        if e["sha256"] in digests:
            e["preflight"]["stops"].append("Two build inputs contain the same GGUF bytes.")
            stop = True
        digests.add(e["sha256"])
    if stop:
        return finish(EXIT_PREFLIGHT, "pre-flight stopped the comparison; see the STOP lines in report.md")

    logits = None
    if a.kl:
        n_vocab = ref["meta"]["n_vocab"] or 0
        est = kl_file_estimate(n_vocab, a.chunks, a.ctx)
        ldir = os.path.abspath(os.path.expanduser(a.logits_dir)) if a.logits_dir else out
        os.makedirs(ldir, mode=0o700, exist_ok=True)
        free = shutil.disk_usage(ldir).free
        rep["kl_logits"] = {"estimate_bytes": est, "free_bytes_before": free, "kept": bool(a.keep_logits)}
        if free < est * 1.1 + (512 << 20):
            return finish(EXIT_PREFLIGHT, "--kl needs about %.1f GB for the reference logits (estimate) but the "
                          "logits folder has %.1f GB free. Use --logits-dir on a larger disk, or fewer --chunks."
                          % (est / 1e9, free / 1e9))
        logits = os.path.join(ldir, "reference_logits.bin")
        try:
            with _private_file(logits) as reserve:
                reserved = os.fstat(reserve.fileno())
        except OSError:
            return finish(EXIT_PREFLIGHT, "cannot create a new reference_logits.bin. Choose an unused logits directory")

    # 2. Perplexity, then 3. KL divergence. The logits file is removed however these end.
    try:
        try:
            verify_inputs()
            run_perplexity(files, rep, ref_entry, ppl_bin, logits, a, out)
            verify_inputs()
        except (LlamaError, OSError, ValueError) as e:
            return finish(EXIT_LLAMA, str(e))
        for b in rep["builds"]:
            b["flagged"], b["wording"] = judge(b["ratio"], a.threshold, ref["meta"]["file_type"], bool(prompts))
        if logits:
            try:
                run_kl(files, rep, ppl_bin, logits, a, out)
                verify_inputs()
            except (LlamaError, OSError, ValueError) as e:
                return finish(EXIT_LLAMA, str(e))
    finally:
        if (logits and not a.keep_logits and os.path.lexists(logits)
                and os.path.samestat(reserved, os.lstat(logits))):
            os.remove(logits)

    # 4. Side-by-side answers.
    answers = {}
    if prompts:
        decode = {"temperature": DECODE_DEFAULTS["temperature"], "top_k": DECODE_DEFAULTS["top_k"],
                  "seed": a.seed, "max_tokens": a.max_tokens, "ctx": a.prompt_ctx}
        rep["prompts"] = {"n_prompts": len(prompts), "decode": decode,
                          "chat_template_file_sha256": sha256_text(template_text) if template_text else None,
                          "items": [{"id": p["id"], "tag": p["tag"], "prompt_sha256": sha256_text(p["prompt"]),
                                     "system_sha256": sha256_text(p["system"]) if p.get("system") else None}
                                    for p in prompts]}
        if any(p.get("has_checks") for p in prompts):
            rep["prompts"]["checks_skipped"] = True
            print("Functional checks require a separate text_screen.py run.", file=sys.stderr)
        try:
            for f, e in zip(files, [ref_entry] + rep["builds"]):
                print("prompts: %s" % f["label"], flush=True)
                srv = LlamaServer(srv_bin, f["path"], os.path.join(out, "logs", "%s.server.log" % safe(f["label"])),
                                  a.prompt_ctx, a.seed, a.ngl, a.threads, a.chat_template_file)
                try:
                    srv.start()
                    verify_inputs()
                    served = srv.served_template()
                    e["served_chat_template_sha256"] = sha256_text(served) if served else None
                    note = check_served_template(served, template_text or gguf_meta.chat_template(f["header"]),
                                                 "the --chat-template-file" if template_text else "the file's own",
                                                 os.path.join(out, "logs"), f["label"])
                    if note:
                        e.setdefault("notes", []).append(note)
                    if template_text and (not served or served.rstrip("\r\n") != template_text.rstrip("\r\n")):
                        raise LlamaError("the server did not apply the requested chat template")
                    for p in prompts:
                        r = srv.chat(p, decode)
                        if not fits_context(r["prompt_tokens"], decode):
                            raise LlamaError("insufficient context for the requested token budget")
                        if (e is not ref_entry and
                                e["served_chat_template_sha256"] == ref_entry["served_chat_template_sha256"]):
                            reference = answers[(p["id"], ref_entry["label"])]
                            if r["prompt_tokens"] != reference["prompt_tokens"]:
                                raise LlamaError("different prompt token counts with the same served template")
                        r["features"] = answer_features(r["answer"], r["finish_reason"])
                        answers[(p["id"], f["label"])] = r
                    verify_inputs()
                finally:
                    srv.stop()
        except (LlamaError, OSError, ValueError) as ex:
            return finish(EXIT_LLAMA, "prompt stage failed: %s" % ex)
        summarize_prompts(rep, prompts, answers)
        if not a.share_only:
            path = os.path.join(out, "answers.jsonl")
            with _private_file(path) as fo:
                for p in prompts:
                    for lab in [ref_entry["label"]] + [b["label"] for b in rep["builds"]]:
                        r = answers[(p["id"], lab)]
                        fo.write(json.dumps({"id": p["id"], "tag": p["tag"], "build": lab, "system": p["system"],
                                             "prompt": p["prompt"], "answer": r["answer"], "reasoning": r["reasoning"],
                                             "finish_reason": r["finish_reason"], "prompt_tokens": r["prompt_tokens"],
                                             "completion_tokens": r["completion_tokens"],
                                             "features": r["features"], "flags": r.get("flags", [])},
                                            ensure_ascii=True) + "\n")
            rep["answers_sha256"] = sha256_file(path)
            rep["answers_count"] = len(answers)
            with _private_file(os.path.join(out, "side_by_side.md")) as fo:
                fo.write(render_side_by_side(rep, prompts, answers))

    for b in rep["builds"]:
        gates = ["perplexity_threshold"] if b["flagged"] else []
        if a.fail_on_prompt_flags and b.get("prompt_summary", {}).get("n_flagged"):
            gates.append("prompt_flags")
        b["gates_failed"], b["gate_failed"] = gates, bool(gates)
        line = "%s: perplexity %s times the reference, %s" % (
            b["label"], fmt_ratio(b["ratio"]), "flagged (provisional)" if b["flagged"] else "not flagged (not a pass)")
        ps = b.get("prompt_summary")
        if ps is not None:
            line += ", prompt flags on %d of %d prompts" % (ps["n_flagged"], len(prompts))
        if "prompt_flags" in gates:
            line += ", prompt gate failed"
        print(line, flush=True)
    if prompts:
        print(PRIVACY_TEXT, flush=True)
    return finish(EXIT_FLAGGED if any(b["gate_failed"] for b in rep["builds"]) else EXIT_OK)


def check_served_template(served, expected, source, log_dir, label):
    """Save the template llama-server reports and return a note if it differs from the expected one."""
    if served is None:
        return "llama-server did not report the chat template it serves."
    name = "%s.served_chat_template.jinja" % safe(label)
    with _private_file(os.path.join(log_dir, name)) as f:
        f.write(served)
    if expected is not None and served != expected:
        return ("llama-server reports a chat template that differs from %s (SHA-256 %s against %s). The answers "
                "come from the served template. Its text is in logs/%s."
                % (source, sha256_text(served)[:12], sha256_text(expected)[:12], name))
    return None


def summarize_prompts(rep, prompts, answers):
    ref_label = rep["reference"]["label"]
    for e in [rep["reference"]] + rep["builds"]:
        rows = [answers[(p["id"], e["label"])] for p in prompts]
        summ = {"cap_share": round(sum(r["features"]["hit_cap"] for r in rows) / len(rows), 3),
                "rep6_mean": round(sum(r["features"]["rep6_share"] for r in rows) / len(rows), 3)}
        summ["paper_rule"] = summ["cap_share"] >= 0.3 or summ["rep6_mean"] >= 0.3
        if e["role"] == "reference":
            summ["empty"] = sum(r["features"]["empty"] for r in rows)
        else:
            counts = Counter()
            n_flagged = 0
            same = 0
            per = {}
            for p, r in zip(prompts, rows):
                refr = answers[(p["id"], ref_label)]
                r["flags"] = prompt_flags(r["features"], refr["features"])
                counts.update(r["flags"])
                n_flagged += bool(r["flags"])
                same += r["answer"] == refr["answer"]
                if r["flags"]:
                    per[p["id"]] = r["flags"]
            summ.update({"n_flagged": n_flagged, "flag_counts": dict(counts), "same_as_reference": same,
                         "flags_by_prompt_id": per})
        e["prompt_summary"] = summ


def safe(label):
    return re.sub(r"[^A-Za-z0-9._-]+", "_", label)


def main():
    sys.exit(run(sys.argv[1:]))


if __name__ == "__main__":
    main()
