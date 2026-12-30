"""Observe the active Ollama model and check its window after each reply."""
import argparse
import http.client
import time
from urllib.error import HTTPError

from llm_quantcheck import card, endpoint
from llm_quantcheck.outcome import Stop


class TooSmall(Stop):
    """The requested minimum was measurably missed."""


def positive(text):
    try:
        value = int(text)
        if 0 < value < 2**31:
            return value
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("expected a positive whole number below 2147483648")


def canonical(name):
    """An untagged Ollama model defaults to :latest. A registry port is not a tag."""
    if isinstance(name, str) and name.strip():
        return name if ":" in name.rsplit("/", 1)[-1] else name + ":latest"
    return None


def loaded_models(server):
    """Retry a transient failure of the status request once, without resending a question."""
    for attempt in range(2):
        if attempt:
            time.sleep(endpoint.PAUSE)
        try:
            raw, _ = server.send(server.root + "/api/ps")
            return card.parse(raw.decode("utf-8")).get("models")
        except HTTPError as exc:
            exc.close()
            if exc.code not in (408, 429, 500, 502, 503, 504):
                return None
        except (OSError, http.client.HTTPException):
            continue
        except (ValueError, endpoint.EndpointError, card.Refused):
            return None
    return None


def active(server, model, before):
    # Do not use the trained maximum, configured default, or another loaded model as a fallback.
    rows = loaded_models(server)
    matches = []
    if isinstance(rows, list):
        for row in rows:
            if not isinstance(row, dict):
                return None
            identities = {canonical(row[k]) for k in ("name", "model") if k in row}
            if not identities or None in identities:
                return None
            if model in identities:
                if len(identities) != 1:
                    return None
                matches.append(row)
        if before and not matches:
            return {}  # Cold model. The first real question can load it.
    if len(matches) == 1:
        count = matches[0].get("context_length")
        if type(count) is int and 0 < count < 2**31:
            return matches[0]
    return None


def record(server, requested, reply, context, previous_digest):
    model = canonical(requested)
    before = reply is None
    if not model or (not before and canonical(reply.get("model")) != model):
        raise Stop("--min-ollama-context: the reply did not confirm the requested model. Check --model.")
    row = active(server, model, before)
    if row is None:
        raise Stop("--min-ollama-context: active context unknown. Check ollama ps and that /api/ps reports "
                   "one matching loaded model with a context_length. After ollama cp, the original tag "
                   "may still be loaded. Try the name shown by ollama ps.")
    if not row:
        return None
    digest = row.get("digest")
    if digest is not None and (not isinstance(digest, str) or not digest.strip()):
        raise Stop("--min-ollama-context: invalid model digest in /api/ps.")
    if digest and previous_digest and digest != previous_digest:
        raise Stop("--min-ollama-context: the loaded model changed during this run. Check the Ollama tag.")
    count = row["context_length"]
    if before:
        # A request can reload the same weights with a different window.
        context["before"] = count
    else:
        context["observed"].append(count)
        if count < context["minimum"]:
            raise TooSmall("Ollama reports a context of %d tokens, below the required %d. Stopped before scoring the run."
                           % (count, context["minimum"]))
    return digest or previous_digest


def check_baseline(data, minimum):
    if minimum is None and "ollama_context" not in data:
        return
    check = data.get("ollama_context")
    if not minimum or not isinstance(check, dict) or type(check.get("minimum")) is not int or check["minimum"] != minimum:
        raise Stop("both runs need the same --min-ollama-context setting. A past window cannot be inferred.")
    values = check.get("observed")
    initial = check.get("before", minimum)
    model = canonical(data.get("model_requested"))
    replies = [row["reply"] for row in data["rows"] if row["reply"] is not None]
    if not model or any(canonical(reply.get("model")) != model for reply in replies):
        raise Stop("the Ollama replies do not confirm the requested model.")
    if (type(initial) is not int or not 0 < initial < 2**31 or not isinstance(values, list) or not values
            or len(values) != len(replies)
            or any(type(n) is not int or not minimum <= n < 2**31 for n in values)):
        raise Stop("missing or invalid Ollama context measurements.")
