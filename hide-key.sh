#!/bin/sh
# CLAUDE_CODE_SHELL_PREFIX wrapper: run the agent's shell commands without the API key.
unset ANTHROPIC_API_KEY
exec sh -c "$1"
