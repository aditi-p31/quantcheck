# Does this model still call tools properly?

An agent needs a model that calls tools (functions). A quantized file or a wrong chat template can break this while normal answers still look fine. `quantcheck tools` asks 14 easy questions and shows what went wrong. You need [QuantCheck](cli.md) and a running model server, such as Ollama or llama.cpp. No tool is run.

```sh
quantcheck tools --list                # the models on your running server
quantcheck tools --model my-model
```

```text
my-model: 5 of 14 tool calls were right.

  Question                      What the model did      Problem
  What is the weather in Oslo?  {"name": "get_weath...  wrote the call as text
  What time is it in Tokyo?     {"name": "get_time"...  wrote the call as text
  Set a timer for 5 minutes.    set_timer(minutes="5")  number sent as text
  Set the heating to 21.5 ...   set_heating {"degre...  broken JSON arguments
  Turn off the light in ...     The light is off now.   no call
  and 4 more

6 calls were written as text. The chat template of this file or the tool parser
of the server may be missing.

All answers: quantcheck-tools-TIME/tools.private.json
Add --show-answers to read whole answers.

Compare another build with this one:
  quantcheck tools --model OTHER-MODEL --baseline quantcheck-tools-TIME/tools.private.json
```

Two questions need no tool, and two ask the model to use a tool result. They count too. There is no limit, unless you set one with `--min-passed N`.

## Did the new build get worse?

```sh
quantcheck tools --model old-build --out-dir old
quantcheck tools --model new-build --baseline old/tools.private.json --out-dir new
```

```text
new-build: 12 of 14 tool calls were right, 14 in the baseline. FLAGGED, 2 that were right there are wrong now.

  Question that passed before  What the model did      Problem
  What time is it in Tokyo?    get_weather(city="T...  wrong function
  Compare the weather in ...   get_weather(city="P...  only 1 of 2 calls

All answers: new/tools.private.json
Add a new --out-dir and --show-answers to read whole answers.
```

## Your own tools

Write one task per line and add `--tasks FILE`:

```json
{"id": "weather", "messages": [{"role": "user", "content": "What is the weather in Oslo?"}], "tools": [{"type": "function", "function": {"name": "get_weather", "parameters": {"type": "object", "properties": {"city": {"type": "string"}}}}}], "expect": {"calls": [{"name": "get_weather", "arguments": {"city": "Oslo"}}]}}
```

- `"calls": []` means that no tool should be called.
- `{"text": "23"}` in `expect` means that the answer must contain this text.
- Capital letters and extra spaces do not matter, except in an `enum`. The order of a list does.
- A field of the tool that `expect` does not name is not checked.

The screen then shows only the ids of your tasks.

## Good to know

| Exit code | Meaning |
|---|---|
| 0 | done |
| 1 | below `--min-passed`, or worse than the baseline |
| 2 | no result. The last line says why |

For another server, add `--base-url URL`, and `--key-env NAME` if it needs a key. For CI, add `--json FILE` or `--junit FILE`. The file `tools.private.json` holds all questions and answers.

**Tried so far, on one Mac:** `qwen2.5-coder:1.5b` with Ollama and with llama.cpp, and `qwen2.5-coder:0.5b` with Ollama. In all three runs only 1 of 14 was right, because the model wrote its calls as text. With a chat template that does not know tools, it made no call at all. No model with working tool calls was tried yet. The examples above come from a stand-in server.
