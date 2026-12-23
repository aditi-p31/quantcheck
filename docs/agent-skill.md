# Let your coding agent check the model

Ask your agent "Is this model broken?" and it runs QuantCheck, reads the result and tells you what to do next. The skill works in Claude Code, Codex, Cursor, Gemini CLI, GitHub Copilot, OpenCode and other agents that read the open [Agent Skills](https://agentskills.io) format.

## Install it

**Claude Code:**

```sh
claude plugin marketplace add aditi-p31/quantcheck
claude plugin install quantcheck@aditi-p31-quantcheck
```

**Most other agents.** You need Node.js:

```sh
npx skills add aditi-p31/quantcheck --skill check-quantized-model -g
```

**By hand.** Copy the folder [`skills/check-quantized-model`](../skills/check-quantized-model) to:

| Agent | Folder |
|---|---|
| Codex, Cursor, Gemini CLI, GitHub Copilot, OpenCode, Zed | `~/.agents/skills/` |
| Claude Code | `~/.claude/skills/` |

## Then ask

- "Is `qwen2.5-coder:3b-instruct-q2_K` in my Ollama OK?"
- "Which of these three builds should I use?"
- "My local model stopped calling tools. Is it the model?"
- "Add a check to our CI that stops a broken model."

## What it may do

It asks you before it installs QuantCheck, downloads a model or sends questions to another computer. It has no code of its own: it is [one text file](../skills/check-quantized-model/SKILL.md) that you can read first.

The Claude Code lines were run with version 2.1.223. The other lines come from the documentation of [`skills`](https://github.com/vercel-labs/skills) and of the agents, read on 2026-12-22.
