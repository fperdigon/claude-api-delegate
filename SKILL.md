---
name: delegate-to-claude-api
description: Delegate one code task through claude-api-run using Claude API credits. Use when asked for a Claude API agent, to use Claude API credits for coding, or to get a separate Claude agent's review. Send only code that may be shared with Anthropic.
---

# delegate-to-claude-api

`claude-api-run` is the Python wrapper beside this file. The worker uses the Claude Agent SDK and a Console workspace key. See [README.md](README.md) for installation and credit setup.

## Data boundary

Delegate **code tasks only** in code workspaces you may share with Anthropic. Keep client documents, transcripts, personal data, credentials and other secrets out of the task and workspace. The agent can send what it reads to Anthropic. The wrapper refuses home, root, standard credential directories and paths in `~/.config/claude-api-run/deny-paths`. This tool is **not a sandbox**.

## Use

```sh
claude-api-run status
claude-api-run ping
claude-api-run models
claude-api-run run --workspace ./demo-repo "Fix the parser."
claude-api-run run --workspace ./demo-repo --readonly "Review the parser."
claude-api-run run --workspace ./demo-repo --model opus --worktree parser-fix "Fix the parser."
claude-api-run run --workspace ./demo-repo --worktree -- "Fix the parser in a timestamped worktree."
claude-api-run run --workspace ./demo-repo --max-budget 2.50 --json - < task.txt
```

Default mode allows file edits. Use `--readonly` for questions and reviews. Use `--yolo` only for tasks that need shell commands in a trusted workspace. Worktrees start from HEAD and exclude uncommitted changes. Look for the path on stderr.

Models are `sonnet` (default), `opus`, `haiku` or an explicit API model ID. `ping` defaults to Haiku and counts toward the monthly cap. `--timeout` defaults to 1800 seconds. A per-task budget applies only when set with `--max-budget`.

State the **model, mode and estimated cost** each time. Say when cost is unknown. Review `git diff` and verify the result in the folder the agent worked in. After timeouts or budget failures, check for partial edits before retrying.

| Code | Meaning |
|---|---|
| 0 | Success |
| 1 | Error or refusal |
| 2 | Configuration or command-line error |
| 3 | Workspace refused |
| 4 | Key not obtained |
| 5 | API credits exhausted |
| 6 | Local monthly cap reached |
| 7 | Per-task budget reached |
| 124 | Timeout |

Optional machine-specific notes may live in untracked `LOCAL.md` beside this skill. Keep secrets out of that file.
