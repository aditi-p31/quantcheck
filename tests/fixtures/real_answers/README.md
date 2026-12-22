# Real answers to version 1 of the pack smoke

These files hold the answers of real models. Each line has the ID of a task, the answer and the finish reason. The tests
use them to check the signs and the rules of the pack.

- Date: 2026-12-22. Machine: one Mac. Server: Ollama 0.40.25.
- Model: qwen2.5-coder 1.5b instruct Q4_K_M. `unchanged-0.5b` is qwen2.5-coder 0.5b instruct Q4_K_M.
- Asked with temperature 0, seed 42 and at most 96 tokens for one answer.
- Pack: smoke version 1, 20 tasks, SHA-256 `268d2846849d88dcff5918ef0cbdc62040523719ae2e4e14778a916500a1bd8c`.

The defects were made on purpose. For the files that start with `format-`, a helper wrote the prompt in a chosen chat
format and sent it to the unchanged 1.5b build through the raw mode of the server. For the files that start with `bytes-`,
a part of a copy of the 1.5b model file was overwritten.

| File | How it was made | Passed, version 1 |
|---|---|---|
| `unchanged-1.5b.jsonl` | the unchanged build | 20 of 20 |
| `unchanged-0.5b.jsonl` | the unchanged build | 18 of 20 |
| `format-control.jsonl` | the right chat format through the helper | 20 of 20 |
| `format-none.jsonl` | no chat format | 4 of 20 |
| `format-llama2.jsonl` | the Llama 2 format on this ChatML model | 0 of 20 |
| `format-no-system.jsonl` | the system message dropped | 19 of 20 |
| `format-no-answer-line.jsonl` | without the line that starts the answer | 8 of 20 |
| `bytes-4k-random.jsonl` | 4,096 random bytes at half of the file | 0 of 20 |
| `bytes-8m-random.jsonl` | 8 MiB of random bytes at 35 percent | 0 of 20 |
| `bytes-128m-random.jsonl` | 128 MiB of random bytes at 40 percent | 0 of 20 |
| `bytes-128m-zero.jsonl` | 128 MiB of zero bytes at 40 percent | 4 of 20 |

Overwritten bytes are not a bad quantization. These runs say nothing about other models, machines or servers.

## What does not match version 2 of the pack

- `say-yes`, `small-sum` and `birds-left` have another prompt now. The answers here do not answer the new prompts.
- `shop-address` and `last-word` are new. There is no real answer to them.
- `river-notice`, `next-day`, `pick-fruit`, `home-planet` and `weekdays` have the same prompt and wider rules.
- `copy-list` has the same prompt and a stricter rule: another word that ends in `red` fails.
- The other 11 tasks are the same.
