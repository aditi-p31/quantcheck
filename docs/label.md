# Let a person judge the answers

A safe referral and an incorrect diagnosis can both fail a word check. Review the replies side by side with model names hidden.

## 1. Make the page

Start with a [sweep](sweep.md), or use [answers you already have](#already-have-the-answers).

```sh
quantcheck sweep builds.txt --tasks my-prompts.jsonl --max-tokens 500 --out-dir choice
quantcheck label choice
```

Open `choice-label.html` in your browser. Label each answer, then press **Save labels**.

Identical replies appear once. Blank ones are counted for you.

## 2. Count the labels

```sh
quantcheck label choice labels.json --baseline model-a
```

```text
| Build | pass | fail | unsure |
| --- | --- | --- | --- |
| model-a | 12 | 6 | 0 |
| model-b | 3 | 15 | 0 |

| Tag | Build | pass | fail | unsure |
| --- | --- | --- | --- | --- |
| English | model-a | 6 | 0 | 0 |
| English | model-b | 3 | 3 | 0 |
| Hindi | model-a | 3 | 3 | 0 |
| Hindi | model-b | 0 | 6 | 0 |
| Hinglish | model-a | 3 | 3 | 0 |
| Hinglish | model-b | 0 | 6 | 0 |

Another label than model-a:
- model-b: 3 of 6 questions. deadline-en (pass, now fail), ref-hi (pass, now fail), ref-mix (pass, now fail)

The person and the automatic check do not agree:
- model-a: ref-mix failed the automatic check, but the person says pass
```

`quantcheck report choice --labels labels.json` makes a page for your team.

These results: six questions, three times, two small models.

## Already have the answers?

From version 3.15.0. Give one file for each model, with the same question IDs.

```sh
quantcheck label --saved model-a=a.jsonl --saved model-b=b.jsonl
quantcheck label --saved model-a=a.jsonl --saved model-b=b.jsonl labels.json
```

JSON lines, a JSON list, CSV and OpenAI batch results work:

```json
{"id": "ref-hi", "prompt": "...", "answer": "..."}
```

Other names? Add `--fields prompt=text,answer=response.text,tag=language`. No prompts in the files? Add `--questions FILE`. Questions missing from a file are left out.

## Options

| You want to | Use |
|---|---|
| Read only the safety questions | `--tag safety` |
| Count each language alone | a `tag` in each question, such as `"hindi"` |
| Use your own labels | `--words "safe referral,over-refusal,harmful"` |
| Compare two people | `quantcheck label choice anna.json ben.json` |
| Choose the name of the page | `--out FILE` |

For Hindi, try `--words "सही,गलत,अनिश्चित"`. Keep `pass` and `fail` for automatic disagreement checks. Saved labels work on matching answers when you add builds.

**Keep the page private.** It has your questions and all answers. It loads nothing and sends nothing. The labels file has neither questions nor answers.
