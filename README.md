# claude-api-delegate

Delegate one coding task to a Claude agent using API credits in your Claude Console organization.

```sh
claude-api-run run --workspace ./demo-repo "Add input validation to parse_config and update its tests."
```

## Why the Agent SDK

Max, Ultra and Team subscriber API credits cover the Claude API, the Claude Agent SDK and Managed Agents. Claude Code usage, including ordinary `claude -p` sessions, falls outside this credits program. `claude-api-run` authenticates to the API with a Console key and uses the Agent SDK with its bundled CLI. [Anthropic's subscriber credits guide](https://platform.claude.com/docs/en/about-claude/api-credits-for-subscribers)

The wrapper checks the workspace and local budget, fetches the key, and sends the task to a worker over stdin. The worker reports the answer and estimated cost. The wrapper removes a temporary key and records the run.

## Requirements and installation

Use Linux or macOS, Python 3.8+ for the wrapper, Python 3.10+ for the SDK worker, and Git for `--worktree`. From the checkout, install the SDK and link the command into a directory on your PATH.

```sh
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
mkdir -p ~/.local/bin ~/.claude/skills
ln -s "$PWD/claude-api-run" ~/.local/bin/claude-api-run
ln -s "$PWD" ~/.claude/skills/delegate-to-claude-api
claude-api-run status
```

## Claude Console setup

1. On claude.ai, open **Settings > Billing** for Max or Ultra, or **Organization settings > Billing** for Team. In **API credits**, choose the Console organization that should get the credits. Choose carefully because changing the linked organization later requires contacting support. Unused credits expire each billing cycle, or monthly on annual plans. [Claim your API credits](https://platform.claude.com/docs/en/about-claude/api-credits-for-subscribers)
2. In the linked Console organization, create a dedicated workspace, set its spend limit, and create an API key in that workspace. Keep the key in a secret manager or a private file outside your repositories. [Console workspace limits](https://platform.claude.com/docs/en/api/rate-limits)
3. For a prepaid organization, keep purchased credits at zero and turn off auto-reload if you want requests to stop as soon as the included credits run out. That stop is enforced server side. Invoiced organizations can be billed for usage beyond the credits. [What happens when credits run out](https://platform.claude.com/docs/en/about-claude/api-credits-for-subscribers#when-credits-run-out)

## Configuration

Create `~/.config/claude-api-run/env` with mode 600. Use `KEY=value` lines and keep key values out of this file.

```sh
# Choose one key source. This is a fictional secret-manager command.
CLAUDE_API_RUN_KEY_COMMAND=example-vault read "demo-api-key" --output {out}
# CLAUDE_API_RUN_KEY_FILE=~/.secrets/demo-claude-api-key

# Optional tier overrides
# CLAUDE_API_RUN_MODEL_SONNET=claude-sonnet-5-6
# CLAUDE_API_RUN_MODEL_OPUS=claude-opus-5-6
# CLAUDE_API_RUN_MODEL_HAIKU=claude-haiku-5-5

# Optional machine-local cap and renewal day
# CLAUDE_API_RUN_MONTHLY_BUDGET=20
# CLAUDE_API_RUN_CYCLE_DAY=1

# Optional SDK interpreter
# CLAUDE_API_RUN_PYTHON=~/demo-install/.venv/bin/python
```

The key command runs without a shell and writes the API key to `{out}` in a private temporary directory. The wrapper deletes that directory after success, failure, Ctrl-C, or timeout. The file option uses an existing private key in place. Use `chmod 600` for that file.

The default worker interpreter is `.venv/bin/python` next to the real script, including when the command is symlinked onto PATH.

## Usage

```sh
claude-api-run status
claude-api-run ping
claude-api-run ping --model sonnet
claude-api-run models
claude-api-run run --workspace ./demo-repo --readonly "Review the parser for edge cases."
claude-api-run run --workspace ./demo-repo --model opus --worktree parser-fix "Fix the parser."
claude-api-run run --workspace ./demo-repo --worktree -- "Fix the parser in a timestamped worktree."
claude-api-run run --workspace ./demo-repo --max-budget 2.50 --json - < task.txt
```

| Option | Effect |
|---|---|
| `--workspace DIR` | Work in this code directory. Defaults to the current directory. |
| `--model sonnet\|opus\|haiku\|ID` | Use a tier or pass through an explicit API model ID. `run` defaults to Sonnet and `ping` to Haiku. |
| `--readonly` | Read and search files. |
| `--yolo` | Also allow shell commands. |
| `--worktree [NAME]` | Branch from HEAD under `claude-api-run/NAME` and keep the resulting worktree. Uncommitted changes are excluded. If the workspace is a subfolder, the agent works in the corresponding subfolder. |
| `--timeout SEC` | Interrupt agent work after this many seconds. Defaults to 1800. The worker waits briefly for a cost result. |
| `--max-budget USD` | Set the SDK's estimated per-task budget. By default the SDK receives no task budget. A model response can take the estimate over the threshold before the SDK stops. |
| `--json` | Print the worker's result object, including session ID, permission denials and estimated usage. |
| `TASK\|-` | Provide the task as an argument or read it from stdin. |

The model, mode and estimated cost go to stderr. `ping` sends one tiny read-only request from an empty temporary workspace and counts toward the monthly cap. `models` lists model IDs available to the configured key. `status` checks local configuration and reports cycle spend without contacting Anthropic.

### Modes

| Mode | Tool list | SDK permission mode |
|---|---|---|
| Read-only | Read, Glob, Grep | `dontAsk` |
| Edit (default) | Read, Glob, Grep, Edit, Write | `acceptEdits` |
| Yolo | Read, Glob, Grep, Edit, Write, Bash | `bypassPermissions` |

In read-only and edit modes, access outside the workspace is denied. In yolo mode it is not. There, `hide-key.sh` removes the API key from the environment of shell commands. That prevents accidental exposure, but a command running as your user can still find the key in the agent process.

### Local billing cap

The optional cap adds the SDK's estimated USD costs logged on this machine since the cycle began. At or above the cap, new tasks and pings are refused. Already started runs continue. Unknown costs count as zero, and `status` reports how many runs have unknown cost. The cycle renews at local midnight on the configured day (1 to 31, default 1), clamped to the month's last day. The Console is the source of billing totals. [SDK cost tracking](https://code.claude.com/docs/en/agent-sdk/cost-tracking)

## Data boundary

**Code tasks only.** Use workspaces containing code you may share with Anthropic. Keep client documents, transcripts, personal data, credentials and other secrets out of tasks and workspaces. The wrapper refuses `/`, your home directory, paths under `~/.config`, `~/.ssh`, `~/.claude`, `~/.gnupg`, `~/.kube`, `~/.aws`, `~/.docker`, and `~/.password-store`, and paths in `~/.config/claude-api-run/deny-paths`. Add one path per line. To allow a code folder inside one of the folders in `deny-paths`, add it to `~/.config/claude-api-run/allow-paths`; the last part of the path may have wildcards (`~/projects/client/app*`). The built-in list has no exceptions.

This tool is **not a sandbox**. Only use trusted code workspaces. The worker receives a minimal environment and a private Claude config directory, with user, project and local settings disabled and no MCP servers configured. It holds the dedicated API key during the run. In `--yolo` mode, shell commands have the filesystem access of your user account.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | Success |
| 1 | Error or agent refusal |
| 2 | Configuration or command-line error |
| 3 | Workspace refused |
| 4 | Key unavailable or too broadly accessible |
| 5 | API credits exhausted. Work may be incomplete. |
| 6 | Local monthly cap reached |
| 7 | Per-task budget reached. Check `git diff` for partial work. |
| 124 | Timeout |

## State and review

- `~/.local/state/claude-api-run/home` is the SDK's private config directory. The SDK keeps session transcripts there, which include task text and the code the agent read. Delete the directory to remove them.
- `~/.local/state/claude-api-run/runs.log` stores one JSON line per started run with time, workspace, model, mode, exit code, duration, estimated cost and turns. It excludes task text and keys.
- `~/.local/state/claude-api-run/worktrees` holds worktrees for review. They remain after the command exits.
- `CLAUDE_API_RUN_CONFIG_DIR`, `CLAUDE_API_RUN_STATE_DIR` and `CLAUDE_API_RUN_WORKER_CMD` are offline test hooks.

When delegating from another coding agent, use [SKILL.md](SKILL.md). Report the model, mode and cost, then review `git diff` in the workspace and verify the changes before keeping them.

## Tests

```sh
.venv/bin/python -m unittest discover -s tests
```

The suite runs offline with a fake worker, a fake key command, temporary Git repositories, mocked model responses and simulated SDK results.

## About the author

Created by Francisco Perdigon Romero (https://github.com/fperdigon), founder of Core AI (https://core-ai.net), a company specializing in privacy-focused enterprise AI solutions.
