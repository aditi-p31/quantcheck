"""Deterministic rules for short text replies. No generated content is executed."""
from decimal import Decimal, InvalidOperation
import json
import math
import unicodedata


CHECK_NAMES = ("exact", "raw_one_of", "json_equals", "contains", "excludes",
               "line_count", "bullet_count", "max_words")
FAILURE_CODES = ("truncated", "invalid_finish", "invalid_answer", "empty_answer",
                 "invalid_json") + CHECK_NAMES
_FIELDS = {"id", "prompt", "system", "tag", "checks"}


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


def _unique(pairs):
    result = dict(pairs)
    _require(len(result) == len(pairs), "duplicate JSON key")
    return result


def _integer(token):
    # Keep the same bound on Python versions with and without a conversion limit.
    _require(len(token.lstrip("-")) <= 512, "integer too long")
    return int(token)


def _float(token):
    # Never accept a neighboring value because two decimal strings rounded to
    # the same float. The returned tasks remain ordinary JSON-serializable data.
    number = float(token)
    _require(math.isfinite(number) and Decimal(token) == Decimal(str(number)),
             "decimal must round-trip through a finite float")
    return number


def _check_depth(value, depth=0):
    # JSON recursion limits differ across Python releases. Keep reports portable.
    if isinstance(value, (dict, list)):
        _require(depth < 64, "JSON nesting exceeds 64 levels")
        for child in value.values() if isinstance(value, dict) else value:
            _check_depth(child, depth + 1)


def _decode(text):
    value = json.loads(text, object_pairs_hook=_unique, parse_int=_integer,
                       parse_float=_float, parse_constant=_float)
    _check_depth(value)
    # The JSON decoder accepts escaped lone surrogates. Reject those too.
    json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
    return value


def _typed_equal(left, right):
    # Plain Python equality considers True, 1 and 1.0 interchangeable.
    if type(left) is not type(right):
        return False
    if type(left) is dict:
        return left.keys() == right.keys() and all(
            _typed_equal(left[key], right[key]) for key in left)
    if type(left) is list:
        return len(left) == len(right) and all(
            _typed_equal(a, b) for a, b in zip(left, right))
    return left == right


def _clean(value):
    return isinstance(value, str) and all(
        c in "\r\n\t" or unicodedata.category(c) not in ("Cc", "Cs") for c in value)


def _text(value):
    return _clean(value) and any(c.isprintable() and not c.isspace() for c in value)


def _line(value):
    return _text(value) and value.isprintable() and value.strip() == value


def _rules(checks, answer):
    if "raw_one_of" in checks:
        # Compare the decoded reply exactly as a downstream label lookup sees it.
        return [] if answer in checks["raw_one_of"] else ["raw_one_of"]
    text = answer.strip()
    failed = []
    if "exact" in checks and text != checks["exact"]:
        failed.append("exact")
    if "json_equals" in checks:
        try:
            matches = _typed_equal(_decode(answer), checks["json_equals"])
        except (ValueError, RecursionError, InvalidOperation):
            failed.append("invalid_json")
        else:
            if not matches:
                failed.append("json_equals")
    if not all(term in answer for term in checks.get("contains", ())):
        failed.append("contains")
    if any(term in answer for term in checks.get("excludes", ())):
        failed.append("excludes")
    if "line_count" in checks or "bullet_count" in checks:
        lines = text.splitlines()
        if "line_count" in checks and (len(lines) != checks["line_count"] or
                                       not all(_text(line) for line in lines)):
            failed.append("line_count")
        if "bullet_count" in checks and (len(lines) != checks["bullet_count"] or
                not all(line.startswith("- ") and _text(line[2:]) for line in lines)):
            failed.append("bullet_count")
    if "max_words" in checks and len(text.split()) > checks["max_words"]:
        failed.append("max_words")
    return failed


def _validate_checks(checks):
    _require(type(checks) is dict and checks and set(checks) <= set(CHECK_NAMES),
             "expected a nonempty checks object with known rules")
    for key in ("line_count", "bullet_count", "max_words"):
        if key in checks:
            _require(type(checks[key]) is int and checks[key] > 0,
                     "counts must be positive integers")
    if "raw_one_of" in checks:
        _require(len(checks) == 1, "raw_one_of must be the only check")
    for key in ("contains", "excludes", "raw_one_of"):
        if key in checks:
            terms = checks[key]
            _require(type(terms) is list and terms and all(_text(x) for x in terms)
                     and len(terms) == len(set(terms)), "expected distinct nonempty strings")
    _require(not any(x in y for x in checks.get("excludes", ())
                     for y in checks.get("contains", ())), "incompatible literal checks")
    if "bullet_count" in checks:
        _require(checks.get("line_count", checks["bullet_count"]) == checks["bullet_count"]
                 and "json_equals" not in checks, "incompatible bullet checks")
    if "max_words" in checks:
        _require(checks["max_words"] >= max(checks.get("line_count", 0),
                                             2 * checks.get("bullet_count", 0)),
                 "word limit too small for the required lines")
    if "json_equals" in checks:
        expected = checks["json_equals"]
        _require(type(expected) in (dict, list) and expected,
                 "json_equals needs a nonempty JSON object or array")
        # Also validate programmatically supplied specifications, e.g. tuple
        # members, numeric object keys and nonfinite values.
        try:
            valid = _typed_equal(expected, _decode(json.dumps(expected, allow_nan=False)))
        except (TypeError, ValueError, RecursionError, InvalidOperation):
            valid = False
        _require(valid, "invalid JSON reference")
    if "exact" in checks:
        value = checks["exact"]
        _require(_text(value) and value.strip() == value, "invalid exact reference")
        _require(not _rules(checks, value), "exact reference fails another rule")


def load_tasks(path):
    """Read UTF-8 JSONL. Reject the entire suite before inference on any bad task."""
    tasks, ids = [], set()
    try:
        with open(path, encoding="utf-8-sig") as stream:
            for number, line in enumerate(stream, 1):
                try:
                    obj = _decode(line)
                except (ValueError, RecursionError, InvalidOperation):
                    raise ValueError("task line %d needs valid JSON with unique keys" % number) from None
                try:
                    _require(type(obj) is dict and set(obj) <= _FIELDS, "unexpected task fields")
                    _require(_line(obj.get("id")), "expected a printable string id")
                    _require(obj["id"] not in ids, "duplicate id")
                    _require(_text(obj.get("prompt")), "missing or invalid prompt")
                    _require(obj.get("system") is None or _text(obj["system"]), "invalid system")
                    _require(obj.get("tag") is None or _line(obj["tag"]), "invalid tag")
                    _validate_checks(obj.get("checks"))
                except ValueError as exc:
                    raise ValueError("task line %d: %s" % (number, exc)) from None
                ids.add(obj["id"])
                tasks.append({"id": obj["id"], "prompt": obj["prompt"],
                              "system": obj.get("system"), "tag": obj.get("tag"),
                              "checks": obj["checks"]})
    except (UnicodeError, OSError):
        raise ValueError("could not read tasks as UTF-8") from None
    _require(tasks, "empty task suite")
    return tasks


def grade(task, answer, finish_reason):
    """Apply every rule. Only fixed codes leave the grader, never submitted text."""
    _require(isinstance(task, dict), "invalid task")
    checks = task.get("checks")
    _validate_checks(checks)
    failed = []
    if finish_reason in ("length", "max_tokens"):
        failed.append("truncated")
    elif finish_reason != "stop":
        failed.append("invalid_finish")
    if not _clean(answer):
        failed.append("invalid_answer")
    elif not _text(answer):
        failed.append("empty_answer")
    else:
        failed.extend(_rules(checks, answer))
    return {"passed": not failed, "failed": failed}
