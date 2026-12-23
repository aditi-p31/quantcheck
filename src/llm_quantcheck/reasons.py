"""Why there is no result, in plain words: a look at a GGUF file, the reason codes of the text screen and the rule names.

Nothing here says that a file is broken because it did not load. It says what was seen and what to do next.
"""
import os
import re
import struct

from llm_quantcheck import doctor

# How a target without a result can go on, next to False (the same command can help) and True (it needs a new --out-dir).
CAUSE = "cause"  # the same command goes on once the cause that the reason names is gone
TARGET = "target"  # the target itself must be another one
POINTER = b"version https://git-lfs.github.com/spec/"
AGAIN = "Download the whole file again."
STOPPED = "A stopped download can leave such a file. " + AGAIN
OWN_SERVER = "Serve the model with a template of your own and use --base-url (in a sweep: a target with the address of that server)."
# Bytes for a block of weights and weights in a block, from ggml. Other types count as 0 bytes, so a sum is never too high.
BLOCKS = {"F32": (4, 1), "F16": (2, 1), "BF16": (2, 1), "Q4_0": (18, 32), "Q4_1": (20, 32), "Q5_0": (22, 32), "Q5_1": (24, 32),
          "Q8_0": (34, 32), "Q2_K": (84, 256), "Q3_K": (110, 256), "Q4_K": (144, 256), "Q5_K": (176, 256), "Q6_K": (210, 256)}


# ---------------------------------------------------------------- one GGUF file

def file_problem(root, path):
    """One or two sentences about a file that the text screen cannot use, or None. Reads the header and no weights.

    The names of folders are left out, because this text is saved.
    """
    from llm_quantcheck.outcome import shown
    name = shown(os.path.basename(path)) or "the file"
    if not os.path.exists(path):
        if os.path.islink(path):
            return "%s is a link to a file that does not exist. Correct the link, or name the file itself." % name
        return "the GGUF file is not found: %s. Check the name and the folder." % name
    if os.path.isdir(path):
        return "%s is a folder. Name the GGUF file in it." % name
    if not os.path.isfile(path):
        return "%s is not a normal file. Name a GGUF file." % name
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as stream:
            start = stream.read(len(POINTER))
    except OSError as exc:
        return "%s cannot be read (%s). Check who may read it." % (name, exc.strerror or type(exc).__name__)
    if not start:
        return "%s is empty (0 bytes). %s" % (name, STOPPED)
    if start == POINTER:
        return ("%s is a Git LFS pointer, a short text that stands for the real file (%d bytes). Run git lfs pull in its "
                "repository, or download the whole file." % (name, size))
    if start[:4] != b"GGUF":
        return ("%s does not start with the bytes GGUF, so it is not a GGUF file (%d bytes). Check the name. If the name is "
                "right, download the file again." % (name, size))
    reader = doctor.load(root, "gguf_meta")
    try:
        reader.read_header(path)
        return None
    except OSError as exc:
        return "%s cannot be read (%s)." % (name, exc.strerror or type(exc).__name__)
    except (ValueError, MemoryError, OverflowError, RecursionError) as exc:
        version = struct.unpack("<I", start[4:8])[0] if len(start) >= 8 else None
        if version in (None, 2, 3) and "file ends inside" in str(exc):
            return "%s starts like a GGUF file and ends inside its own header (%d bytes). %s" % (name, size, STOPPED)
    return ("quantcheck cannot read the header of %s%s. This does not show that the file is damaged. Run llama-server -m FILE to "
            "see if llama.cpp can load it. If it can, start it that way and use --base-url."
            % (name, "" if version in (2, 3) else ", which has the GGUF version number %d" % version))


def missing_bytes(root, path):
    """A sentence if the file is smaller than the tensors that its own header lists, else None."""
    from llm_quantcheck.outcome import shown
    try:
        size, header = os.path.getsize(path), doctor.load(root, "gguf_meta").read_header(path)
    except (OSError, ValueError, MemoryError, OverflowError, RecursionError):
        return None
    if header["version"] not in (2, 3):  # the layout of another version is not known here
        return None
    need = 0
    for tensor in header["tensors"]:
        weights = 1
        for length in tensor["shape"]:
            weights *= length
        block, each = BLOCKS.get(tensor["type"], (0, 1))
        need += weights // each * block
    if size >= need:
        return None
    return "%s has %d bytes, and the tensors that its header lists need at least %d. So the file is not complete. %s" % (
        shown(os.path.basename(path)) or "The file", size, need, STOPPED)


# ---------------------------------------------------------------- the reason codes of harness/text_screen.py

def _same(names, *entry):
    return dict.fromkeys(names.split(), entry)


# Code: what it means, what to do next, how a target can go on. A test compares the names with the source of the script.
CODES = {
    "check_inputs_or_output": (
        "a file could not be read or written, or llama-server could not be started or gave a reply in an unknown form",
        "Check that the disk has room, that the files can be read, and that the llama-server that is used runs on this machine",
        CAUSE),
    "server_failure": (
        "llama-server ended or did not get ready with this file, or it failed during the run",
        "Start llama-server -m FILE by hand and read its last lines. An incomplete file, too little memory and a llama.cpp that "
        "is too old for the model can all cause this", CAUSE),
    "missing_llama_server": ("llama-server is not found", "Install llama.cpp, or name its folder with --llama-bin", CAUSE),
    "missing_chat_template": (
        "the file has no chat template, which can be normal for a base model. A run on a GGUF file needs one",
        OWN_SERVER.rstrip("."), TARGET),
    "expected_single_gguf": (
        "the file is one part of a split model, or it lists no tensors",
        "Join the parts with llama-gguf-split --merge and name the joined file, or serve the model and use its address", TARGET),
    "missing_tokenizer": ("the file has no tokenizer that can be read", "Use a GGUF file with a complete tokenizer", TARGET),
    "served_template_changed": (
        "llama-server used another chat template than the one in the file",
        "Unset the variables that give llama-server a template, such as LLAMA_ARG_CHAT_TEMPLATE, or serve the model and use its "
        "address", CAUSE),
    "runtime_or_model_changed": ("the model file or llama-server changed during the run",
                                 "Wait until nothing writes to them, then run it again", False),
    "insufficient_context": ("a prompt and its answer do not fit into the context of 4096 tokens",
                             "Use a smaller --max-tokens or shorter tasks", True),
    "invalid_max_tokens": ("the value of --max-tokens cannot be used with a GGUF file", "Give a number below 4096", True),
    "suite_changed": ("the task file changed during the run", "Run it again when nothing writes to the file", False),
    **_same("new_outputs_required output_collision", "an output file already exists or two have the same name",
            "Give new names, or a new --out-dir", True),
    **_same("unexpected_response invalid_finish invalid_answer invalid_usage wrong_task inconsistent_chat_choice "
            "inconsistent_native_finish incomplete_response contradictory_truncation",
            "a reply of the server has a form that cannot be scored, for example a tool call, an error or counts that do not fit",
            "Ask the server one task by hand and look at its reply. Another version of the server can help", CAUSE),
    **_same("mixed_service_identity invalid_service_label", "the replies do not all name the same model, or a name cannot be used",
            "Check that one model answers all tasks, then start with a new --out-dir", True),
    **_same("damaged_record invalid_source unsupported_record_reimport_or_rerun invalid_decoding incomplete_record "
            "invalid_record_row wrong_prompt_lengths expected_object duplicate_key nonfinite_json invalid_or_duplicate_id "
            "unmatched_answers input_mismatch missing_build select_build unexpected_build",
            "a saved record or answers file was changed, is damaged or is from another version of quantcheck",
            "Ask the model again with a new --out-dir", True),
    "different_suite_or_grader": ("the record is about another task file, another version of the pack or another grader",
                                  "Ask the old build again with these tasks and this version of quantcheck", True),
    "incompatible_sources": ("a record of a server and a record of a GGUF file cannot be compared",
                             "Use a baseline of the same kind", True),
    "incompatible_live_inputs": (
        "the two GGUF files have another chat template or tokenizer, or were run with another llama-server or --max-tokens",
        "Use a baseline that was made with the same ones", True),
    "same_export_build": ("the baseline and the run have the same answers file",
                          "Use the record of another run as the baseline", True),
    "no_passing_baseline_tasks": ("no task passed in the baseline, so there is nothing to compare with",
                                  "Use another baseline", True),
    **_same("arguments baseline_required conflicting_policy_options expected_live_model invalid_minimum "
            "expected_service_export invalid_expected_answers_sha256 unexpected_reported_model unexpected_build_label "
            "unexpected_answers_sha256", "the text screen does not take these options together",
            "Look at the options in --help", True),
}
MARK = "Code of the text screen: "


def meaning(code):
    return CODES[code][0] if code in CODES else "a reason that this command does not know"


def explain(code):
    """The meaning, the next step and the code itself."""
    meaning, step, _ = CODES.get(code, ("the text screen gave a reason that this command does not know",
                                        "Look for the code in harness/text_screen.py", CAUSE))
    return "%s. %s. %s%s." % (meaning, step, MARK, code)


def with_look(root, path, reason):
    """The reason of a failed load, with the sizes in place of the general advice if they show that the file is cut."""
    short = missing_bytes(root, path)
    return reason.replace(CODES["server_failure"][1] + ".", short) if short else reason


def change(code):
    return CODES.get(code, (None, None, CAUSE))[2]


def code_in(reason):
    """The code in a text of explain(), or None."""
    found = re.search(re.escape(MARK) + r"(\w+)", reason or "")
    return found and found.group(1)


# ---------------------------------------------------------------- the rules of harness/text_checks.py

RULES = {
    "truncated": "the answer hit the token limit",
    "invalid_finish": "the finish reason is not a normal end",
    "invalid_answer": "the answer has characters that are not text",
    "empty_answer": "the answer has no text",
    "invalid_json": "the whole answer is not valid JSON",
    "exact": "the answer is not exactly the expected text",
    "raw_one_of": "the answer is none of the allowed texts, white space included",
    "json_equals": "the JSON has other keys, values or types than expected",
    "contains": "a needed text is missing",
    "excludes": "an unwanted text is there",
    "line_count": "the number of lines is wrong",
    "bullet_count": "the lines are not the expected number of items that start with a hyphen",
    "max_words": "the answer has too many words",
}


def rule_words(codes):
    return " ".join("%s: %s." % (code, RULES[code]) for code in RULES if code in codes)


def allowed_fields(root, message):
    """What our commands add to a message of the task loader."""
    checks = doctor.load(root, "text_checks")
    rules = " Rules in checks: %s." % ", ".join(checks.CHECK_NAMES) if "rules" in message else ""
    return " Allowed fields: id, prompt, system, tag, checks.%s" % rules
