"""What saved answers show: counts of simple signs, and thinking blocks at the start of an answer.

This is our own reading of the answers. The grader and the record of the text screen know nothing of it, and it changes
no result and no exit code. docs/packs-reference.md defines each sign.
"""
import operator

# Every smoke task excludes these strings too.
MARKERS = ("<|", "|>", "<\uff5c", "<s>", "</s>", "<eos>", "<bos>", "<pad>", "<unk>", "<end_of", "<start_of", "<0x",
           "[INST]", "[/INST]", "[PAD", "[UNK", "\u2581", "\u0120", "\u010a", "\ufffd")
# (name, start, end) of a thinking block. docs/quick-reference.md names the page where each form was read.
THINKING = (
    ("<think>", "<think>", "</think>"),
    ("[THINK]", "[THINK]", "[/THINK]"),
    ("<seed:think>", "<seed:think>", "</seed:think>"),
    ("<|START_THINKING|>", "<|START_THINKING|>", "<|END_THINKING|>"),
    ("<|channel>thought", "<|channel>thought", "<channel|>"),
    ("<|channel|>analysis", "<|channel|>analysis<|message|>", "<|end|><|start|>assistant<|channel|>final<|message|>"),
)
REASONING_FIELDS = ("reasoning", "reasoning_content")
UNIT, TIMES, SPAN = 80, 4, 20  # longest unit, fewest repeats, shortest stretch, see repeats()
# Column names, in the order of the output.
NAMES = ("empty_answers", "answers_at_token_limit", "answers_without_finish_reason", "largest_identical_group",
         "repeating_answers", "answers_with_markers", "answers_with_thinking", "failed_system_tasks", "system_tasks")
NO_START = "</think> without a start"


def thinking(text):
    """(form, length of the block or None if it has no end) of a thinking block at the start of a text, or None.

    A chat format can put <think> in the prompt. Then the answer has only the end of the block. So all text before a lone
    </think> counts as the block, whatever it is.
    """
    begin = len(text) - len(text.lstrip())
    for name, start, end in THINKING:
        if text.startswith(start, begin):
            at = text.find(end, begin + len(start))
            return name, None if at < 0 else at + len(end)
    at = text.find("</think>")
    return (NO_START, at + len("</think>")) if at >= 0 and "<think>" not in text[:at] else None


def repeats(text):
    """True if one piece of 1 to 80 characters, at least 4 times in a row, fills more than half of the answer.

    White space counts as one space each time. The stretch needs 20 characters, so "1000000" is no repetition. A cut last
    piece belongs to the stretch.
    """
    text = " ".join(text.split())
    for size in range(1, min(UNIT, len(text) // TIMES) + 1):
        same = bytes(map(operator.eq, text, text[size:]))  # 1 where a character comes again one piece later
        stretch = max(map(len, same.split(b"\0"))) + size
        if stretch >= max(TIMES * size, SPAN) and 2 * stretch > len(text):
            return True
    return False


def read(tasks, rows, failed, unexplained=()):
    """The signs of one record. "rows" are its answers in the order of the tasks, "failed" the numbers of failed tasks.

    "unexplained" are the numbers of answers for which the server gave no finish reason. The record has "length" for them.
    """
    texts = [row["answer"] for row in rows]
    full = [text.strip() for text in texts if text.strip()]
    group = max(map(full.count, set(full)), default=0)
    system = {number for number, task in enumerate(tasks, 1) if task["system"] is not None}
    return dict(zip(NAMES, (
        len(texts) - len(full), sum(row["finish_reason"] in ("length", "max_tokens") and number not in unexplained
                                    for number, row in enumerate(rows, 1)), len(unexplained),
        group if group > 1 else 0, sum(map(repeats, texts)), sum(any(m in text for m in MARKERS) for text in texts),
        sum(thinking(text) is not None for text in texts), len(system & set(failed)), len(system))))


def lines(found, texts, failed, max_tokens, advice):
    """The signs in words that describe answers. "texts" are all answers, "advice" what to do about thinking blocks."""
    total = len(texts)
    known = (
        ("empty_answers", "empty or only white space"),
        ("answers_at_token_limit", "at the token limit (%d)" % max_tokens),
        ("answers_without_finish_reason", "ended by the server without a finish reason. The rules count them as cut (truncated)"),
        ("largest_identical_group", "identical to each other"),
        ("repeating_answers", "filled for the most part by one short piece of text that repeats"),
        ("answers_with_markers", "with a marker of a chat format or a tokenizer in the text, such as <|im_end|> or [/INST]"),
        ("answers_with_thinking", "with a thinking block at the start, or a </think> without its start. " + advice))
    lines = ["  %d of %d answers: %s" % (found[name], total, words) for name, words in known if found[name]]
    if found["failed_system_tasks"]:
        lines.append("  %d of the %d tasks with a system message failed" % (found["failed_system_tasks"], found["system_tasks"]))
    if lines:
        return lines
    line = ("  None of these signs: empty, at the token limit, without a finish reason, identical, repeating, chat format "
            "markers, thinking block"
            + (", failed task with a system message." if found["system_tasks"] else "."))
    if failed:
        words = max(len(texts[number - 1].split()) for number in failed)
        line += " The %s of at most %d word%s that %s rules do not accept." % (
            "failed task has an answer" if len(failed) == 1 else "%d failed tasks have answers" % len(failed), words,
            "" if words == 1 else "s", "its" if len(failed) == 1 else "their")
    return [line]


def without_thinking(reply):
    """Take one leading thinking block, and a reasoning field next to the text, out of a chat reply.

    Returns (reply, what was removed or None). A block without an end stays, because nothing shows where the answer begins.
    """
    try:
        message = reply["choices"][0]["message"]
        text = message["content"]
    except (KeyError, IndexError, TypeError):
        return reply, None
    if not isinstance(message, dict) or not isinstance(text, str):
        return reply, None
    fields = [name for name in REASONING_FIELDS if message.get(name)]
    block = thinking(text)
    removed = {"fields": fields} if fields else {}
    message = {k: v for k, v in message.items() if k not in fields}
    if block and block[1] is not None:
        removed.update(form=block[0], characters=block[1])
        message["content"] = text[block[1]:].lstrip()
    if not removed:
        return reply, None
    return dict(reply, choices=[dict(reply["choices"][0], message=message), *reply["choices"][1:]]), removed
