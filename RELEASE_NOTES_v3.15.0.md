# QuantCheck 3.15.0

`python3 -m pip install --upgrade llm-quantcheck`

**New: label answers that you already have.** You ran your questions through two or more models and saved the answers. Now a person can compare them on one page, without running a model again.

```sh
quantcheck label --saved original=original.jsonl --saved compressed=compressed.jsonl
```

It writes one page that hides which model gave which answer. Send it to someone who knows the subject. [Guide](docs/label.md)

If QuantCheck can't tell which field holds the question or the answer, it stops and asks you to name it with `--fields`.

The other commands, the scoring rules and the study data are the same as in 3.14.0.
