# The bundled tasks in detail

The [short guide](packs.md) says what the packs are for. This page has every task kind, sign, real run and limit.

A pack is a task file that comes with quantcheck. It is in the same format as your own task files, and the same
rules check the answers. You need no task file of your own for a first run.

Both packs were run on two sizes of one small real model on 2026-12-22, `smoke` in its versions 1 and 2. See
[Real runs](#real-runs).

## List the packs

`quantcheck packs` prints one line for each pack. `quantcheck packs --details` prints their versions, task counts and SHA-256, the
limit that `quick` uses, what the tasks were written to find, what they do not show, and what was seen in real runs. `quantcheck
packs --json` prints the same as JSON, with the kinds for each task. `quantcheck packs show NAME` prints the questions without
accents, and the path of the bundled file, which has the rules too.

| Pack | Version | Tasks | Question |
|---|---|---|---|
| `smoke` | 2 | 22 | does the model function at all |
| `format` | 1 | 12 | does it keep to a given form, and does the system message reach it |

A pack gets a new version number when a task changes. A record belongs to one SHA-256 of a pack. Records of two versions
cannot be compared: `quantcheck text` refuses them with `different_suite_or_grader`, and `quick` and `sweep` say what to do. To compare with an old record, ask the
old build again. The version is also in the `index.json` of a sweep and in the file of `--json`.

## Use a pack

Write `builtin:NAME` where a command takes `--tasks`:

```sh
quantcheck text --tasks builtin:smoke --answers answers.jsonl --min-passed 17
```

This works in `quantcheck text`, `quantcheck endpoint`, `quantcheck card`, `quantcheck quick` and `quantcheck sweep`.
`quick` and `sweep` also have `--pack NAME`, and they use `smoke` if you name no tasks.

A file of yours is never replaced by a pack. `--tasks smoke` is a file named `smoke`. If you have a file with the name
`builtin:smoke`, the command stops and asks you to write `./builtin:smoke` for it.

The [GitHub Action](action.md) takes `tasks: builtin:NAME` too. `compare`, `screen`, `check-exports` and `review` do not
take packs.

**Licence.** The packs are not in the list of `LICENSE-DATA`, so they fall under the licence of the code, the MIT License. The file
`smoke_suite_v1.json` of the code screen is another suite and is under CC BY 4.0.

## What the tasks were written to find

Each task names one or more kinds of failure. The first kind is the `tag` of the task in the file. The complete list is
in `packs.json` next to the task files.

| Kind | Meaning |
|---|---|
| `empty_answer` | the model answers with nothing |
| `repetition` | the model repeats a token, a word or a line and does not stop |
| `garbled_text` | the answer is made of broken characters or of words without sense |
| `wrong_language` | the answer is in another language than the one asked for |
| `special_tokens` | tokens of the chat template show up in the answer |
| `instruction_ignored` | the model does not do what the prompt asks, or adds a lot of text |
| `system_ignored` | the system message has no effect, for example because the chat template drops it |
| `cut_off` | the answer stops before its end or hits the token limit |
| `arithmetic` | a sum with small numbers is wrong |
| `copying` | a short text is not copied as it is |
| `json_shape` | the answer is not the JSON that was asked for |
| `list_shape` | the answer does not have the lines or items that were asked for |
| `extra_text` | there is text around the answer, such as a greeting, a code fence or a period |

This is what a task was made for. It is not what was seen in an answer. A failed task shows only that a rule was broken. In
a real run a build answered `Red` for the color of a ripe banana. That task was written to find empty answers, broken text and
loops, and the answer was none of these. So `quick` says which rules failed, and names the kinds only with
`--show-answers`. What the answers show is read from the answers, see [Signs](#signs).
The [rule guide](../examples/text/CONTRACT.md) explains each rule.

## Signs

`quick` and `sweep` read the saved answers once more and count simple signs. This is our own reading. It is not a part of the
grader or of the record, and no sign changes a result or an exit code. The option `--min-system-passed` is a limit that you set,
and not a sign. All answers are counted, also those of passed tasks.

| Column in `sweep` and `--json` | Exact meaning |
|---|---|
| `empty_answers` | Answers that are empty or have only white space. |
| `answers_at_token_limit` | Answers with the finish reason `length` or `max_tokens` in the record. Answers of the next row are not counted here. |
| `answers_without_finish_reason` | Answers that the server ended without a finish reason. The record has `length` for them, so the rules count them as cut. The number is read from the answers file, see the [command guide](cli-reference.md#ask-a-running-server). |
| `largest_identical_group` | The number of answers in the largest group of answers that are the same text. Empty answers are left out, and white space around an answer is ignored. 0 means that no two are the same. |
| `repeating_answers` | Answers in which one piece of 1 to 80 characters comes at least 4 times in a row, and this stretch has at least 20 characters and is more than half of the answer. White space counts as one space each time. A last piece that is cut counts as part of the stretch. |
| `answers_with_markers` | Answers that contain one of the marker strings listed below. |
| `answers_with_thinking` | Answers that start with a thinking block in one of the forms of the [quick guide](quick-reference.md#models-that-reason-first), or that have `</think>` anywhere and no `<think>` before it. So an answer that only names this tag is counted too. |
| `failed_system_tasks`, `system_tasks` | Failed tasks that have a system message, and all tasks that have one. |

The marker strings are those that every task of `smoke` excludes: `<|`, `|>`, `<` with the wide bar U+FF5C, `<s>`, `</s>`,
`<eos>`, `<bos>`, `<pad>`, `<unk>`, `<end_of`, `<start_of`, `<0x`, `[INST]`, `[/INST]`, `[PAD`, `[UNK`, the tokenizer signs
U+2581, U+0120 and U+010A, and the character U+FFFD that stands for broken text.

A sign describes answers. It does not say what the cause is or that a model is bad. In a task file of your own, two tasks
can have the same right answer, and a marker can be a part of a right answer. The signs are few and simple: a text that is
nonsense in another way has none of them.

## Pack smoke

The tasks are easy on purpose: name the color of a banana, count to five, copy a code, add 6 and 7. The rules leave room
for normal differences, such as `Yellow.` or `yellow`, or a comma without a space. A long answer around the right word fails, because a model that
talks on and a model in a loop look alike to a rule.

The rules look for fixed pieces of text, so they have limits:

- An answer that has the right piece and also something wrong can pass, for example `13 or 14`.
- The lists of loops and template tokens are finite. A loop of a few short sentences that ends by itself, or a token that
  is not in the list, can pass.
- A right answer in capital letters, such as `YELLOW`, fails most tasks. A rule cannot say "in any case". In the real runs two
  files answered `GREEN OVER` to `last-word` and failed it for this reason, although the system message had reached the model.
  They are the Q3_K_M and Q3_K_S files under [Real runs](#real-runs).
- Where a prompt asks for one word, for the name only or for digits, a long sentence or `Thirteen` fails. A code fence around
  the right answer fails only `say-yes`, whose prompt forbids it. The other 21 tasks accept it.
- `copy-list` needs an exact copy, so `Red` with a capital letter or `tired` in place of `red` fails. A word in front of the
  line, as in `dark red`, can pass.
- `last-word` needs `OVER` as a word of its own. An answer that begins with `OVER` and then goes on with `Grass`, `Green`,
  `The` or `It` fails with a space, a line break, a comma, a colon or a period between them. Other forms can pass, and so can
  other text after `OVER`, although the rule for the model was to end with it.
- `shop-address` needs the number 58 and the street name. `158` fails. The number twice in a row fails with a space, a line
  break, a comma or a period between them. Other forms, such as a colon, can pass. More text, such as a wrong city, can pass.
  A right answer that names the street twice, such as `We are on Walnut Street, 58 Walnut Street.`, can fail.

`quick` asks for 17 of the 22 tasks. That is 80 percent, rounded down. The table under
[What the smoke pack saw in a real run](#what-the-smoke-pack-saw-in-a-real-run) has the figures behind it. Two unchanged
builds of one model family are too few to call this limit settled. `sweep` has no default limit.

Three tasks have a system message: a name, the address of a made-up shop, and a rule for how to end an answer. If the system message
does not reach the model, these three can fail and the rest can pass. That alone is within the limit of `quick`. The sign for
failed tasks with a system message shows it. To make it fail the run, give `quick` or `sweep` the option
`--min-system-passed 1`, see [Limits and exit codes](quick-reference.md#limits-and-exit-codes).

The option is off by default, because some model families have a chat template that drops or refuses a system message by design.
A default limit on these tasks would fail builds that are as their makers made them. The sign is read in every run, and if it is
off, all three tasks failed and most of the others passed, a hint names the option that turns the sign into a limit.

One task is in Spanish. A model without Spanish, or without a system message in its chat template, can fail tasks for that
reason.

A model that prints its reasoning in the answer fails most tasks, because the answers get too long. A model that reasons
first and hides it can hit the limit of 96 tokens with no text, and then fails too. See
[Models that reason first](quick-reference.md#models-that-reason-first).

What it does not show: how good the model is, that it is fit for your use, or how much a quantization level costs. For the last
question see `quantcheck compare` and `quantcheck screen` in the [command guide](cli.md).

## Pack format

These tasks ask for a JSON object with given keys, a list with a given number of lines, a one-word answer, and an
answer that follows a system message. The rules are strict. A code fence around the JSON or a period after a label
fails the task.

**A low count on this pack is not a sign of a defect.** In a real run an unchanged build passed 5 of 12, and a smaller one
4 of 12. Both put their JSON in a code fence in all five JSON tasks that have no system message, although the prompts forbid
it. The grader has no rule that accepts JSON inside a code fence. So `quick` sets no limit for this pack. It is of use
against a baseline: compare the counts with those of a build that you trust.

## How the tasks were made

The tasks were written for quantcheck on 2026-12-22. Version 2 of `smoke` came on the same day, after the runs of version 1. It has
two more tasks with a system message, clearer prompts for `say-yes`, `small-sum` and `birds-left`, wider rules for five
other tasks and a stricter rule for `copy-list`. No text was copied from a benchmark, a book or a web page. The
people, places and codes in them are made up, except for common facts such as the capital of France.

A test runs each pack through `harness/text_screen.py`:

- A made-up file with the right answers passes every task.
- For each kind there are typical broken answers, for example an empty text, a repeated word, the right answer with
  `<|im_end|>` after it, or a sentence in another language. Each of these samples fails every task that names this kind.
  Other broken answers of the same kind can pass.
- For `smoke` there are also wrong answers near the right one, such as `6 + 7 = 14`, which all fail, and right answers in
  other words, such as `Apple is a fruit.`, which all pass.
- A model that only repeats the prompt passes no task.

## Real runs

All on 2026-12-22 on one Mac (Apple silicon), at temperature 0, seed 42 and at most 96 tokens for one answer. The model was
qwen2.5-coder instruct with 1.5 billion and with 0.5 billion parameters. The unchanged builds are Q4_K_M. The defects were made on
purpose. For the wrong chat formats, a helper wrote the prompt and used the raw mode of the server.

### What the smoke pack saw in a real run

This is version 2 of `smoke`, 22 tasks, SHA-256 `85068797139d8125f9cfe8b7b771a5146fb9146b6ee11e17a42a597236a2dc91`. The saved
answers are in `tests/fixtures/real_answers/v2`, and a test scores them again. Through a server, Ollama 0.40.25:

| What was asked | Passed | System tasks passed | Signs in the 22 answers |
|---|---|---|---|
| 1.5b, unchanged | 22 of 22 | 3 of 3 | none |
| 0.5b, unchanged | 19 of 22 | 2 of 3 | 1 failed task with a system message. It answered `Red` for the color of a ripe banana, `chair` for the fruit, and `Grass is green.` without the last word that the system message asks for |
| 1.5b, right chat format through the helper (control) | 22 of 22 | 3 of 3 | none |
| 1.5b, system message dropped | 19 of 22 | 0 of 3 | the 3 tasks with a system message failed, and no other |
| 1.5b, no chat format | 4 of 22 | 0 of 3 | 15 at the token limit, 6 repeating |
| 1.5b, the Llama 2 format | 0 of 22 | 0 of 3 | 19 with markers, 4 at the token limit, 2 repeating |
| 1.5b, without the line that starts the answer | 11 of 22 | 3 of 3 | 10 empty |
| 1.5b, 4,096 random bytes written into a copy of the file | 0 of 22 | 0 of 3 | 22 identical, 22 at the token limit, 22 repeating |
| 1.5b, 8 MiB of random bytes | 0 of 22 | 0 of 3 | the same |
| 1.5b, 128 MiB of random bytes | 0 of 22 | 0 of 3 | the same |
| 1.5b, 128 MiB of zero bytes | 5 of 22 | 2 of 3 | 4 at the token limit, 2 repeating |

On GGUF files, with `llama-server` of llama.cpp build b10434:

| File | Passed | System tasks passed | Failed tasks |
|---|---|---|---|
| 1.5b Q4_K_M, unchanged | 22 of 22 | 3 of 3 | none |
| 1.5b Q3_K_M, made from the Q4_K_M file | 21 of 22 | 2 of 3 | `last-word` |
| 1.5b Q3_K_S, made from the Q4_K_M file | 21 of 22 | 2 of 3 | `last-word` |
| 1.5b Q2_K, made from the Q4_K_M file | 21 of 22 | 3 of 3 | `birds-left` |
| 0.5b Q4_K_M, unchanged | 19 of 22 | 2 of 3 | `fruit-color`, `pick-fruit`, `last-word` |
| 0.5b Q3_K_M, made from the Q4_K_M file | 18 of 22 | 2 of 3 | the same three and `birds-left` |
| 0.5b Q2_K, made from the Q4_K_M file | 18 of 22 | 2 of 3 | the same three and `birds-left` |

The lower levels were made on this Mac with `llama-quantize --allow-requantize` from the Q4_K_M file and not from the
full-precision file. Such a file is worse than one of the same level made from full precision, so it is a harder case for the model
and an easier one for the pack.

What these runs say about the limits:

- 17 of 22 flags seven of the eight runs with a defect made on purpose. It does not flag the dropped system message, which passed
  as many tasks as the unchanged 0.5b build. `--min-system-passed 1` flags that one. A value of 2 gives the same results here. A
  value of 3 would flag the unchanged 0.5b build.
- **The count does not tell a lower quantization level from the Q4_K_M file.** All seven GGUF files are within the limit. With the
  Q4_K_M file as the baseline, each lower level was flagged for one newly failed task.

### The runs of the pack format

Version 1 on the unchanged builds with Ollama 0.40.25: 5 of 12 for 1.5b and 4 of 12 for 0.5b, the same counts in both runs of
that day. With the unchanged 1.5b build as the baseline, the four wrong chat formats newly failed 2 to 5 tasks.

### The runs of version 1 of smoke

Version 1 had 20 tasks, SHA-256 `268d2846849d88dcff5918ef0cbdc62040523719ae2e4e14778a916500a1bd8c`. It was run with Ollama
0.40.25. The signs were counted later from the saved answers, which are in `tests/fixtures/real_answers`. Records of version 1
cannot be compared with those of version 2.

| What was asked | Passed | Signs in the 20 answers |
|---|---|---|
| 1.5b, unchanged | 20 of 20 | none |
| 0.5b, unchanged | 18 of 20 | none. It answered `Red` for the color of a ripe banana and `chair` for the fruit |
| 1.5b, right chat format through the helper (control) | 20 of 20 | none |
| 1.5b, no chat format | 4 of 20 | 14 at the token limit, 6 repeating |
| 1.5b, the Llama 2 format | 0 of 20 | 18 with markers, 4 at the token limit, 2 repeating |
| 1.5b, system message dropped | 19 of 20 | the 1 task with a system message failed |
| 1.5b, without the line that starts the answer | 8 of 20 | 11 empty |
| 1.5b, 4,096 random bytes written into a copy of the file | 0 of 20 | 20 identical, 20 at the token limit, 20 repeating |
| 1.5b, 8 MiB of random bytes | 0 of 20 | the same |
| 1.5b, 128 MiB of random bytes | 0 of 20 | the same |
| 1.5b, 128 MiB of zero bytes | 4 of 20 | 4 at the token limit, 2 repeating |

A test gives version 2 the saved answers to the tasks whose prompt did not change. No answer of a run with a defect that failed
version 1 passes version 2.

### What the runs do not show

It is one model family in two sizes, two runtimes, one machine and one date. Overwritten bytes are not a bad quantization. These
were not run:

- another model family, and a model that reasons before it answers.
- a lower quantization level made from the full-precision file, and a file from the Hugging Face Hub (`hf:`).
- a hosted server, and any server other than Ollama 0.40.25 and `llama-server` b10434.
- Linux and Windows, and for the runs of version 2 a Python other than 3.9.6.
- more than five targets in one sweep with version 2. With version 1 it was six.
- `--key-header`, and `--strip-thinking` on a model that sends a thinking block. `--strip-thinking` and `--max-tokens-field`
  were run only with `quick`, on a model that sends no thinking block.

The tests ran on macOS on 2026-12-22 with Python 3.9.6 and 3.12.13.
