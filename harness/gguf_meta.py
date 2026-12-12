#!/usr/bin/env python3
"""Read a GGUF file's header (metadata and tensor list) without loading the model.

Standard library only. Adapted from rerun-2026-10/scripts/gguf_tensor_hash_stdlib.py. Only the
header is read: key-value metadata and the tensor table (name, shape, type). Tensor data is never
read, so even a large file is summarized in about a second.

The summary is what compare_fp16.py checks before it loads any model: the file type, the
architecture, the tokenizer (with hashes of the token list and merges, so two vocabularies can be
compared exactly), the chat template and any importance-matrix (imatrix) keys.

Usage:
  gguf_meta.py FILE [FILE ...]        print one JSON summary per file
"""
import hashlib, json, os, struct, sys

GGUF_MAGIC = b"GGUF"

# GGUF metadata value types.
_SCALARS = {0: "B", 1: "b", 2: "H", 3: "h", 4: "I", 5: "i", 6: "f", 7: "?", 10: "Q", 11: "q", 12: "d"}
T_STRING, T_ARRAY = 8, 9

# ggml tensor types (ggml.h).
GGML_TYPES = {
    0: "F32", 1: "F16", 2: "Q4_0", 3: "Q4_1", 6: "Q5_0", 7: "Q5_1", 8: "Q8_0", 9: "Q8_1",
    10: "Q2_K", 11: "Q3_K", 12: "Q4_K", 13: "Q5_K", 14: "Q6_K", 15: "Q8_K",
    16: "IQ2_XXS", 17: "IQ2_XS", 18: "IQ3_XXS", 19: "IQ1_S", 20: "IQ4_NL", 21: "IQ3_S",
    22: "IQ2_S", 23: "IQ4_XS", 24: "I8", 25: "I16", 26: "I32", 27: "I64", 28: "F64",
    29: "IQ1_M", 30: "BF16", 34: "TQ1_0", 35: "TQ2_0", 39: "MXFP4",
}
# Unquantized tensor types. A reference file should hold only these.
FULL_PRECISION_TYPES = {"F32", "F16", "BF16", "F64", "I8", "I16", "I32", "I64"}

# general.file_type (llama_ftype in llama.h).
FILE_TYPES = {
    0: "F32", 1: "F16", 2: "Q4_0", 3: "Q4_1", 7: "Q8_0", 8: "Q5_0", 9: "Q5_1",
    10: "Q2_K", 11: "Q3_K_S", 12: "Q3_K_M", 13: "Q3_K_L", 14: "Q4_K_S", 15: "Q4_K_M",
    16: "Q5_K_S", 17: "Q5_K_M", 18: "Q6_K", 19: "IQ2_XXS", 20: "IQ2_XS", 21: "Q2_K_S",
    22: "IQ3_XS", 23: "IQ3_XXS", 24: "IQ1_S", 25: "IQ4_NL", 26: "IQ3_S", 27: "IQ3_M",
    28: "IQ2_S", 29: "IQ2_M", 30: "IQ4_XS", 31: "IQ1_M", 32: "BF16", 36: "TQ1_0", 37: "TQ2_0",
    38: "MXFP4_MOE",
}
REFERENCE_FILE_TYPES = {"F32", "F16", "BF16"}

# Long arrays are hashed and counted rather than kept in memory.
_KEEP_ARRAY_MAX = 64


class GGUFError(ValueError):
    pass


class _Reader:
    def __init__(self, f):
        self.f = f

    def unpack(self, fmt):
        n = struct.calcsize("<" + fmt)
        b = self.f.read(n)
        if len(b) != n:
            raise GGUFError("file ends inside the header")
        return struct.unpack("<" + fmt, b)[0]

    def string(self):
        n = self.unpack("Q")
        if n > (1 << 31):
            raise GGUFError("implausible string length %d" % n)
        b = self.f.read(n)
        if len(b) != n:
            raise GGUFError("file ends inside a string")
        return b.decode("utf-8", "replace")

    def value(self, t):
        if t in _SCALARS:
            return self.unpack(_SCALARS[t])
        if t == T_STRING:
            return self.string()
        if t == T_ARRAY:
            at = self.unpack("I")
            n = self.unpack("Q")
            if n <= _KEEP_ARRAY_MAX:
                return [self.value(at) for _ in range(n)]
            h = hashlib.sha256()
            for _ in range(n):
                v = self.value(at)
                b = v.encode("utf-8") if isinstance(v, str) else repr(v).encode()
                h.update(struct.pack("<Q", len(b)))
                h.update(b)
            return LongArray(n, h.hexdigest())
        raise GGUFError("unknown metadata value type %d" % t)


class LongArray(object):
    """A metadata array too long to keep: its length and a SHA-256 over its items.

    The hash covers each item as UTF-8 (strings) or repr (numbers), each prefixed by its byte
    length, so two arrays hash the same exactly when they hold the same items in the same order.
    """

    def __init__(self, n, sha256):
        self.n = n
        self.sha256 = sha256

    def __eq__(self, other):
        return isinstance(other, LongArray) and (self.n, self.sha256) == (other.n, other.sha256)

    def __ne__(self, other):
        return not self == other

    def __repr__(self):
        return "LongArray(n=%d, sha256=%s)" % (self.n, self.sha256[:12])

    def to_json(self):
        return {"n": self.n, "sha256": self.sha256}


def read_header(path):
    """Return {"version", "kv": {key: value}, "tensors": [{"name", "shape", "type"}]}."""
    with open(path, "rb") as f:
        if f.read(4) != GGUF_MAGIC:
            raise GGUFError("%s is not a GGUF file (bad magic)" % os.path.basename(path))
        r = _Reader(f)
        version = r.unpack("I")
        if version < 2:
            raise GGUFError("GGUF version %d is not supported (need 2 or later)" % version)
        n_tensors = r.unpack("Q")
        n_kv = r.unpack("Q")
        kv = {}
        for _ in range(n_kv):
            key = r.string()
            kv[key] = r.value(r.unpack("I"))
        tensors = []
        for _ in range(n_tensors):
            name = r.string()
            nd = r.unpack("I")
            shape = [r.unpack("Q") for _ in range(nd)]
            typ = r.unpack("I")
            r.unpack("Q")  # data offset, not needed
            tensors.append({"name": name, "shape": shape, "type": GGML_TYPES.get(typ, "type%d" % typ)})
    return {"version": version, "kv": kv, "tensors": tensors}


def _jsonable(v):
    if isinstance(v, LongArray):
        return v.to_json()
    if isinstance(v, list):
        return [_jsonable(x) for x in v]
    return v


def _sha(s):
    return hashlib.sha256(s.encode("utf-8")).hexdigest() if isinstance(s, str) else None


def summarize(header):
    """The fields the pre-flight checks use, as plain JSON-ready values."""
    kv = header["kv"]
    tensors = header["tensors"]
    arch = kv.get("general.architecture")
    ft = kv.get("general.file_type")
    type_counts = {}
    for t in tensors:
        type_counts[t["type"]] = type_counts.get(t["type"], 0) + 1
    tokens = kv.get("tokenizer.ggml.tokens")
    merges = kv.get("tokenizer.ggml.merges")
    if isinstance(tokens, list):  # short list kept in full: hash it the same way
        tokens = _list_hash(tokens)
    if isinstance(merges, list):
        merges = _list_hash(merges)
    tpl = kv.get("tokenizer.chat_template")
    special = {}
    for k in sorted(kv):
        if k.startswith("tokenizer.ggml.") and (k.endswith("_token_id") or k.startswith("tokenizer.ggml.add_")):
            special[k[len("tokenizer.ggml."):]] = kv[k]
    return {
        "gguf_version": header["version"],
        "architecture": arch,
        "name": kv.get("general.name"),
        "file_type": FILE_TYPES.get(ft, None if ft is None else "file_type%d" % ft),
        "file_type_id": ft,
        "n_tensors": len(tensors),
        "tensor_types": dict(sorted(type_counts.items())),
        "tokenizer_model": kv.get("tokenizer.ggml.model"),
        "tokenizer_pre": kv.get("tokenizer.ggml.pre"),
        "n_vocab": tokens.n if isinstance(tokens, LongArray) else None,
        "tokens_sha256": tokens.sha256 if isinstance(tokens, LongArray) else None,
        "merges_sha256": merges.sha256 if isinstance(merges, LongArray) else None,
        "special_tokens": special,
        "chat_template_sha256": _sha(tpl),
        "has_chat_template": isinstance(tpl, str) and bool(tpl.strip()),
        "imatrix_keys": {k: _jsonable(kv[k]) for k in sorted(kv) if "imatrix" in k.lower()},
    }


def _list_hash(items):
    h = hashlib.sha256()
    for v in items:
        b = v.encode("utf-8") if isinstance(v, str) else repr(v).encode()
        h.update(struct.pack("<Q", len(b)))
        h.update(b)
    return LongArray(len(items), h.hexdigest())


def chat_template(header):
    tpl = header["kv"].get("tokenizer.chat_template")
    return tpl if isinstance(tpl, str) else None


def main(argv):
    if not argv:
        print(__doc__.strip())
        return 2
    for p in argv:
        print(json.dumps(dict(file=p, **summarize(read_header(p)))), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
