# Four small models on the same live captions

Four short talks grow into 18 captions, so there are 14 updates. Each model translated them into Chinese and Spanish on an M2 Mac with 16 GB.

Each cell gives Chinese / Spanish.

| Model, Q4_K_M | Updates that rewrote shown text | Shown text taken back | First text, P50 | Full caption, P50 | Peak memory |
|---|---|---|---|---|---|
| [Qwen2.5 3B Instruct](https://huggingface.co/Qwen/Qwen2.5-3B-Instruct-GGUF) | 10 / 9 of 14 | 52% / 44% | 0.19 / 0.20 s | 0.9 / 1.2 s | 2.2 GB |
| [Qwen3 4B](https://huggingface.co/Qwen/Qwen3-4B-GGUF), thinking off | 10 / 5 of 14 | 25% / 22% | 0.27 / 0.27 s | 1.4 / 1.7 s | 3.0 GB |
| [Gemma 3 4B IT](https://huggingface.co/ggml-org/gemma-3-4b-it-GGUF) | 10 / 5 of 14 | 26% / 6% | 0.40 / 0.35 s | 1.6 / 1.6 s | 2.8 GB |
| [HY-MT1.5 1.8B](https://huggingface.co/tencent/HY-MT1.5-1.8B-GGUF) | 11 / 5 of 14 | 55% / 7% | 0.07 / 0.07 s | 0.4 / 0.6 s | 1.4 GB |

## What the numbers miss

- **"Unless" became "if"** in Spanish with Qwen2.5 3B, and it stayed wrong. The other three kept it in both languages.
- **The fixed word for "gate" leaked** into another talk with Qwen2.5 3B (twice) and Gemma 3 4B (once). Qwen3 4B and HY-MT did not leak it.
- **HY-MT filled in words.** "Ships on" became "会随产品一同发货", which means "ships together with the product".
- **Qwen3 4B lost a word.** In Spanish the headset became "cabeza de oretra", which means nothing.

[Read all 144 captions](answers.txt)

## Hold text back

Show only the words that two translations in a row agree on, and every model rewrites less:

| Model, Q4_K_M | Updates that rewrote shown text | Growing captions with nothing to show yet |
|---|---|---|
| Qwen2.5 3B Instruct | 5 / 1 of 14, before 10 / 9 | 6 / 9 of 14 |
| Qwen3 4B, thinking off | 2 / 1 of 14, before 10 / 5 | 4 / 4 of 14 |
| Gemma 3 4B IT | 2 / 0 of 14, before 10 / 5 | 5 / 4 of 14 |
| HY-MT1.5 1.8B | 1 / 2 of 14, before 11 / 5 | 7 / 4 of 14 |

The first caption of each talk has nothing to agree with yet, so 4 of 14 is the least possible. Add `--hold-back` to the last command below to count it (QuantCheck 3.14.0 or newer).

The makers of VoxNexus-MT ran these captions on their own 0.6B model and [shared a replay of this rule](https://github.com/VUILabsAI/Luna-Translator/issues/144#issuecomment-8245239403), which gave us the idea.

## Run it yourself

You need [llama.cpp](https://github.com/ggml-org/llama.cpp) and the model file.

```sh
pip install -U llm-quantcheck
curl -LO https://raw.githubusercontent.com/aditi-p31/quantcheck/main/examples/captions/growing-zh.jsonl
quantcheck quick --gguf HY-MT1.5-1.8B-Q4_K_M.gguf --tasks growing-zh.jsonl --out-dir captions
quantcheck flicker captions --tasks growing-zh.jsonl --show-answers
```

For Spanish, take [`growing.jsonl`](growing.jsonl). The other models work the same way, except Qwen3.

**Qwen3 needs its thinking turned off**, or every caption comes back empty. Start the server yourself:

```sh
llama-server -m Qwen3-4B-Q4_K_M.gguf --alias qwen3-4b --port 8080 --chat-template-kwargs '{"enable_thinking":false}'
```

Then ask it from a second terminal:

```sh
quantcheck quick --base-url http://127.0.0.1:8080/v1 --model qwen3-4b --tasks growing-zh.jsonl --out-dir captions
quantcheck flicker captions --tasks growing-zh.jsonl --show-answers
```

## Good to know

- Four short talks are a small set. Use your own captions before you choose a model.
- All models got the same prompt at temperature 0. The makers of Qwen3 and HY-MT suggest 0.7. With Tencent's own prompt form, HY-MT rewrote 14 and 11 of 14 updates.
- Each caption was translated on its own. No model saw its earlier translation.
- P50 is the median over two runs of the 18 captions, each on a freshly started server. It covers the translation only, without speech recognition or voice. Memory is that of `llama-server` with a context of 4,096 tokens. QuantCheck itself measures neither.
- Run on 27 December 2026 with QuantCheck 3.12.0 and llama.cpp b10434.
- Check the license before you ship a model. [HY-MT's](https://huggingface.co/tencent/HY-MT1.5-1.8B/blob/main/License.txt) leaves out the EU, the UK and South Korea.

[How the count works](../../docs/flicker.md)
