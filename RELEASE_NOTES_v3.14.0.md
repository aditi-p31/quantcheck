# QuantCheck 3.14.0

`python3 -m pip install --upgrade llm-quantcheck`

**New for live captions: would holding text back help?** Captions jump less if they show only the words that two translations in a row agree on. `--hold-back` counts what viewers would see, on answers you already have. No model runs again.

```sh
quantcheck flicker captions --tasks growing.jsonl --hold-back
```

On our 18 example captions, four small models went from 5 to 11 rewrites in 14 updates down to 0 to 5. The price is a wait: some captions have nothing to show yet, and the command counts those too. [Guide](docs/flicker.md#4-try-holding-text-back)

Without the new option nothing changes. The scoring rules and the study data are the same as in 3.13.0.
