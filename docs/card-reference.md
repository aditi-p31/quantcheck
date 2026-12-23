# quantcheck card in detail

The [short guide](card.md) shows how to make and check a card. This page has every rule and limit.

`quantcheck card` prints a short text about one saved result. You can paste it into a model card
or a README. A reader who has the saved result can check with one command that the text says the
same as the result. The limits of a `quantcheck text` record are the exception. They are not in the
record, so a card of such a record starts with the measured counts.

## Get the command

Install from a checkout, in a virtual environment, as the [command guide](cli.md) describes:

```sh
git clone https://github.com/aditi-p31/quantcheck
python3 -m pip install ./quantcheck
```

Do not install the PyPI package named `quantcheck`. It is a different project. This package will be
named `llm-quantcheck` on PyPI. It was not there on 2026-12-21.

## Two examples

This is the unedited output for the code screen record that is bundled with QuantCheck. Run the
command in the folder of the checkout:

```sh
quantcheck card examples/intoto/qwen2.5-coder-3b-instruct-q2_K
```

```markdown
<!-- quantcheck.card.v1 begin -->
### QuantCheck: 15-task code screen

**Result: review_required.** 0 of 15 tasks solved. The screen asks for 9.

| Fact | Value |
| --- | --- |
| Tool | [QuantCheck](https://github.com/aditi-p31/quantcheck), version 3.4.1 |
| Recorded at | 2026-11-17T17:36:13Z |
| Model | `qwen2.5-coder:3b-instruct-q2_K` |
| Tasks solved | 0 |
| Tasks | 15 |
| Threshold | 9 |
| Score source | recorded_per_task, rescored: no, authenticated: no |
| Ollama | 0.32.6 |
| SHA-256 of the model layer | `14c4247b8ce438992cf4fb41d5461ff9d3730a561345c47a224d21ea90f8545e` |
| SHA-256 of the manifest | `ae1e7fbfd6ff76dba6c0f222b4fe17bf57181855316e68a860fe782688448583` |
| SHA-256 of the served template | `1e65450c30670713aa47fe23e8b9662bdf4065e81cc8e3cbfaa98924fcc0d320` |
| Saved result | statement.json, SHA-256 `f84c468053eaacef5fe0ce4201d1e23a01a05ffafc94380da505bd2f14fea3ee` |

Check this block against the saved result: `quantcheck card --check CARD.md RESULT_FOLDER`
How to get this command: https://github.com/aditi-p31/quantcheck/blob/main/docs/card.md

One run on one machine. This is not a certification, and it says nothing about other files or other settings.
<!-- quantcheck.card.v1 end -->
```

The second example is a record of `quantcheck text`. It uses the bundled demo answers:

```sh
quantcheck text --tasks examples/text/ci/tasks.jsonl --answers examples/text/ci/reference.jsonl \
    --save baseline.private.json
quantcheck text --tasks examples/text/ci/tasks.jsonl --answers examples/text/ci/regression.jsonl \
    --save record.private.json
quantcheck card --tasks examples/text/ci/tasks.jsonl --min-passed 2 --baseline baseline.private.json \
    --fail-on-regression record.private.json
```

The last command prints this, unedited:

```markdown
<!-- quantcheck.card.v1 begin -->
### QuantCheck: saved answers against a task file

**Measured: 2 of 3 tasks passed.** Newly failed against the baseline: 1.

With the limits given as options for this card (minimum passed: 2, stop on a newly failed task: yes), the result is flagged, failed gates: new_failure. The saved record holds no limits.

| Fact | Value |
| --- | --- |
| Tool | [QuantCheck](https://github.com/aditi-p31/quantcheck), version not recorded |
| Recorded at | not recorded |
| Tasks passed | 2 |
| Tasks failed | 1 |
| Tasks | 3 |
| Tasks the baseline passed | 2 |
| Newly failed | 1 |
| Recovered | 1 |
| Failed in both | 0 |
| Limit given for this card: minimum passed | 2 |
| Limit given for this card: stop on a newly failed task | yes |
| Source of the answers | imported |
| SHA-256 of the answers file | `b59eac1c7cadb844c9692937586727557965f4b3bb20c36d71925db4d1dab6dc` |
| SHA-256 of the task file | `378bf47009c29458dd0800bbb1602e8204e6f7b921bcc7ee0a23fe801adfcb80` |
| SHA-256 of the grader | `4642a60e603db60cd99b6b24d32b5ff5cb2ca0beef384941a4c6ed4685a9a163` |
| SHA-256 of the baseline record | `2c639a8b7c8dedeef3406abc2de68b00c745763f542e809fe41cff3f71246cac` |
| Saved result | record of quantcheck text --save, SHA-256 `d52ea116e541e8113f0a36c73a05d9624086c5c319feef7b510785e7a42a95ba` |

Check this block against the saved result: `quantcheck card --check CARD.md --tasks TASKS.jsonl --min-passed 2 --baseline BASELINE.json --fail-on-regression RECORD.json`
How to get this command: https://github.com/aditi-p31/quantcheck/blob/main/docs/card.md

One set of saved answers. The record does not show how or where they were made. This is not a certification, and it says nothing about other files or other settings.
<!-- quantcheck.card.v1 end -->
```

## Make a card

| Saved result | Command | What must accept it first |
|---|---|---|
| the `--out-dir` folder of `quantcheck compare` | `quantcheck card FOLDER` | checks in `quantcheck card`, see below |
| the record file of `quantcheck text --save` | `quantcheck card --tasks TASKS.jsonl RECORD.json` | `quantcheck text --replay` |
| a code screen record folder | `quantcheck card FOLDER` | `quantcheck verify` |

The card goes to stdout. `--format json` prints the same facts as JSON. A result that is not
accepted gives no card, one line on stderr and exit 2. A flagged result does give a card, with
exit 0. For a comparison or a code screen, the first line under the heading then says `flagged` or
`review_required`. The decision is in these saved results.

**Records of `quantcheck text`.** Such a record holds the answers but no limits, no date and no
QuantCheck version. So the card has two parts:

1. The first line under the heading has the measured count, for example `Measured: 2 of 3 tasks passed.`
   If you give a baseline and tasks newly failed, their number follows on the same line.
2. A second paragraph has the result with the limits that you give as options. It names the limits, says
   `within_limits` or `flagged` and the failed gates, and says that the saved record holds no limits.

Give the same `--min-passed`, `--baseline` and `--fail-on-regression` as in the run. The card can only show
the limits you give. The baseline must be another file than the record. The minimum must be at least 1. Without `--min-passed` and `--fail-on-regression` the
card shows counts only, and the second paragraph says that no limits were given. A baseline alone is not a
limit. In JSON the two parts are the objects `measured` and `with_given_limits`. The second one is `null` if
no limits were given. The card of a text record has no key `result` at the top level.

The card says `not recorded` for the date and the version. A record can be replayed only with the task file
and the grader it was made with. The card has the SHA-256 of both.

**Folders of `quantcheck compare`.** QuantCheck has no command that checks a saved comparison
report. `quantcheck card` therefore checks `report.json` itself. It refuses a report if the
comparison did not finish, if a pre-flight stop is in it, if a ratio does not equal the two perplexity values, if a flag does not
fit the ratio and the threshold, if the failed gates do not fit the flags, if the exit code does not fit
the failed gates, if the date is not valid, or if two files have the same SHA-256. It also refuses a report if a number that the
card shows is not the one that the entries of the report give: the prompts, the prompts with a flag, the chunks, the context size, the
percent of the same top token and the mean KL divergence. A divergence just below zero is not compared. A field that an older report does not have is not compared. A summary from
`--share-only` has no file digests and no date, so it gives no card.

With `--allow-reference-type`, `quantcheck compare` accepts a reference that is itself quantized. A ratio
to such a file does not mean the same as a ratio to a full-precision file. The first line of the card says
so. If the report has no file type for the reference, the first line says that instead. If the type is
F16, BF16 or F32 and the report has a warning about the reference, the first line says that there is a warning.
The column `Warnings` counts the warnings that the comparison gave about each file before it ran.

## Check a card

Save the card, or the whole page that holds it, as a file. Then run the command that the card names,
with your own paths:

```sh
quantcheck card --check CARD.md RESULT_FOLDER
```

| Exit | Meaning |
|---|---|
| 0 | the card is the one that the saved result and the options give |
| 1 | there is a difference. The first one is named. For a text record, a wrong or missing option also gives one |
| 2 | the card or the saved result cannot be used |

If they are equal, the output names the compared lines and what the first line says, for example
`equal: lines 7 to 31, Result: review_required. Other text in the file was not checked.` Compare these
with what you see on the page. A page can show another result next to the card, or hide the card.

For a record of `quantcheck text`, use the options that the card names. The check compares everything, also
the limits and the result with them. The output names the measured counts first. Then it says which parts come
from the options: the limits, the result with them and the baseline. If there is a difference, the output
says that a wrong or missing option can be the reason. The check confirms the counts. It
cannot tell if the limits were the ones of the run, because the record does not hold them.

The check makes the card again from the saved result and compares the two. For Markdown it compares
every line between the begin mark and the end mark, and it ignores text outside them. The file must
hold exactly one card. Line endings and spaces at the end of a line do not count. For JSON it
compares every value, and the order of the keys does not count. The file must be UTF-8 text. In older
versions of Windows PowerShell, `>` writes UTF-16, which gives exit 2.

## What is in a card

- The result word of the check itself. `quantcheck compare`: `flagged` or `not flagged`. The code screen:
  `screen_passed` or `review_required`. `quantcheck text`: `within_limits` or `flagged`, only in the
  second paragraph and only if you give limits.
- The version and the date that the saved result records. The card adds no date and no version of its
  own.
- Counts, limits and measured values. The limits and the baseline of a text record come from the options.
- The ratio of a comparison, rounded to 4 decimals. If the rounded value would be equal to the threshold or on
  its other side, and the saved ratio is not, the card has as many more decimals as it takes. So 9.999999
  is not shown as 10.0 beside a threshold of 10.0. All other numbers are printed as saved.
- File and model names without folders or a server address. A name with unusual characters is shown
  as `name left out`.
- The SHA-256 values of the files, and the SHA-256 of the saved result: `report.json`,
  `statement.json` or the record file. The statement of a code screen holds the digests of the other
  files in its folder.
- The command for the check, a link to this guide, and a fixed last text on what the card covers. In JSON it
  is the key `scope`. For imported answers it says that the record does not show how or where they were
  made. For all other results it says that this was one run on one machine.

A card has no folders, no task text and no answers. These are also left out:

- The labels of a comparison, because the script can take them from folder names.
- The digests of the model name and the build name in a text record, because a short name can be
  guessed from its digest.
- The evaluator address of a code screen record.
- The text of the warnings and notes of a comparison. The card has only the number of warnings. Read them in
  `report.md`.

A file name itself is shown. Look at the card before you publish it if your file names are private.

The same saved result gives the same bytes every time. This was tried with Python 3.9.6 and 3.12.13
on macOS on 2026-12-21. The text is plain ASCII with LF line endings, also in JSON. The format is named
`quantcheck.card.v1`.

## What a card does not show

- For a record of `quantcheck text`, it does not show which limits were used in the run, or if there was a
  baseline. A person can choose lower limits when making the card. Look at the measured counts first.
- It does not show who ran the check, or that the run took place. Saved results are not signed.
  A person who can edit the saved result can make a card that fits it.
- Without the saved result, a reader can check only the file digests against the files they have.
  A text record holds your answers, so think before you share it.
- `not flagged` is not a pass. A comparison can miss a build that fails its tasks. Read the column
  with the prompt flags too, if there is one.
- It is about one saved result. For imported answers, it does not show how many runs or machines gave them.
- It is not a certification.
