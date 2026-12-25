# The questions that come with QuantCheck

Choose the behavior you want [`quantcheck quick`](quick.md) to test.

| Pack | Questions | What it tells you |
|---|---|---|
| `smoke` | 22 easy ones | basic behavior |
| `format` | 12 strict ones | whether the model follows system instructions and produces lists or valid JSON |
| [`translation`](packs-reference.md#pack-translation) | 30 short translations | whether a model preserves specific details in captions, messages and interface text |

`smoke` has questions like these:

- What color is a ripe banana? Answer with one word.
- What is 6 plus 7? Reply with the number in digits only.
- Copy this code exactly: BX-4071

## Use them

`quantcheck quick` and [`quantcheck sweep`](sweep.md) use `smoke` unless you name another pack:

```sh
quantcheck quick --model my-model
quantcheck quick --model my-model --pack format
quantcheck quick --gguf model.gguf --pack translation --repeat 2 --show-answers
```

Use a built-in pack with saved answers.

```sh
quantcheck text --tasks builtin:smoke --answers answers.jsonl --min-passed 17
```

`quantcheck packs show smoke` prints the questions and the path to the rules.
`quantcheck packs --json` lists groups under `tags`. Try the six partial captions separately.

```sh
quantcheck packs export translation --tag translation-partial --out captions.jsonl
quantcheck quick --model my-model --tasks captions.jsonl
```

## What a result means

- **Use `smoke` to investigate failures.** Small models can miss easy questions even when the file is sound.
- **A low count on `format` is normal for a small model.** An unchanged model of 1.5 billion parameters passed 5 of 12, mostly because it put its JSON in a code fence. Compare with a build that you trust.
- **Read the translations.** A caption can invent names that disappear when the sentence ends. A fluent paraphrase may fail a literal check. A wrong translation can pass. There is no default pass count. Inspect [both passing and failed replies](packs-reference.md#pack-translation).

[Good to know before you trust a result](packs-reference.md#pack-smoke): a right answer can fail, and three questions need a system message.

A pack gets a new version number when a question changes. You cannot compare results of two versions.

**More:** [every kind of failure, all real runs and the limits](packs-reference.md)
