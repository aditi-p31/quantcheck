# Text task rules

Use [tasks.jsonl](tasks.jsonl) as a starting point. Its 16 original examples exercise short replies in English, Spanish, Japanese, German and French. They check specific output requirements. Choose realistic cases from your own workload before drawing a deployment conclusion.

## Write a task

Save one JSON object per line in UTF-8. Keep the file private if it contains internal examples. Each object requires a unique string `id`, a nonblank `prompt` and a nonempty `checks` object. The optional `system` message and `tag` accept nonblank strings or null. IDs and tags must fit on one printable line with no surrounding spaces. Only the prompt and optional system message are sent to the model.

```jsonl
{"id":"arrival","prompt":"Return only the train's arrival time in HH:MM. It departs at 08:40 and travels for 35 minutes.","checks":{"exact":"09:15"}}
{"id":"status","prompt":"Order 007 has shipped. Output only JSON with keys id (string) and shipped (boolean).","checks":{"json_equals":{"id":"007","shipped":true}}}
{"id":"route","prompt":"Route a return to RETURNS or RMA. Reply with one label only, without spaces or a final newline.","checks":{"raw_one_of":["RETURNS","RMA"]}}
```

All specified checks must pass. Blank lines, unknown fields, duplicate JSON keys, invalid rules and repeated IDs stop loading. Check your own expected answers before running models. The loader detects some contradictory rules, including an exact reference that fails another check.

| Rule | Value | Pass condition |
|---|---|---|
| `exact` | Nonempty string without outer whitespace | The stripped reply matches exactly, including case, punctuation and internal spacing. |
| `raw_one_of` | List of distinct nonblank strings, used as the only check | The complete decoded reply matches one listed string, including all whitespace and line endings. |
| `json_equals` | Nonempty object or array | The entire reply parses as JSON. Every key, value, type and array position matches. Object key order is free. |
| `contains` | List of distinct nonblank strings | Every literal substring occurs with matching case. |
| `excludes` | List of distinct nonblank strings | No listed literal substring occurs with matching case. |
| `line_count` | Positive integer | Exactly this many lines after stripping outer whitespace. Interior blank lines fail. |
| `bullet_count` | Positive integer | Exactly this many lines after stripping outer whitespace, each starting with a hyphen and a space followed by nonblank text. |
| `max_words` | Positive integer | At most this many whitespace-separated tokens. A standalone bullet marker counts as one. |

Choose the rule that matches the receiving system. For a strict queue lookup, the route example accepts `RETURNS` and `RMA`. It rejects `rma`, `RMA-QUEUE` and `"RETURNS\n"` (a label followed by a newline). Use a one-item list for a single strict label. If the receiver also accepts a final newline, list that variant explicitly. Preserve the original answer in the export. The grader cannot recover whitespace stripped by the collector. Use `exact` when outer whitespace should be ignored and `json_equals` for structured values.

Literal checks examine the original response with no regular expressions or Unicode normalization. A substring can match inside another word. A whitespace count does not segment languages that omit word spaces. These checks cannot judge factual accuracy beyond the specified constraints.

For example, a reply of “North Gate stays closed at 16:30.” contains both “North Gate” and “16:30” but reverses the meaning of the notice. The bundled task now requires the complete sentence “North Gate reopens at 16:30.” The packing list also fixes the item order and spelling so pluralized names cannot pass by substring alone.

JSON distinguishes booleans, integers, decimals, strings and null. For instance, `true`, `1`, `1.0` and `"1"` differ. Tasks and replies allow up to 64 nested JSON objects or arrays. Integers allow up to 512 digits. Decimal or exponent notation must round-trip through a finite Python float without changing the decimal value. Duplicate keys, malformed Unicode, nonfinite numbers, surrounding commentary and code fences fail.

Only a completed `stop` reply can pass. Empty or malformed answers and unexpected finish reasons fail. A token cap (`length` or `max_tokens`) fails even if the visible answer would pass. Read the failures alongside the reference build's results. A shared failure can reflect an unclear task or an inadequate generation budget.
