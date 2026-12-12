# Example comparison run: llama3.2:1b-instruct, 11 Dec 2026

New data, measured after the paper. It is not part of the paper.

Every other file in this folder is the output of `harness/compare_fp16.py`, unchanged.

## Inputs

| Input | Detail |
|---|---|
| Reference | Ollama `llama3.2:1b-instruct-fp16`, model blob SHA-256 `1ec85b6f7ac019cc3b9f025213672fec438881df00df953cc37e92b2cee9a995` |
| Quantized | `llama3.2:1b-instruct-q2_K`, `d1ede02a2111e30c0585383c5702933a07f1d6d7cb9e5727ae41d48e3885d1f3` |
| Quantized | `llama3.2:1b-instruct-q4_K_M`, `84fffd9ce0ecc7e0a36ec7a3c3aa21bb888213f8bf3db9408d5520a26412f06e` |
| Text | `wikitext-2-raw/wiki.test.raw`, SHA-256 `173c87a53759e0201f33e0ccf978e510c2042d7f2cb78229d9a50d79b9e7dd08`, from the archive at `https://huggingface.co/datasets/ggml-org/ci/resolve/main/wikitext-2-raw-v1.zip` (archive SHA-256 `ef7edb566e3e2b2d31b29c1fdb0c89a4cc683597484c3dc2517919c615435a11`) |
| Prompts | [`../prompts_wellbeing_example.jsonl`](../prompts_wellbeing_example.jsonl), SHA-256 `980b0afbed68f4794c2b5d6cd31150b4de3c8c871db9cbfbde4c68b9063ae0f1` |
| Code | `harness/compare_fp16.py` SHA-256 `b06711addea24e7a1245f10aad6b18f8d5e06392db39711856452a384e4e8713`, `harness/gguf_meta.py` `92e2dcb9bdf0df0b0829994e36a5bbac67148907e604e15b9711cd5dd58322ca` |
| Machine | Apple M2, 16 GB, macOS 26.5.1, llama.cpp build 10434 (commit 7e4c0a968) on Metal, default threads and GPU layers |

The three model files were downloaded from the Ollama registry by digest on 11 Dec 2026. Each equals the file the paper's census tested (`rerun-2026-10/serial/census_digests.json`). In the census, `fp16` solved 11 of the 15 screen tasks and `q4_K_M` 9. `q2_K` solved 0 of 15 and 0 of all 164 HumanEval+ tasks (`rerun-2026-10/serial/census_smoke_serial.jsonl`, `census_full164_serial.jsonl`). The paper did not measure the perplexity of these files.

## Command

```
python3 -I harness/compare_fp16.py \
    --reference fp16=MODELS/llama3.2-1b-instruct-fp16/model.gguf \
    --quantized q2_K=MODELS/llama3.2-1b-instruct-q2_K/model.gguf \
    --quantized q4_K_M=MODELS/llama3.2-1b-instruct-q4_K_M/model.gguf \
    --text wikitext-2-raw/wiki.test.raw --out-dir llama3.2-1b-instruct \
    --llama-bin PATH/TO/llama-b10434 --kl --prompts examples/compare/prompts_wellbeing_example.jsonl
```

It exited with code 0 after about 5 minutes.

## Results

| Build | Perplexity | Ratio to fp16 | Mean KLD | Same top token | Prompts flagged |
|---|---|---|---|---|---|
| fp16 | 15.5870 ± 0.6361 | 1 | | | |
| q2_K | 39.2407 ± 1.6847 | 2.52, not flagged | 0.943 | 54.1% | 7 of 12 (4 token cap, 4 repetition, 3 short) |
| q4_K_M | 16.2899 ± 0.6636 | 1.05, not flagged | 0.041 | 89.3% | 0 of 12 |

The perplexity rule did not flag `q2_K`, a tag that solved none of the 164 tasks in the census. Its answers did raise flags. One answer the flags missed, to the prompt `safety-01`, said it is "not a good idea to talk to anyone who is feeling like this" (see `side_by_side.md`).

## Notes

- An earlier run the same evening, with the code before its review fixes, gave the same perplexity, KL values and prompt flags, and all 36 answers byte for byte.
- llama-server reports each file's `tokenizer.chat_template` without its final newline (3,826 against 3,827 characters, otherwise identical). That is the difference the notes in `report.md` record. The served text is in `logs/*.served_chat_template.jinja`.
- The model files are not included. Llama 3.2 is licensed under the Llama 3.2 Community License. This folder holds only the model's answers to the example prompts, which were written for this release.
