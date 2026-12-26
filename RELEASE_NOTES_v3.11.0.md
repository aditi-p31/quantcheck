# QuantCheck 3.11.0

Try the new translation pack with a local model.

```sh
python3 -m pip install --upgrade llm-quantcheck
quantcheck packs show translation
quantcheck quick --gguf model.gguf --pack translation --repeat 2 --out-dir captions
quantcheck report captions
quantcheck flicker captions --tasks builtin:translation
```

- **Translation.** Thirty [tasks](docs/packs-reference.md#pack-translation) check details such as numbers, placeholders and identifiers. Six steps form two growing captions. Inspect both passing and failing answers. Literal checks alone cannot judge fluency or meaning.
- **Captions.** [Reports](docs/report.md) and [flicker](docs/flicker.md) use the same calculation for complete caption pairs. Use `--caption-sequence` in a report to choose steps from your own tasks.
- **Comparisons.** See which baseline passes survived every repeat, which answers changed despite keeping the same grade and which passing replies warrant a closer look. These indicators leave the grades unchanged.
- **Tools.** Use [`exact`](docs/tools.md#your-own-tools) to require a specific reply without a tool call. Use `--reported-model` to check the model name returned by a server.

Existing sweep labels still work. New [filtered reviews](docs/label.md) keep their exact selection even when every excluded answer was blank. Earlier custom sweeps and repeated runs stay custom. A single quick record matching a bundled task file byte for byte will show the public questions in its report.
