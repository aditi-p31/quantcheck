# Validate tool arguments and the active model window

[Back to the tool call guide](tools.md)

## Check the whole argument structure

Try [two fictional support requests](../examples/tools/support.jsonl). Save the file as `support.jsonl`. One customer
asks about a return period. The other wants a fee exception. Both replies must contain a structured call.

```sh
python3 -m pip install 'llm-quantcheck[schema]'
quantcheck tools --model my-model --tasks support.jsonl --validate-schema --min-passed 2
```

For the fee exception, `expect` requires the billing team. The schema also requires a summary of 5 to 300
characters. A string made up of ordinary spaces and tabs fails. Try these arguments for `prepare_review`.

| Arguments | Default matching | With `--validate-schema` |
|---|---|---|
| `{"team":"billing"}` | Pass | Missing required field |
| `{"team":"billing","summary":"Review the inspection fee."}` | Pass | Pass |
| `{"team":"support","summary":"Review the inspection fee."}` | Wrong team | Wrong team |

Use your application's actual tool definitions. Fields outside `required` may be omitted unless your expectation
or another constraint requires them. A structurally valid summary can still misrepresent the customer. Review its
meaning separately. In a local support test, a model produced a valid billing call and also asserted a policy
it had never looked up. A text description of a call never substitutes for a structured call.

- The optional extra checks Draft 2020-12 by default, or Draft 7 with `"$schema":"http://json-schema.org/draft-07/schema#"`.
  Local references such as `#/$defs/line` work. External references, dynamic references, nested schema IDs and unknown
  keywords stop the check. No reference is downloaded. Use schemas you trust, including their regular expressions.
- `format` and content keywords are annotations. QuantCheck warns when they appear. For `pattern`, a substring can match.
  Use `"pattern":"^ORD-[0-9]+$"` with a length or newline constraint if a final newline must fail.
  Some servers also compile patterns for generation. The example uses anchors and a character class because
  llama.cpp b10434 rejected an unanchored pattern and the `\S` escape.
  JSON Schema treats `5.0` as an integer. A stricter application parser may reject it. For `multipleOf`,
  QuantCheck checks the decimal representations of parsed values. Use integer cents for exact money amounts.
- Expected values listed in an `enum` or `const` use exact matching, including in optional and nested fields.
  A model that sends `1M` when the task expects `1m` fails even if both are valid choices.
  A free-text alternative still permits capitalization differences for other words. Keys that appear in neither
  `expect` nor `properties` fail even when the schema allows additional keys.
- The count in `targets[].schema_tasks_checked` reports tasks that reached argument validation. Text-only tasks,
  absent calls and replies rejected before that stage do not count. The normal summary omits private field values.
- A previous run saved without the check can be scored again with it. Keep the flag for a baseline that already used it.
  A baseline alone can pass when both builds make the same mistake. Use `--min-passed` with the full task count to require every answer.

## Check the active window on Ollama

The context you requested can exceed what the model actually gets. For a service that needs 64,000 tokens,
check the active window and both requests together.

```sh
quantcheck tools --base-url http://127.0.0.1:11434/v1 --model my-model \
  --tasks support.jsonl --validate-schema --min-passed 2 --min-ollama-context 64000 \
  --out-dir support-run --json result.json
```

This opt-in check reads Ollama's `/api/ps` on the same server before the first question and after each reply.
The initial size is informational. Ollama may reload the model with a different window for the first request.
Every reading after a reply must meet the minimum. A smaller window stops the run with exit 1. A missing,
ambiguous or invalid reading gives no result (exit 2). Transient status errors get one retry without resending
the prompt. If a copied tag is missing, try the original name shown by `ollama ps`. A changed model digest
also stops the run when the server supplies it. No setting is changed and no extra chat is sent.
Both sides of a comparison need the same minimum. Without the flag no active-window request is made.

In `targets[].ollama_context`, `minimum` is the requested floor, `before` appears for a loaded model and `observed`
lists readings after replies. These are snapshots. To check for silent truncation, test a prompt of the length
your service needs and compare the expected token count with the server's count using the same template.
To confirm a handoff actually occurred, check the application's record for the correct team and exactly one
successful action. This command never executes a function.
