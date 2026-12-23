# The questions that come with QuantCheck

[`quantcheck quick`](quick.md) picks the questions for you. This page shows what it asks. There are two sets, called packs.

| Pack | Questions | What it tells you |
|---|---|---|
| `smoke` | 22 easy ones | if the model works at all |
| `format` | 12 strict ones | if it keeps to a form, such as JSON or a list, and follows a system message |

`smoke` has questions like these:

- What color is a ripe banana? Answer with one word.
- What is 6 plus 7? Reply with the number in digits only.
- Copy this code exactly: BX-4071

## Use them

`quantcheck quick` and [`quantcheck sweep`](sweep.md) use `smoke` unless you name another pack:

```sh
quantcheck quick --model my-model
quantcheck quick --model my-model --pack format
```

Other commands take a pack in place of a file with questions:

```sh
quantcheck text --tasks builtin:smoke --answers answers.jsonl --min-passed 17
```

`quantcheck packs show smoke` prints every question, and where the file with the rules is.

## What a result means

- **A pass on `smoke` is not a grade.** The questions are easy on purpose. All they can show is that a model is broken.
- **A low count on `format` is normal for a small model.** An unchanged model of 1.5 billion parameters passed 5 of 12, mostly because it put its JSON in a code fence. Compare with a build that you trust.

[Good to know before you trust a result](packs-reference.md#pack-smoke): a right answer can fail, and three questions need a system message.

A pack gets a new version number when a question changes. You cannot compare results of two versions.

**More:** [every kind of failure, all real runs and the limits](packs-reference.md)
