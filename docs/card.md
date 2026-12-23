# Publish a result that others can check

`quantcheck card` turns a saved result into a short text for a model card or a README. A reader who has the saved result can check the text with one command.

## Make a card

`quantcheck quick` and `quantcheck sweep` write a card for each model into their folder. For another result, name it:

| You have | Command |
|---|---|
| the folder of `quantcheck compare` or of `quantcheck screen` | `quantcheck card FOLDER` |
| a record of `quantcheck text` or `quantcheck endpoint` | `quantcheck card --tasks TASKS.jsonl RECORD.json` |

You can try it with a real result that comes with QuantCheck. Run this in the folder that you cloned:

```sh
quantcheck card examples/intoto/qwen2.5-coder-3b-instruct-q2_K
```

The card begins like this:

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
```

`review_required` means that too few tasks were solved. This model is broken: it solved none.

Below that come the SHA-256 values of the files and what the card does not show. It has no questions, no answers and no folder names.

## Check a card that you found

[Install QuantCheck](cli.md) first. The PyPI package named `quantcheck` is a different project.

Save the card, or the whole page with it, as `CARD.md`. Then run the command that the card names, with your own paths:

```sh
quantcheck card --check CARD.md RESULT_FOLDER
```

| Code | Meaning |
|---|---|
| 0 | the card says what the saved result says |
| 1 | there is a difference, and the first one is named |
| 2 | the card or the result cannot be used |

## Good to know

- **A card is not signed.** It shows that the text fits the saved result, not that the run took place.
- **A record of saved answers has no limits in it.** So its card starts with the count, such as `Measured: 2 of 3 tasks passed.` The limits come from the options that you give, such as `--min-passed`. Look at the count first.
- **A record holds your questions and answers.** Think before you share it.

**More:** [everything in a card, and what it does not show](card-reference.md)
