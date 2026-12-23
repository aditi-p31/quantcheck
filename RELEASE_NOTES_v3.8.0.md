# quantcheck v3.8.0

`pip install --upgrade llm-quantcheck`

- **Ask several times.** `quantcheck quick` and `quantcheck sweep` take `--repeat 3` and show which questions change their result. One bad repeat flags a build.
- **Ask the way your product does.** `--temperature` and `--seed` set what a server is asked.
- **One page for people who do not read logs.** `quantcheck report FOLDER` makes a web page from a run, with the result first. It shows no answers of the model unless you ask for them.
- **Stricter tool calls.** `quantcheck tools` no longer counts a reply that was cut off, refused or filtered, or -23 where 23 is right. It gives no result if the replies come from two models, two servers or a cache. Compare counts only between runs of the same version.
- An agent skill for coding agents, in `skills/check-quantized-model`.

These commands are newer than the paper and are not evaluated in it. No study data or analysis value changes.
