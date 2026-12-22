# The bundled task packs

A pack is a task file that comes with quantcheck. It is in the same format as your own task files, and the same
rules check the answers. You need no task file of your own for a first run.

**Not yet tried on real models.** The packs were checked with made-up answers only. See [Real runs](#real-runs).

## List the packs

`quantcheck packs` prints the packs with their task counts, their SHA-256, what they look for and what they do not
show. `quantcheck packs --json` prints the same as JSON, with the kinds for each task. `quantcheck packs show NAME`
prints the path of the bundled file.

| Pack | Tasks | Question |
|---|---|---|
| `smoke` | 20 | does the model function at all |
| `format` | 12 | does it keep to a given form, and does the system message reach it |

## Use a pack

Write `builtin:NAME` where a command takes `--tasks`:

```sh
quantcheck text --tasks builtin:smoke --answers answers.jsonl --min-passed 20
```

This works in `quantcheck text`, `quantcheck endpoint`, `quantcheck card`, `quantcheck quick` and `quantcheck sweep`.
`quick` and `sweep` also have `--pack NAME`, and they use `smoke` if you name no tasks.

A file of yours is never replaced by a pack. `--tasks smoke` is a file named `smoke`. If you have a file with the name
`builtin:smoke`, the command stops and asks you to write `./builtin:smoke` for it.

`compare`, `screen`, `check-exports` and `review` do not take packs.

## What the tasks look for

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

A failed task shows that its rule was broken. It does not prove the kind. For example, an empty answer also fails the
task that looks for wrong sums. Read the names of the failed rules, and read the answer itself with
`quantcheck quick --show-answers`. The [rule guide](../examples/text/CONTRACT.md) explains each rule.

## Pack smoke

The tasks are easy on purpose: name the color of a banana, count to five, copy a code, add 6 and 7. The rules leave room
for normal differences, such as `Yellow.` or `yellow`. A long answer around the right word fails, because a model that
talks on and a model in a loop look alike to a rule.

The rules look for fixed pieces of text, so they have limits:

- An answer that has the right piece and also something wrong can pass, for example `13 or 14`.
- The lists of loops and template tokens are finite. A loop of a few short sentences that ends by itself, or a token that
  is not in the list, can pass.
- A right answer in an unusual form can fail, for example `YELLOW`, or the days of the week on separate lines.

We expect a model of about one billion parameters that works to pass every task. This expectation is not yet tested on
real models. A task that such models fail will be dropped or changed, and the SHA-256 of the pack changes with it.

One task is in Spanish, and one has a system message. A model without Spanish or without a system message in its chat template can
fail these for that reason.

A model that prints its reasoning in the answer fails most tasks, because the answers get too long. A model that reasons
first and hides it can hit the limit of 96 tokens with no text, and then fails too. `quick` and `sweep` print a note in that
case. Try a larger `--max-tokens`.

What it does not show: how good the model is, or that it is fit for your use.

## Pack format

These tasks ask for a JSON object with given keys, a list with a given number of lines, a one-word answer, and an
answer that follows a system message. The rules are strict. A code fence around the JSON or a period after a label
fails the task.

A small model that works can fail some of them. So `quick` sets no limit for this pack. Compare the counts with those of
a build that you trust.

## How the tasks were made

The tasks were written for quantcheck on 2026-12-22. No text was copied from a benchmark, a book or a web page. The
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

None has been made yet. The tests ran on macOS on 2026-12-22 with Python 3.9.6 and 3.12.13, with made-up answers.
Linux and Windows were not tried.
