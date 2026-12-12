# quantcheck compare against the reference

quantcheck 3.6, 2026-12-11T23:25:21Z. llama.cpp: version: 0.1.0-dev (build 10434, commit 7e4c0a968); built with AppleClang 21.0.0.21000101 for Darwin arm64.
Text: `wiki.test.raw` (SHA-256 173c87a53759e0201f33e0ccf978e510c2042d7f2cb78229d9a50d79b9e7dd08, 1290590 bytes). Perplexity: --chunks 20 -c 512. Threshold: 10 times the reference.

## Files

| Label | Role | File type | Size (bytes) | SHA-256 | Chat template | imatrix keys |
|---|---|---|---|---|---|---|
| fp16 | reference | F16 | 2,479,595,328 | `1ec85b6f7ac019cc3b9f025213672fec438881df00df953cc37e92b2cee9a995` | yes `5816fce10444` | no |
| q2_K | quantized | Q2_K | 580,874,048 | `d1ede02a2111e30c0585383c5702933a07f1d6d7cb9e5727ae41d48e3885d1f3` | yes `5816fce10444` | no |
| q4_K_M | quantized | Q4_K_M | 807,694,144 | `84fffd9ce0ecc7e0a36ec7a3c3aa21bb888213f8bf3db9408d5520a26412f06e` | yes `5816fce10444` | no |

## Pre-flight

- q2_K: same architecture, tensor shapes and tokenizer as the reference.
- q2_K: No importance-matrix (imatrix) keys. Their absence does not prove the build is uncalibrated.
- q4_K_M: same architecture, tensor shapes and tokenizer as the reference.
- q4_K_M: No importance-matrix (imatrix) keys. Their absence does not prove the build is uncalibrated.

## Perplexity

| Build | PPL | Chunks | Ratio to reference | Result |
|---|---|---|---|---|
| fp16 (reference) | 15.5870 ± 0.6361 | 20 | 1 | |
| q2_K | 39.2407 ± 1.6847 | 20 | 2.52 | not flagged |
| q4_K_M | 16.2899 ± 0.6636 | 20 | 1.05 | not flagged |

**q2_K.** Not flagged at 10 times fp16 (ratio 2.52). This is not a pass. In the paper, a calibrated build at about 6 times fp16 still solved 76 of 164 coding tasks, and a build at about 1.8 times solved only 21. Read the side-by-side answers. It is above the about 5% that the paper's two 4-bit tags showed (4.2% and 5.1%).

**q4_K_M.** Not flagged at 10 times fp16 (ratio 1.05). This is not a pass. In the paper, a calibrated build at about 6 times fp16 still solved 76 of 164 coding tasks, and a build at about 1.8 times solved only 21. Read the side-by-side answers.

## KL divergence against the reference

KL divergence is reported only. The paper did not measure it, so there is no threshold.

| Build | Mean KLD | Median KLD | 99.9% KLD | Max KLD | Same top token |
|---|---|---|---|---|---|
| q2_K | 0.9427 | 0.6705 | 7.2933 | 9.4179 | 54.1370% |
| q4_K_M | 0.04077 | 0.02808 | 0.5807 | 0.6853 | 89.2750% |

Reference logits file: 1,308,292,980 bytes (estimate before the run: 1,308,262,200), deleted.

## Side-by-side answers

Prompt flags are cheap signals for a person to follow up, not a verdict. The repetition and truncation rules were measured on code models only. The short-answer rule is a heuristic.

12 prompts, decode: temperature 0.0, top-k 1, seed 42, at most 512 new tokens, context 4096. Answers and prompts are in side_by_side.md and answers.jsonl, not here.

| Build | Prompts flagged | empty | hit_cap | repetition | short | Token-cap share | Mean rep6 | Paper's code-model rule (either at 0.3 or above) | Same answer as reference |
|---|---|---|---|---|---|---|---|---|---|
| fp16 (reference) |  |  |  |  |  | 0.00 | 0.035 | no |  |
| q2_K | 7 |  | 4 | 4 | 3 | 0.33 | 0.678 | yes | 0 of 12 |
| q4_K_M | 0 |  |  |  |  | 0.00 | 0.037 | no | 0 of 12 |

- fp16: llama-server reports a chat template that differs from the file's own (SHA-256 d82792f95932 against 5816fce10444). The answers come from the served template. Its text is in logs/fp16.served_chat_template.jinja.
- q2_K: llama-server reports a chat template that differs from the file's own (SHA-256 d82792f95932 against 5816fce10444). The answers come from the served template. Its text is in logs/q2_K.served_chat_template.jinja.
- q4_K_M: llama-server reports a chat template that differs from the file's own (SHA-256 d82792f95932 against 5816fce10444). The answers come from the served template. Its text is in logs/q4_K_M.served_chat_template.jinja.

side_by_side.md and answers.jsonl contain your prompts and the model's answers. Review them before you commit or share them. report.json and report.md hold no prompt or answer text. In logs/, your home folder is shown as ~, but folder and file names below it remain.

## What the paper does and does not support

- Supported by the paper: on WikiText-2, its five measured non-functional builds sat at 27 to 5,700 times fp16 perplexity and two 4-bit tags within about 5%. Thresholds from 10 to 25 times flagged all five (chosen after seeing them, code models only, false-positive rate unknown).
- Not supported by the paper: any threshold for chat models or for text other than English WikiText-2, any KL threshold, the repetition and truncation rules outside code models, and any claim that domain calibration helps a chat model.

Exit code: 0.
