"""Convert paired, non-streaming chat requests and replies into one private export."""
import json
import os
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "harness"))
import text_screen as screen  # noqa: E402
from text_screen import require  # noqa: E402


# Additional request fields can change the task even when messages match.
REQUEST_FIELDS = {"messages", "model", "stream", "n", "temperature", "top_p", "seed",
                  "stop", "max_tokens", "max_completion_tokens", "frequency_penalty", "presence_penalty"}


def convert(pair, seen):
    require(set(pair) == {"task_id", "request", "response"}, "expected_chat_pair")
    request, reply = pair["request"], pair["response"]
    require(isinstance(request, dict) and request.get("stream", False) is False
            and type(request.get("n", 1)) is int and request.get("n", 1) == 1, "expected_one_request")
    require(request.keys() <= REQUEST_FIELDS, "unsupported_request_field")
    if "model" in request:
        screen.label_hash(request["model"])
    messages = request.get("messages")
    require(isinstance(messages, list) and len(messages) in (1, 2)
            and all(isinstance(m, dict) and set(m) == {"role", "content"}
                    and isinstance(m["content"], str) for m in messages)
            and messages[-1]["role"] == "user"
            and (len(messages) == 1 or messages[0]["role"] == "system"), "expected_text_messages")

    require(isinstance(reply, dict) and reply.get("object") == "chat.completion"
            and not reply.keys() & {"response_id", "prompt", "system", "answer", "finish_reason", "build"},
            "expected_chat_response")
    screen.label_hash(reply.get("model"))
    response_id = screen.label_hash(reply.get("id"))
    require(response_id not in seen, "duplicate_response_id")
    seen.add(response_id)
    choices = reply.get("choices")
    require(isinstance(choices, list) and len(choices) == 1 and isinstance(choices[0], dict),
            "expected_one_choice")
    choice = choices[0]
    message = choice.get("message")
    require(isinstance(message, dict) and message.get("role") == "assistant"
            and isinstance(message.get("content"), str) and "finish_reason" in choice, "expected_assistant_text")
    # A stop_reason could name a delimiter or a provider code. Never guess its meaning.
    require(all(o.get("stop_reason") is None for o in (reply, choice, message)), "resolve_stop_reason")
    # Keep completion evidence for the normal importer. Derive the inputs from the
    # recorded request, never from the expected task or the response's ordinal.
    return dict(reply, response_id=reply["id"], id=pair["task_id"], prompt=messages[-1]["content"],
                system=messages[0]["content"] if len(messages) == 2 else None,
                answer=message["content"], finish_reason=choice["finish_reason"])


def run(suite, captures, output):
    require(not os.path.lexists(output), "new_output_required")
    tasks = screen.text_checks.load_tasks(suite)
    seen = set()
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        pending = Path(tmp) / "answers"
        with captures.open(encoding="utf-8-sig") as src, pending.open("xb") as dst:
            os.chmod(pending, 0o600)
            for line in src:
                row = convert(screen.parse(line), seen)
                dst.write(screen.canonical(row) + b"\n")
        # Validate the exact bytes before making any answer file available.
        screen.import_answers(pending, tasks, None)
        os.link(pending, output)
    return {"status": "converted", "tasks": len(tasks)}


def main():
    if len(sys.argv) != 4:
        print("Usage: from_chat.py TASKS.jsonl CAPTURES.jsonl NEW_ANSWERS.jsonl")
        return 2
    try:
        report = run(*(Path(p) for p in sys.argv[1:]))
    except screen.Invalid as exc:
        report = {"status": "invalid", "reason": str(exc)}
    except (OSError, KeyError, TypeError, ValueError, OverflowError, RuntimeError):
        report = {"status": "invalid", "reason": "check_inputs_or_output"}
    print(json.dumps(report, sort_keys=True))
    return 0 if report["status"] == "converted" else 2


if __name__ == "__main__":
    sys.exit(main())
