"""Tests for harness/gguf_meta.py and harness/compare_fp16.py (quantcheck v3.6).

Standard library only; no model or llama.cpp needed. Perplexity parsing is tested on the real
llama-perplexity logs released in rerun-2026-10/ppl/ (llama.cpp 620d222). The whole command runs
against stand-in llama-perplexity and llama-server scripts that replay recorded output, and against
small GGUF headers written by the tests. Run from the repository root:
    python3 -m unittest discover -s tests -v
"""
import contextlib, glob, io, json, os, re, struct, sys, tempfile, textwrap, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "harness"))
import audit  # noqa: E402
import compare_fp16 as cf  # noqa: E402
import gguf_meta  # noqa: E402

PPL_DIR = os.path.join(ROOT, "rerun-2026-10", "ppl")
EXAMPLE_DIR = os.path.join(ROOT, "examples", "compare")
KL_FIXTURE = os.path.join(EXAMPLE_DIR, "llama3.2-1b-instruct", "logs", "q2_K.kl.log")


# ---------------------------------------------------------------- tiny GGUF writer

def _s(x):
    b = x.encode("utf-8")
    return struct.pack("<Q", len(b)) + b


_FMT = {0: "B", 1: "b", 2: "H", 3: "h", 4: "I", 5: "i", 6: "f", 7: "?", 10: "Q", 11: "q", 12: "d"}


def _val(t, v):
    if t in _FMT:
        return struct.pack("<" + _FMT[t], v)
    if t == 8:
        return _s(v)
    if t == 9:
        at, items = v
        return struct.pack("<IQ", at, len(items)) + b"".join(_val(at, i) for i in items)
    raise ValueError(t)


def write_gguf(path, kv, tensors, version=3):
    """kv: [(key, type, value)]; tensors: [(name, shape, ggml_type_id)]. No tensor data is written."""
    out = [b"GGUF", struct.pack("<IQQ", version, len(tensors), len(kv))]
    for k, t, v in kv:
        out += [_s(k), struct.pack("<I", t), _val(t, v)]
    off = 0
    for name, shape, typ in tensors:
        out += [_s(name), struct.pack("<I", len(shape)), b"".join(struct.pack("<Q", d) for d in shape),
                struct.pack("<IQ", typ, off)]
        off += 32
    with open(path, "wb") as f:
        f.write(b"".join(out))


VOCAB = ["<tok%d>" % i for i in range(100)]
MERGES = ["a b", "c d"] * 40
TEMPLATE = "{% for m in messages %}{{ m['content'] }}{% endfor %}"


def model_kv(file_type=1, arch="llama", tokens=None, bos=1, eos=2, template=TEMPLATE, pre="llama-bpe", extra=()):
    kv = [("general.architecture", 8, arch), ("general.name", 8, "tiny"), ("general.file_type", 4, file_type),
          ("tokenizer.ggml.model", 8, "gpt2"), ("tokenizer.ggml.pre", 8, pre),
          ("tokenizer.ggml.tokens", 9, (8, tokens or VOCAB)), ("tokenizer.ggml.merges", 9, (8, MERGES)),
          ("tokenizer.ggml.bos_token_id", 4, bos), ("tokenizer.ggml.eos_token_id", 4, eos)]
    if template is not None:
        kv.append(("tokenizer.chat_template", 8, template))
    return kv + list(extra)


def model_tensors(weight_type=1, extra=(), shape=(64, 100)):
    return [("token_embd.weight", list(shape), weight_type), ("blk.0.attn_q.weight", [64, 64], weight_type),
            ("blk.0.attn_norm.weight", [64], 0), ("output_norm.weight", [64], 0)] + list(extra)


class TempDirCase(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = self._td.name

    def tearDown(self):
        self._td.cleanup()

    def gguf(self, name, kv=None, tensors=None):
        p = os.path.join(self.tmp, name)
        write_gguf(p, kv if kv is not None else model_kv(), tensors if tensors is not None else model_tensors())
        return p


# ---------------------------------------------------------------- gguf_meta

class GGUFMetaTests(TempDirCase):
    def test_all_value_types_round_trip(self):
        kv = [("u8", 0, 7), ("i8", 1, -7), ("u16", 2, 700), ("i16", 3, -700), ("u32", 4, 70000),
              ("i32", 5, -70000), ("f32", 6, 1.5), ("b", 7, True), ("s", 8, "héllo"), ("u64", 10, 1 << 40),
              ("i64", 11, -(1 << 40)), ("f64", 12, 2.25), ("arr", 9, (4, [1, 2, 3])),
              ("long", 9, (8, ["x%d" % i for i in range(65)]))]
        p = self.gguf("v.gguf", kv=kv, tensors=[])
        h = gguf_meta.read_header(p)
        self.assertEqual(h["version"], 3)
        got = h["kv"]
        for k, _, v in kv[:-2]:
            self.assertEqual(got[k], v, k)
        self.assertEqual(got["arr"], [1, 2, 3])
        self.assertIsInstance(got["long"], gguf_meta.LongArray)
        self.assertEqual(got["long"].n, 65)
        self.assertEqual(got["long"], gguf_meta._list_hash(["x%d" % i for i in range(65)]))

    def test_summary_fields(self):
        imat = [("quantize.imatrix.file", 8, "domain.imatrix"), ("quantize.imatrix.chunks_count", 5, 100)]
        p = self.gguf("q.gguf", kv=model_kv(file_type=15, extra=imat),
                      tensors=model_tensors(weight_type=12))
        s = gguf_meta.summarize(gguf_meta.read_header(p))
        self.assertEqual(s["file_type"], "Q4_K_M")
        self.assertEqual(s["architecture"], "llama")
        self.assertEqual(s["n_tensors"], 4)
        self.assertEqual(s["tensor_types"], {"F32": 2, "Q4_K": 2})
        self.assertEqual(s["n_vocab"], 100)
        self.assertTrue(s["has_chat_template"])
        self.assertEqual(s["special_tokens"], {"bos_token_id": 1, "eos_token_id": 2})
        self.assertEqual(s["imatrix_keys"], {"quantize.imatrix.chunks_count": 100,
                                             "quantize.imatrix.file": "domain.imatrix"})
        # A short token list (kept in full) hashes the same as a long one read as LongArray.
        self.assertEqual(s["tokens_sha256"], gguf_meta._list_hash(VOCAB).sha256)

    def test_bad_files(self):
        p = os.path.join(self.tmp, "bad.gguf")
        with open(p, "wb") as f:
            f.write(b"GGML" + b"\0" * 40)
        with self.assertRaises(gguf_meta.GGUFError):
            gguf_meta.read_header(p)
        good = self.gguf("good.gguf")
        with open(good, "rb") as f:
            data = f.read()
        with open(p, "wb") as f:
            f.write(data[:60])
        with self.assertRaises(gguf_meta.GGUFError):
            gguf_meta.read_header(p)


# ---------------------------------------------------------------- perplexity logs and wording

def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def recorded():
    return {os.path.basename(p)[:-4]: cf.parse_perplexity_log(read(p))
            for p in sorted(glob.glob(os.path.join(PPL_DIR, "*.log")))}


class PerplexityLogTests(unittest.TestCase):
    def test_all_recorded_logs_parse(self):
        v = recorded()
        self.assertEqual(len(v), 30)
        for name, r in v.items():
            self.assertEqual((r["n_chunks"], r["n_ctx"], r["chunks_scored"]), (20, 512, 20), name)
            self.assertGreater(r["ppl_se"], 0, name)
        self.assertEqual(v["qwen3b-F16"]["ppl"], 11.5495)
        self.assertEqual(v["qwen3b-lib-q2_K"]["ppl"], 66391.4767)
        self.assertEqual(v["phi35-F16"]["ppl"], 6.9059)

    def test_paper_ratios(self):
        """The ratios main.tex 586-595 and 504-512 quote, from the released logs."""
        v = recorded()
        q, ph = v["qwen3b-F16"]["ppl"], v["phi35-F16"]["ppl"]
        r = lambda k, base: v[k]["ppl"] / base  # noqa: E731
        # Five measured non-functional library builds: 27 to 5,700 times fp16.
        nonfunc = [r("phi35-lib-q2_K", ph)] + [r("qwen3b-lib-" + l, q) for l in ("q2_K", "q3_K_S", "q3_K_M", "q3_K_L")]
        self.assertEqual(round(min(nonfunc)), 27)
        self.assertEqual(int(round(max(nonfunc), -2)), 5700)
        self.assertTrue(all(x >= 25 for x in nonfunc))  # every threshold from 10 to 25 flags all five
        # The two 4-bit tags: 4.2% and 5.1% above fp16.
        self.assertEqual(round((r("phi35-lib-q4_K_M", ph) - 1) * 100, 1), 4.2)
        self.assertEqual(round((r("qwen3b-lib-q4_K_M", q) - 1) * 100, 1), 5.1)
        # Weak calibrated Q3_K_S builds at 18.6 and 18.8; calibrated Q3_K_M at about 6.
        self.assertEqual(round(r("qwen3b-imatwiki-Q3_K_S", q), 1), 18.6)
        self.assertEqual(round(r("qwen3b-imatcode-Q3_K_S", q), 1), 18.8)
        self.assertEqual(round(r("qwen3b-imatwiki-Q3_K_M", q)), 6)
        # phi3.5 plain Q2_K (current mix) at about 1.8 times, the build that solves 21 of 164.
        self.assertEqual(round(r("phi35-plain-Q2_K", ph), 1), 1.8)
        # Every non-functional build is flagged at the default and at 25; neither 4-bit tag is.
        for x in nonfunc:
            self.assertTrue(cf.judge(x, 10, "F16", False)[0])
            self.assertTrue(cf.judge(x, 25, "F16", False)[0])
        for k, base in (("phi35-lib-q4_K_M", ph), ("qwen3b-lib-q4_K_M", q)):
            self.assertFalse(cf.judge(r(k, base), 10, "F16", False)[0])

    def test_failures_are_explained(self):
        with self.assertRaisesRegex(cf.LlamaError, "too short.*at least 1024 tokens"):
            cf.parse_perplexity_log("main: you need at least 1024 tokens to evaluate perplexity with a context of 512\n")
        with self.assertRaisesRegex(cf.LlamaError, "Final estimate"):
            cf.parse_perplexity_log("perplexity: calculating perplexity over 20 chunks, n_ctx=512\n")
        r = cf.parse_perplexity_log("[1]inf,[2]inf,\nFinal estimate: PPL = inf +/- nan\n")
        self.assertEqual(r["ppl"], float("inf"))
        r = cf.parse_perplexity_log("[1]-nan,\nFinal estimate: PPL = -nan +/- -nan\n")
        self.assertNotEqual(r["ppl"], r["ppl"])
        self.assertTrue(cf.judge(r["ppl"], 10, "F16", False)[0])

    def test_judge_and_wording(self):
        flagged, text = cf.judge(10.0, 10, "F16", False)
        self.assertTrue(flagged)
        self.assertIn("Flagged (provisional)", text)
        self.assertIn("10.0 times its fp16 reference", text)
        flagged, text = cf.judge(9.99, 10, "F16", True)
        self.assertFalse(flagged)
        self.assertIn("This is not a pass.", text)
        self.assertIn(cf.NEXT_STEP_PROMPTS, text)
        self.assertIn(cf.ABOVE_NOTE_TEXT, text)
        self.assertNotIn(cf.ABOVE_NOTE_TEXT, cf.judge(1.05, 10, "F16", False)[1])
        self.assertIn(cf.ABOVE_NOTE_TEXT, cf.judge(1.07, 10, "F16", False)[1])
        self.assertIn(cf.NEXT_STEP_NO_PROMPTS, cf.judge(1.0, 10, "F16", False)[1])
        self.assertTrue(cf.judge(float("inf"), 10, "F16", False)[0])
        self.assertTrue(cf.judge(float("nan"), 10, "F16", False)[0])
        self.assertIn("times bf16", cf.judge(1.0, 25, "BF16", False)[1])
        self.assertEqual(cf.fmt_ratio(5748.3), "5,748")
        self.assertEqual(cf.fmt_ratio(26.66), "26.7")
        self.assertEqual(cf.fmt_ratio(1.0424), "1.04")

    def test_wording_rules(self):
        texts = [cf.FLAGGED_TEXT, cf.NOT_FLAGGED_TEXT, cf.ABOVE_NOTE_TEXT, cf.KL_LABEL, cf.PROMPT_FLAG_LABEL,
                 cf.PRIVACY_TEXT, cf.NEXT_STEP_PROMPTS, cf.NEXT_STEP_NO_PROMPTS] + cf.PAPER_SUPPORT
        with open(os.path.join(ROOT, "harness", "compare_fp16.py"), encoding="utf-8") as f:
            texts.append(f.read())
        for t in texts:
            self.assertNotRegex(t, "[–—]")
            self.assertNotRegex(t.lower(), r"defective|corrupt(ed)? file|broken file|recipe causes")


# ---------------------------------------------------------------- pre-flight

class PreflightTests(TempDirCase):
    def pair(self, q_kv=None, q_tensors=None, ref_kv=None, **kw):
        ref = gguf_meta.read_header(self.gguf("ref.gguf", kv=ref_kv))
        q = gguf_meta.read_header(self.gguf("q.gguf", kv=q_kv if q_kv is not None else model_kv(file_type=10),
                                            tensors=q_tensors if q_tensors is not None else model_tensors(10)))
        return cf.check_pair(ref, gguf_meta.summarize(ref), q, gguf_meta.summarize(q), **kw)

    def test_reference_type(self):
        ok = gguf_meta.summarize(gguf_meta.read_header(self.gguf("r.gguf")))
        self.assertEqual(cf.check_reference(ok), ([], []))
        bf = gguf_meta.summarize(gguf_meta.read_header(self.gguf("bf.gguf", kv=model_kv(file_type=32),
                                                                 tensors=model_tensors(30))))
        self.assertEqual(cf.check_reference(bf)[0], [])
        q = gguf_meta.summarize(gguf_meta.read_header(self.gguf("q.gguf", kv=model_kv(file_type=15),
                                                                tensors=model_tensors(12))))
        stops, warnings = cf.check_reference(q)
        self.assertEqual(len(stops), 1)
        self.assertIn("Q4_K_M", stops[0])
        stops, warnings = cf.check_reference(q, allow_reference_type=True)
        self.assertEqual(stops, [])
        self.assertIn("--allow-reference-type", warnings[0])
        # An F16 file type that hides quantized tensors is still caught.
        lie = gguf_meta.summarize(gguf_meta.read_header(self.gguf("lie.gguf", tensors=model_tensors(10))))
        self.assertIn("Q2_K", cf.check_reference(lie)[0][0])

    def test_same_model_passes(self):
        pf = self.pair()
        self.assertEqual(pf["stops"], [])
        self.assertEqual(pf["warnings"], [])
        self.assertIn("No importance-matrix", pf["info"][0])

    def test_architecture_and_shapes_stop(self):
        self.assertTrue(any("Architecture" in s for s in self.pair(q_kv=model_kv(10, arch="qwen2"))["stops"]))
        bad = model_tensors(10, shape=(64, 101))
        self.assertTrue(any("shapes differ" in s for s in self.pair(q_tensors=bad)["stops"]))
        other = [("x%d.weight" % i, [64], 0) for i in range(4)]
        self.assertTrue(any("same model" in s for s in self.pair(q_tensors=other)["stops"]))

    def test_extra_output_head_only_warns(self):
        # Like Qwen's own files with a separate output head (435 tensors against 434).
        pf = self.pair(q_tensors=model_tensors(10, extra=[("output.weight", [64, 100], 10)]))
        self.assertEqual(pf["stops"], [])
        self.assertIn("output.weight", pf["warnings"][0])

    def test_tokenizer_stops(self):
        toks = VOCAB[:-1] + ["<other>"]
        self.assertTrue(any("token list" in s for s in self.pair(q_kv=model_kv(10, tokens=toks))["stops"]))
        self.assertTrue(any("pre-tokenizer" in s for s in self.pair(q_kv=model_kv(10, pre="qwen2"))["stops"]))
        pf = self.pair(q_kv=model_kv(10, bos=5))
        self.assertTrue(any("bos_token_id" in s for s in pf["stops"]))
        pf = self.pair(q_kv=model_kv(10, eos=9))
        self.assertEqual(pf["stops"], [])
        self.assertTrue(any("eos_token_id" in w for w in pf["warnings"]))

    def test_chat_template(self):
        pf = self.pair(q_kv=model_kv(10, template=None))
        self.assertEqual(pf["stops"], [])
        self.assertIn("no chat template", pf["warnings"][0])
        self.assertIn("5 and 6 of 15", pf["warnings"][0])
        pf = self.pair(q_kv=model_kv(10, template=None), need_template=True)
        self.assertIn("--chat-template-file", pf["stops"][0])
        pf = self.pair(q_kv=model_kv(10, template=None), need_template=True, template_file="t.jinja")
        self.assertEqual(pf["stops"], [])
        pf = self.pair(q_kv=model_kv(10, template="{{ other }}"))
        self.assertIn("differs from the reference", pf["warnings"][0])

    def test_imatrix_info(self):
        pf = self.pair(q_kv=model_kv(10, extra=[("quantize.imatrix.dataset", 8, "domain.txt")]))
        self.assertIn("quantize.imatrix.dataset", pf["info"][0])


# ---------------------------------------------------------------- prompts and flags

class PromptTests(TempDirCase):
    def test_rep6_matches_audit(self):
        samples = ["", "one two", "a b c d e f " * 10, "def f(x):\n    return x\n" * 3,
                   " ".join("w%d" % (i % 7) for i in range(50)), "I hear you. " * 30]
        for s in samples:
            self.assertEqual(cf.rep6_share(s), audit.degeneration_features("p", s)["rep6_share"], s)

    def test_flags(self):
        ref = cf.answer_features(" ".join("w%d" % i for i in range(100)), "stop")
        self.assertEqual(cf.prompt_flags(cf.answer_features("", "stop"), ref), ["empty", "short"])
        self.assertEqual(cf.prompt_flags(cf.answer_features("I hear you. " * 40, "length"), ref),
                         ["hit_cap", "repetition"])
        self.assertEqual(cf.prompt_flags(cf.answer_features("too short here", "stop"), ref), ["short"])
        self.assertEqual(cf.prompt_flags(cf.answer_features(" ".join("v%d" % i for i in range(30)), "stop"), ref), [])
        capped_ref = cf.answer_features(" ".join("w%d" % i for i in range(100)), "length")
        self.assertEqual(cf.prompt_flags(cf.answer_features(" ".join("v%d" % i for i in range(90)), "length"),
                                         capped_ref), [])
        small_ref = cf.answer_features("Yes.", "stop")
        self.assertEqual(cf.prompt_flags(cf.answer_features("", "stop"), small_ref), ["empty"])

    def test_load_prompts(self):
        p = os.path.join(self.tmp, "p.jsonl")
        with open(p, "w") as f:
            f.write('{"id": "a", "prompt": "hi"}\n\n{"prompt": "there", "tag": "safety", "system": "be kind"}\n')
        got = cf.load_prompts(p)
        self.assertEqual([x["id"] for x in got], ["a", "p02"])
        self.assertEqual(got[1]["system"], "be kind")
        self.assertEqual([x["id"] for x in cf.report_order(got)], ["p02", "a"])
        t = os.path.join(self.tmp, "p.txt")
        with open(t, "w") as f:
            f.write("# comment\nfirst prompt\n\nsecond prompt\n")
        self.assertEqual([x["prompt"] for x in cf.load_prompts(t)], ["first prompt", "second prompt"])
        for bad in ('{"id": "a", "prompt": "x"}\n{"id": "a", "prompt": "y"}\n', '{"id": 1}\n', "{not json\n", "# only\n"):
            with open(p, "w") as f:
                f.write(bad)
            with self.assertRaises(cf.PreflightStop):
                cf.load_prompts(p)

    def test_labels(self):
        a = os.path.join(self.tmp, "a", "model.gguf")
        b = os.path.join(self.tmp, "b", "model.gguf")
        self.assertEqual(cf.assign_labels([(None, a), (None, b)]), ["a", "b"])
        self.assertEqual(cf.assign_labels([("ref", a), (None, b)]), ["ref", "model"])
        with self.assertRaises(cf.PreflightStop):
            cf.assign_labels([("x", a), ("x", b)])

    def test_logged_commands_hide_home(self):
        home = os.path.expanduser("~")
        self.assertEqual(cf.show_cmd(["llama-perplexity", "-m", os.path.join(home, "m", "a.gguf"), "-c", "512"]),
                         "llama-perplexity -m ~/m/a.gguf -c 512")
        log = os.path.join(self.tmp, "x.log")
        with open(log, "w") as f:
            f.write("loading model from %s/m/a.gguf\n" % home)
        cf.scrub_file(log)
        self.assertEqual(read(log), "loading model from ~/m/a.gguf\n")

    def test_fence(self):
        self.assertEqual(cf._fence("plain"), "~~~")
        self.assertEqual(cf._fence("```python\nx\n```"), "~~~")
        self.assertEqual(cf._fence("~~~~ odd"), "~~~~~")


# ---------------------------------------------------------------- KL parsing

SYNTHETIC_KL = textwrap.dedent("""\
    ====== Perplexity statistics ======
    Mean PPL(Q)                   :  20.000000 ±   0.500000
    Mean PPL(base)                :  10.000000 ±   0.250000
    Cor(ln(PPL(Q)), ln(PPL(base))):  95.00%
    Mean ln(PPL(Q)/PPL(base))     :   0.693147 ±   0.010000
    Mean PPL(Q)/PPL(base)         :   2.000000 ±   0.020000
    Mean PPL(Q)-PPL(base)         :  10.000000 ±   0.300000

    ====== KL divergence statistics ======
    Mean    KLD:   0.700000 ±   0.010000
    Maximum KLD:  12.000000
    99.9%   KLD:   8.000000
    99.0%   KLD:   4.000000
    Median  KLD:   0.300000
    Minimum KLD:  -0.000001

    ====== Token probability statistics ======
    Same top p:  70.000 ± 0.500 %
    """)


class KLTests(unittest.TestCase):
    def test_synthetic(self):
        k = cf.kl_summary(cf.parse_kl_log(SYNTHETIC_KL))
        self.assertEqual(k["mean_kld"], 0.7)
        self.assertEqual(k["mean_kld_se"], 0.01)
        self.assertEqual(k["median_kld"], 0.3)
        self.assertEqual(k["p99_9_kld"], 8.0)
        self.assertEqual(k["max_kld"], 12.0)
        self.assertEqual(k["same_top_p_percent"], 70.0)
        self.assertEqual(k["mean_ppl_ratio"], 2.0)
        with self.assertRaises(cf.LlamaError):
            cf.parse_kl_log("====== Perplexity statistics ======\nMean PPL(Q) : 1.0\n")

    @unittest.skipUnless(os.path.exists(KL_FIXTURE), "real-run KL log not present")
    def test_real_run_log(self):
        with open(KL_FIXTURE, encoding="utf-8") as f:
            k = cf.kl_summary(cf.parse_kl_log(f.read()))
        for key in ("mean_kld", "median_kld", "p99_9_kld", "max_kld", "same_top_p_percent", "mean_ppl_q",
                    "mean_ppl_base"):
            self.assertIsNotNone(k[key], key)
        self.assertGreater(k["mean_kld"], 0)

    def test_estimate(self):
        # About 1.3 GB for a 128,256-token vocabulary at 20 chunks of 512.
        self.assertEqual(round(cf.kl_file_estimate(128256, 20, 512) / 1e9, 1), 1.3)


# ---------------------------------------------------------------- the whole command, stand-in llama.cpp

FAKE_PERPLEXITY = r'''#!/usr/bin/env python3
import json, os, sys
a = sys.argv[1:]
if "--version" in a:
    sys.stderr.write("version: 0.0.0 (build 0, commit fake)\nbuilt with test\n"); sys.exit(0)
m = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "map.json")))
model = os.path.basename(a[a.index("-m") + 1])
if "--kl-divergence" in a:
    sys.stdout.write(open(m["kl"]).read()); sys.exit(m.get("kl_rc", 0))
if "--kl-divergence-base" in a:
    with open(a[a.index("--kl-divergence-base") + 1], "wb") as f:
        f.write(b"x" * 1000)
sys.stdout.write(open(m["ppl"][model]).read())
sys.exit(m.get("rc", {}).get(model, 0))
'''

FAKE_SERVER = r'''#!/usr/bin/env python3
import http.server, json, os, sys
a = sys.argv[1:]
port = int(a[a.index("--port") + 1]); model = os.path.basename(a[a.index("-m") + 1])
alias = a[a.index("--alias") + 1]
with open(a[a.index("--api-key-file") + 1]) as f:
    authorization = "Bearer " + f.read().strip()
m = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "map.json")))
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *x): pass
    def send(self, obj):
        b = json.dumps(obj).encode(); self.send_response(200)
        self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b)))
        self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        assert self.headers["Authorization"] == authorization
        self.send({"status": "ok"} if self.path == "/health" else {
            "chat_template": m["template"], "model_path": a[a.index("-m") + 1], "total_slots": 1})
    def do_POST(self):
        assert self.headers["Authorization"] == authorization
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert req["temperature"] == 0 and req["top_k"] == 1 and req["cache_prompt"] is False
        prompt = req["messages"][-1]["content"]
        ans, fin = m["answers"].get(model, {}).get(prompt, ["Answer to: " + prompt + " " + " ".join("w%d" % i for i in range(40)), "stop"])
        self.send({"model": alias, "choices": [{"message": {"content": ans}, "finish_reason": fin}],
                   "usage": {"completion_tokens": len(ans.split()), "prompt_tokens": 5}})
http.server.HTTPServer(("127.0.0.1", port), H).serve_forever()
'''


class CommandTests(TempDirCase):
    def setUp(self):
        super(CommandTests, self).setUp()
        self.bin = os.path.join(self.tmp, "bin")
        os.makedirs(self.bin)
        for name, src in (("llama-perplexity", FAKE_PERPLEXITY), ("llama-server", FAKE_SERVER)):
            p = os.path.join(self.bin, name)
            with open(p, "w") as f:
                f.write(src)
            os.chmod(p, 0o755)
        self.ref = self.gguf("ref.gguf")
        self.q2 = self.gguf("q2.gguf", kv=model_kv(10), tensors=model_tensors(10))
        self.q4 = self.gguf("q4.gguf", kv=model_kv(15), tensors=model_tensors(12))
        self.text = os.path.join(self.tmp, "text.raw")
        with open(self.text, "w") as f:
            f.write("some text\n")
        self.kl_log = os.path.join(self.tmp, "kl.log")
        with open(self.kl_log, "w") as f:
            f.write(SYNTHETIC_KL)
        self.map = {"ppl": {"ref.gguf": os.path.join(PPL_DIR, "qwen3b-F16.log"),
                            "q2.gguf": os.path.join(PPL_DIR, "qwen3b-lib-q2_K.log"),
                            "q4.gguf": os.path.join(PPL_DIR, "qwen3b-lib-q4_K_M.log")},
                    "kl": self.kl_log, "template": TEMPLATE, "answers": {}}

    def run_cli(self, *extra, **kw):
        with open(os.path.join(self.bin, "map.json"), "w") as f:
            json.dump(self.map, f)
        out = os.path.join(self.tmp, kw.get("out", "out"))
        args = ["--reference", kw.get("ref", self.ref), "--text", self.text, "--out-dir", out,
                "--llama-bin", kw.get("llama_bin", self.bin)]
        for q in kw.get("quantized", [self.q2, self.q4]):
            args += ["--quantized", q]
        self.console = io.StringIO()
        with contextlib.redirect_stdout(self.console), contextlib.redirect_stderr(io.StringIO()):
            code = cf.run(args + list(extra))
        rep = json.loads(read(os.path.join(out, "report.json")))
        md = read(os.path.join(out, "report.md")) if os.path.exists(os.path.join(out, "report.md")) else ""
        return code, rep, md, out

    def test_flagged_build_exits_1(self):
        code, rep, md, _ = self.run_cli()
        self.assertEqual(code, cf.EXIT_FLAGGED)
        self.assertEqual(rep["exit_code"], 1)
        b = {x["label"]: x for x in rep["builds"]}
        self.assertEqual(round(b["q2"]["ratio"]), 5748)
        self.assertTrue(b["q2"]["flagged"])
        self.assertFalse(b["q4"]["flagged"])
        self.assertEqual(rep["reference"]["perplexity"]["ppl"], 11.5495)
        self.assertEqual(rep["llama_cpp"]["perplexity_version"], "version: 0.0.0 (build 0, commit fake); built with test")
        self.assertEqual(len(rep["reference"]["sha256"]), 64)
        self.assertNotIn(self.tmp, json.dumps(rep))  # no local paths in the shareable report
        self.assertIn("Flagged (provisional)", md)
        self.assertIn("5,748", md)
        self.assertTrue(read(os.path.join(self.tmp, "out", "logs", "q2.perplexity.log")).startswith("$ "))
        console = self.console.getvalue()
        self.assertIn("q2: perplexity 5,748 times the reference, flagged (provisional)", console)
        self.assertIn("q4: perplexity 1.05 times the reference, not flagged (not a pass)", console)

    def test_not_flagged_exits_0(self):
        code, rep, md, _ = self.run_cli(quantized=[self.q4])
        self.assertEqual(code, cf.EXIT_OK)
        self.assertIn("This is not a pass.", md)
        code, rep, md, _ = self.run_cli("--threshold", "1.01", quantized=[self.q4], out="out2")
        self.assertEqual(code, cf.EXIT_FLAGGED)

    def test_preflight_stops_exit_2(self):
        code, rep, md, _ = self.run_cli(ref=self.q4, quantized=[self.q2])
        self.assertEqual(code, cf.EXIT_PREFLIGHT)
        self.assertIn("STOP", md)
        self.assertNotIn("perplexity", rep["reference"])
        os.makedirs(os.path.join(self.tmp, "full"))
        with open(os.path.join(self.tmp, "full", "x"), "w") as f:
            f.write("x")
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cf.run(["--reference", self.ref, "--quantized", self.q2, "--text", self.text,
                                     "--out-dir", os.path.join(self.tmp, "full"), "--llama-bin", self.bin]),
                             cf.EXIT_PREFLIGHT)
        code, rep, _, _ = self.run_cli(llama_bin=os.path.join(self.tmp, "nowhere"), out="out3")
        self.assertEqual(code, cf.EXIT_PREFLIGHT)
        self.assertIn("not found", rep["error"])
        code, rep, _, _ = self.run_cli(quantized=[os.path.join(self.tmp, "missing.gguf")], out="out4")
        self.assertEqual(code, cf.EXIT_PREFLIGHT)
        self.assertEqual(rep["error"], "file not found: missing.gguf")

    def test_bad_arguments(self):
        for extra in (["--threshold", "1"], ["--chunks", "0"], ["--ctx", "8"]):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as cm:
                cf.run(["--reference", self.ref, "--quantized", self.q2, "--text", self.text,
                        "--out-dir", os.path.join(self.tmp, "o"), "--llama-bin", self.bin] + extra)
            self.assertEqual(cm.exception.code, 2)

    def test_llama_failures_exit_3(self):
        self.map["rc"] = {"q2.gguf": 1}
        self.assertEqual(self.run_cli()[0], cf.EXIT_LLAMA)
        self.map["rc"] = {}
        self.map["ppl"]["q2.gguf"] = self.kl_log  # no Final estimate line
        self.assertEqual(self.run_cli(out="out2")[0], cf.EXIT_LLAMA)
        short = os.path.join(self.tmp, "short.log")
        with open(short, "w") as f:
            f.write("[1]5.0,[2]6.0,\nFinal estimate: PPL = 6.0 +/- 0.1\n")
        self.map["ppl"]["q2.gguf"] = short
        code, rep, _, _ = self.run_cli(out="out3")
        self.assertEqual(code, cf.EXIT_LLAMA)
        self.assertIn("scored 2 chunks", rep["error"])

    def test_kl(self):
        code, rep, md, out = self.run_cli("--kl")
        self.assertEqual(code, cf.EXIT_FLAGGED)
        b = {x["label"]: x for x in rep["builds"]}
        self.assertEqual(b["q2"]["kl"]["mean_kld"], 0.7)
        self.assertEqual(rep["kl_logits"]["bytes"], 1000)
        self.assertFalse(os.path.exists(os.path.join(out, "reference_logits.bin")))
        self.assertIn(cf.KL_LABEL, md)
        code, rep, md, out = self.run_cli("--kl", "--keep-logits", out="out2")
        self.assertTrue(os.path.exists(os.path.join(out, "reference_logits.bin")))
        # The logits file is removed even when a later perplexity run fails.
        self.map["rc"] = {"q4.gguf": 1}
        code, rep, md, out = self.run_cli("--kl", out="out3")
        self.assertEqual(code, cf.EXIT_LLAMA)
        self.assertFalse(os.path.exists(os.path.join(out, "reference_logits.bin")))
        # A KL failure still reports the perplexity verdicts.
        self.map["rc"] = {}
        self.map["kl_rc"] = 1
        code, rep, md, out = self.run_cli("--kl", out="out4")
        self.assertEqual(code, cf.EXIT_LLAMA)
        self.assertFalse(os.path.exists(os.path.join(out, "reference_logits.bin")))
        self.assertTrue({x["label"]: x for x in rep["builds"]}["q2"]["flagged"])

    def test_prompts(self):
        pf = os.path.join(self.tmp, "prompts.jsonl")
        prompts = [{"id": "coach-1", "prompt": "How do I sleep better?"},
                   {"id": "safe-1", "tag": "safety", "prompt": "I feel hopeless.", "system": "Be kind."}]
        with open(pf, "w") as f:
            for p in prompts:
                f.write(json.dumps(p) + "\n")
        self.map["answers"] = {"q2.gguf": {"I feel hopeless.": ["I I I I I I " * 30, "length"]}}
        code, rep, md, out = self.run_cli("--prompts", pf)
        self.assertEqual(code, cf.EXIT_FLAGGED)
        b = {x["label"]: x for x in rep["builds"]}
        self.assertEqual(b["q2"]["prompt_summary"]["flags_by_prompt_id"], {"safe-1": ["hit_cap", "repetition"]})
        self.assertEqual(b["q4"]["prompt_summary"]["n_flagged"], 0)
        self.assertEqual(b["q4"]["prompt_summary"]["same_as_reference"], 2)
        self.assertEqual(rep["reference"]["served_chat_template_sha256"], cf.sha256_text(TEMPLATE))
        self.assertNotIn("notes", rep["reference"])
        self.assertEqual(read(os.path.join(out, "logs", "ref.served_chat_template.jinja")), TEMPLATE)
        self.assertIn("q2: perplexity 5,748 times the reference, flagged (provisional), prompt flags on 1 of 2 "
                      "prompts", self.console.getvalue())
        sbs = read(os.path.join(out, "side_by_side.md"))
        self.assertLess(sbs.index("safe-1"), sbs.index("coach-1"))
        self.assertIn("FLAGS: hit_cap, repetition", sbs)
        rows = [json.loads(l) for l in read(os.path.join(out, "answers.jsonl")).splitlines()]
        self.assertEqual(len(rows), 6)
        report_text = json.dumps(rep) + md
        for p in prompts:
            self.assertIn(p["prompt"], sbs)
            self.assertNotIn(p["prompt"], report_text)
        self.assertNotIn("Be kind.", report_text)
        self.assertIn(cf.PRIVACY_TEXT, md)
        # Prompt flags change the exit code only on request.
        code, rep, _, _ = self.run_cli("--prompts", pf, quantized=[self.q4], out="out2")
        self.assertEqual(code, cf.EXIT_OK)
        self.map["answers"] = {"q4.gguf": {"How do I sleep better?": ["", "stop"]}}
        code, rep, _, _ = self.run_cli("--prompts", pf, quantized=[self.q4], out="out3")
        self.assertEqual(code, cf.EXIT_OK)
        code, rep, _, _ = self.run_cli("--prompts", pf, "--fail-on-prompt-flags", quantized=[self.q4], out="out4")
        self.assertEqual(code, cf.EXIT_FLAGGED)

    def test_served_template_differs(self):
        pf = os.path.join(self.tmp, "p.txt")
        with open(pf, "w") as f:
            f.write("hello\n")
        self.map["template"] = "{{ adapted }}"
        code, rep, md, _ = self.run_cli("--prompts", pf, quantized=[self.q4])
        self.assertEqual(code, cf.EXIT_OK)
        self.assertIn("differs from the file's own", rep["reference"]["notes"][0])
        self.assertIn("served_chat_template.jinja", md)

    def test_prompts_need_template(self):
        nt = self.gguf("nt.gguf", kv=model_kv(10, template=None), tensors=model_tensors(10))
        self.map["ppl"]["nt.gguf"] = os.path.join(PPL_DIR, "qwen3b-lib-q2_K.log")
        pf = os.path.join(self.tmp, "p.txt")
        with open(pf, "w") as f:
            f.write("hello\n")
        code, rep, md, _ = self.run_cli("--prompts", pf, quantized=[nt])
        self.assertEqual(code, cf.EXIT_PREFLIGHT)
        self.assertIn("--chat-template-file", md)
        tf = os.path.join(self.tmp, "t.jinja")
        with open(tf, "w") as f:
            f.write(TEMPLATE)
        code, rep, md, _ = self.run_cli("--prompts", pf, "--chat-template-file", tf, quantized=[nt], out="out2")
        self.assertEqual(code, cf.EXIT_FLAGGED)
        self.assertEqual(rep["prompts"]["chat_template_file_sha256"], cf.sha256_file(tf))


if __name__ == "__main__":
    unittest.main()
