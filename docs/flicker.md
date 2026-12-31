# Does a live translation keep changing its mind?

In live captions a sentence grows while the speaker talks. A model translates it again at every step and can rewrite text that people are already reading. `quantcheck flicker` counts how often.

You need Python 3.9 or newer, [llama.cpp](https://github.com/ggml-org/llama.cpp) and a GGUF file. A running server works too.

```sh
pip install -U llm-quantcheck
```

## 1. Let the captions grow

Each line holds a little more of the same sentence. [`growing.jsonl`](../examples/captions/growing.jsonl) has 18 captions of four short talks, English to Spanish. [`growing-zh.jsonl`](../examples/captions/growing-zh.jsonl) has the same ones for Chinese.

```sh
curl -LO https://raw.githubusercontent.com/aditi-p31/quantcheck/main/examples/captions/growing.jsonl
```

Two of its lines, shortened:

```jsonl
{"id": "flood-1", "tag": "flood", "system": "Translate each English live caption into Spanish. ...", "prompt": "The river rose", "checks": {"excludes": ["The "]}}
{"id": "flood-2", "tag": "flood", "system": "Translate each English live caption into Spanish. ...", "prompt": "The river rose 2 metres overnight, and the mayor of", "checks": {"contains": ["2"], "excludes": ["The "]}}
```

`checks` are words that must be there or must not. [All rules](../examples/text/CONTRACT.md#write-a-task)

## 2. Ask the model, then count

```sh
quantcheck quick --gguf model.gguf --tasks growing.jsonl --out-dir captions
quantcheck flicker captions --tasks growing.jsonl
```

```text
  Caption   Steps that rewrote shown text  Shown text taken back
  headset   4 of 4                         94%
  flood     4 of 4                         32%
  contract  0 of 3                         0%
  airport   1 of 3                         22%
  all       9 of 14                        44%
```

This is a real run of Qwen2.5 3B Instruct, `q4_k_m`. "Our new headset" was first a helmet, then virtual reality glasses, then headphones, then a helmet again.

## 3. Read the answers

```sh
quantcheck flicker captions --tasks growing.jsonl --show-answers
```

**A steady answer can still be wrong.** In `contract` nothing was rewritten, but "will not sign **unless** the price falls" became "will not sign **if** the price falls", from the second step to the last.

In Chinese the same model rewrote 10 of 14 steps. The fixed word for "gate" also turned up in the flood report, where nobody had said it.

**Choosing a model?** See [four small models side by side](../examples/captions/README.md).

## 4. Try holding text back

Captions jump less if they show only the words that two translations in a row agree on. This is often called local agreement. `--hold-back` counts what viewers would see, on the answers you already have:

```sh
quantcheck flicker captions --tasks growing.jsonl --hold-back
```

```text
  Held back, only what two translations in a row agree on:
  Caption   Steps that rewrote shown text  Shown text taken back
  headset   1 of 4                         100%
  flood     0 of 4                         0%
  contract  0 of 3                         0%
  airport   0 of 3                         0%
  all       1 of 14                        6%
  Nothing to show yet in 9 of 14 growing captions. The last caption of each is shown in full.
```

9 rewrites became 1, but viewers wait longer for the words. Add `--show-answers` to read what they would see. It cannot repair a steady mistake: "if" in `contract` stays.

You need QuantCheck 3.14.0 or newer. [The same rule on four models](../examples/captions/README.md#hold-text-back)

## Check translation details too

The [translation pack](packs-reference.md#pack-translation) also checks names, numbers and other details.
Use one run for both views.

```sh
quantcheck quick --gguf model.gguf --pack translation --out-dir trial
quantcheck flicker trial --tasks builtin:translation
quantcheck report trial --tasks builtin:translation
```

The two captions share a tag. The table identifies each by its first task ID, `partial-zh-1` or
`partial-en-1`. The report uses the same rewrite rule, skips steps with incomplete answers and
combines repeats. For [interleaved captions](packs-reference.md#your-own-captions), tell the report
which task numbers belong together.

## Good to know

- **Compare several models:** use [`quantcheck sweep`](sweep.md) in place of `quick`. Then `flicker` needs no task file.
- **Stop a release:** `--max-rewritten 3` ends with exit code 1 if more than 3 steps rewrote shown text, or if an answer is empty.
- **With `--hold-back`** the limit still counts the full translations. It does not check what viewers would see or how long they wait.
- **What counts:** text is taken back from the first character that differs. A full stop or comma at the end does not count, a changed space does.
- **What it does not measure:** sound, speed, or an app that shows the model its earlier translation. Each caption is asked on its own here.
- We wrote some rules after we read the answers of this model: "unless", English words that stay, and "gate" in the wrong talk.
