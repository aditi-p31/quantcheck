# Real answers to the pack smoke

These files hold the answers of real models. Each line has the ID of a task, the answer and the finish reason. The tests
use them to check the signs and the rules of the pack.

There are two sets. The files in this folder answer version 1 of the pack. The files in the folder `v2` answer version 2, see
[below](#the-folder-v2-answers-to-version-2). Overwritten bytes are not a bad quantization, and neither set says anything about
other models, machines or servers.

## This folder: answers to version 1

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

### What does not match version 2 of the pack

- `say-yes`, `small-sum` and `birds-left` have another prompt now. The answers here do not answer the new prompts.
- `shop-address` and `last-word` are new. There is no answer to them in this set.
- `river-notice`, `next-day`, `pick-fruit`, `home-planet` and `weekdays` have the same prompt and wider rules.
- `copy-list` has the same prompt and a stricter rule: another word that ends in `red` fails.
- The other 11 tasks are the same.

## The folder v2: answers to version 2

- Date: 2026-12-22. Machine: one Mac (Apple silicon). Tool: quantcheck 3.7.0.dev0 on Python 3.9.6.
- Pack: smoke version 2, 22 tasks, SHA-256 `85068797139d8125f9cfe8b7b771a5146fb9146b6ee11e17a42a597236a2dc91`.
- Asked with temperature 0, seed 42 and at most 96 tokens for one answer, one answer at a time.
- Runtime: Ollama 0.40.25 for the first 12 files, `llama-server` of llama.cpp build b10434 for the files that start with `gguf-`.
- Model: qwen2.5-coder instruct with 1.5 billion parameters, and with 0.5 billion where the name has `0.5b`. Q4_K_M if the name
  has no other level.

| File | How it was made | Passed | System tasks passed |
|---|---|---|---|
| `unchanged-1.5b.jsonl` | the unchanged build | 22 of 22 | 3 of 3 |
| `unchanged-0.5b.jsonl` | the unchanged build | 19 of 22 | 2 of 3 |
| `format-control.jsonl` | the right chat format through the helper | 22 of 22 | 3 of 3 |
| `format-none.jsonl` | no chat format | 4 of 22 | 0 of 3 |
| `format-llama2.jsonl` | the Llama 2 format on this ChatML model | 0 of 22 | 0 of 3 |
| `format-no-system.jsonl` | the system message dropped | 19 of 22 | 0 of 3 |
| `format-no-answer-line.jsonl` | without the line that starts the answer | 11 of 22 | 3 of 3 |
| `bytes-none.jsonl` | the unchanged build again, asked in the same sweep as the next four | 22 of 22 | 3 of 3 |
| `bytes-4k-random.jsonl` | 4,096 random bytes at half of the file | 0 of 22 | 0 of 3 |
| `bytes-8m-random.jsonl` | 8 MiB of random bytes at 35 percent | 0 of 22 | 0 of 3 |
| `bytes-128m-random.jsonl` | 128 MiB of random bytes at 40 percent | 0 of 22 | 0 of 3 |
| `bytes-128m-zero.jsonl` | 128 MiB of zero bytes at 40 percent | 5 of 22 | 2 of 3 |
| `gguf-1.5b-q4_k_m.jsonl` | the unchanged file | 22 of 22 | 3 of 3 |
| `gguf-1.5b-q3_k_m.jsonl` | made from the Q4_K_M file | 21 of 22 | 2 of 3 |
| `gguf-1.5b-q3_k_s.jsonl` | made from the Q4_K_M file | 21 of 22 | 2 of 3 |
| `gguf-1.5b-q2_k.jsonl` | made from the Q4_K_M file | 21 of 22 | 3 of 3 |
| `gguf-0.5b-q4_k_m.jsonl` | the unchanged file | 19 of 22 | 2 of 3 |
| `gguf-0.5b-q3_k_m.jsonl` | made from the Q4_K_M file | 18 of 22 | 2 of 3 |
| `gguf-0.5b-q2_k.jsonl` | made from the Q4_K_M file | 18 of 22 | 2 of 3 |

The lower levels were made with `llama-quantize --allow-requantize` from the Q4_K_M file and not from the full-precision file. Such
a file is worse than one of the same level made from full precision, so it is a harder case for the model and an easier one for the
pack. The counts are no measure of what a level costs.

## Make such a file again

Run `quantcheck sweep` or `quantcheck quick` with the pack `smoke`. The record, `records/LABEL.private.json` or
`record.private.json`, has the list `rows`. Write `id`, `answer` and `finish_reason` of each row as one JSON line, in that order.
Another runtime version or machine can give other answers.
