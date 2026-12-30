# Does this model still call tools properly?

`quantcheck tools` checks 14 questions. These Ollama models ran on one Mac.

| Model | Right |
|---|---|
| `qwen2.5:1.5b-instruct-q4_K_M` | 12 of 14 |
| `qwen2.5:1.5b-instruct-q2_K`, a smaller file of the same model | 4 of 14 |
| `qwen2.5-coder:1.5b-instruct-q4_K_M` | 1 of 14, calls written as text |

## Try it

Start Ollama or llama.cpp. [QuantCheck](cli.md) checks calls without executing them.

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

Two questions need no tool and two use tool results. Set a threshold with `--min-passed N`.

For an alias, check which build the server reports.

```sh
quantcheck tools --model staging --reported-model build-42 --min-passed 12
```

With `--reported-model`, a missing or different name stops the run (exit 2). This cannot verify the weights.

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

Write one task per line and add `--tasks FILE`.

```json
{"id": "weather", "messages": [{"role": "user", "content": "What is the weather in Oslo?"}], "tools": [{"type": "function", "function": {"name": "get_weather", "parameters": {"type": "object", "properties": {"city": {"type": "string"}}}}}], "expect": {"calls": [{"name": "get_weather", "arguments": {"city": "Oslo"}}]}}
```

Choose one rule in `expect`. These three require a nonempty reply without calls.

- `{"calls": []}` accepts any text, even an unrelated reply.
- `{"text": "23"}` requires this text somewhere. -23 is another number.
- `{"exact": "Which city?"}` requires the whole answer. Use it for fixed wording. Extra claims and paraphrases fail. Case and internal spacing matter. Leading thinking blocks are removed and outer whitespace is trimmed.

Argument and `text` matching ignores case and extra spaces except in an `enum`. List order matters. Call order does not. Declared fields outside `expect` are ignored by default.

[Check required arguments and the active Ollama window](tools-reference.md) with `--validate-schema` and `--min-ollama-context`.

## Good to know

| Exit code | Meaning |
|---|---|
| 0 | done |
| 1 | below `--min-passed`, worse than the baseline, or below the requested Ollama context |
| 2 | no result, including unknown required context |

Only complete answers count. Errors, refusals, truncation and filtering fail a task. Mixed models or fingerprints, unknown finish reasons and cached baseline replays give no result. With `--baseline`, different requested names must yield different reported names.

For remote servers use `--base-url URL` and optionally `--key-env NAME`. For CI use `--json FILE` or `--junit FILE`. Keep `tools.private.json` private. It contains questions and answers.

The examples above come from a stand-in server.
