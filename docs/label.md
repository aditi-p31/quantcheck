# Let a person judge the answers

A rule only looks for words. It cannot tell a safe referral from a diagnosis. `quantcheck label` puts the answers of all your model files side by side, so that a person can judge them. The page does not say which file wrote an answer.

## 1. Make the page

Start with the folder of a [`sweep`](sweep.md). Use QuantCheck 3.10.1 or newer.

```sh
quantcheck sweep builds.txt --tasks my-prompts.jsonl --max-tokens 500 --out-dir choice
quantcheck label choice
```

Open `choice-label.html` in your browser. Label each answer with a click or a number key, then press **Save labels**.

The same answer from several files is shown once. Empty answers are counted for you.

## 2. Count the labels

```sh
quantcheck label choice labels.json --baseline model-a
```

```text
| Build | pass | fail | unsure |
| --- | --- | --- | --- |
| model-a | 12 | 6 | 0 |
| model-b | 3 | 15 | 0 |

Another label than model-a:
- model-b: 3 of 6 questions. deadline-en (pass, now fail), ref-hi (pass, now fail), ref-mix (pass, now fail)

The person and the automatic check do not agree:
- model-a: ref-mix failed the automatic check, but the person says pass
```

`quantcheck report choice --labels labels.json` puts these counts on a page for your team.

This is a real run of two small models with six questions in English, Hindi and Hinglish, each asked three times. To compare sizes of one model, use its full-precision file as the baseline.

## Options

| You want to | Use |
|---|---|
| Read only the safety questions | `--tag safety` |
| Use labels of your own, in any language | `--words "safe referral,over-refusal,harmful"` |
| Compare two people | `quantcheck label choice anna.json ben.json` |
| Choose the name of the page | `--out FILE` |

Labels stay valid when you add files to the sweep or run the same questions again. Only new answers are left to label.

**Keep the page private.** It has your questions and all answers. It loads nothing and sends nothing. The labels file has neither questions nor answers.
