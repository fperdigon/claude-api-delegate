"""Run one Claude Agent SDK query from a JSON request on stdin."""
import asyncio
from collections import deque
import json
import os
from pathlib import Path
import sys

import claude_agent_sdk
from claude_agent_sdk import (
    AssistantMessage, ClaudeAgentOptions, ClaudeSDKClient, ResultMessage, TextBlock,
)

READ_TOOLS = ['Read', 'Glob', 'Grep']
EDIT_TOOLS = READ_TOOLS + ['Edit', 'Write']
MODES = {
    'readonly': (READ_TOOLS, 'dontAsk'),
    'edit': (EDIT_TOOLS, 'acceptEdits'),
    'yolo': (EDIT_TOOLS + ['Bash'], 'bypassPermissions'),
}
INSTRUCTIONS = (
    "Read the repository's CLAUDE.md and AGENTS.md if present, and follow their conventions. "
    "Never commit or push unless the task says to do so. "
    "Finish with a short summary of what changed and what was not verified."
)
INTERRUPT_GRACE = 5


def build_options(request, stderr=None):
    tools, permission_mode = MODES[request['mode']]
    # The SDK otherwise falls back to PATH if its bundled executable is missing.
    sdk_dir = Path(claude_agent_sdk.__file__).resolve().parent
    cli = sdk_dir / '_bundled' / 'claude'
    if not cli.is_file() or not os.access(cli, os.X_OK):
        raise RuntimeError('the Claude Agent SDK bundled CLI is missing or is not executable')
    return ClaudeAgentOptions(
        cwd=request['workspace'],
        model=request['model'],
        max_budget_usd=request.get('max_budget_usd'),
        tools=list(tools),
        permission_mode=permission_mode,
        setting_sources=[],
        mcp_servers={},
        strict_mcp_config=True,
        cli_path=cli,
        system_prompt={'type': 'preset', 'preset': 'claude_code', 'append': INSTRUCTIONS},
        stderr=stderr,
    )


def failure(error, kind='error'):
    return dict(kind=kind, result='', total_cost_usd=None, model_usage=None,
                num_turns=None, session_id=None, permission_denials=[], error=error)


def classify_result(message, assistant_text=''):
    result = failure('')
    result.update(result=message.result or '', total_cost_usd=message.total_cost_usd,
                  model_usage=message.model_usage, num_turns=message.num_turns,
                  session_id=message.session_id, permission_denials=message.permission_denials or [])
    if message.stop_reason == 'refusal':
        result['error'] = message.result or assistant_text or 'The agent declined the task.'
    elif message.subtype == 'error_max_budget_usd':
        result.update(kind='max_budget', error='Task budget reached.')
    elif message.is_error or message.subtype != 'success' or message.terminal_reason in (
        'api_error', 'aborted_streaming', 'aborted_tools'
    ):
        detail = '\n'.join(message.errors or []) or message.result or assistant_text
        if 'credit balance is too low' in '\n'.join([detail, message.result or '', assistant_text]).casefold():
            result['kind'] = 'credits_exhausted'
        result['error'] = detail or message.terminal_reason or message.subtype
    else:
        result['kind'] = 'ok'
    return result


async def receive_result(client, task):
    await client.connect()
    await client.query(task)
    assistant_text = ''
    async for message in client.receive_response():
        if isinstance(message, ResultMessage):
            return classify_result(message, assistant_text)
        if isinstance(message, AssistantMessage):
            assistant_text = '\n'.join(block.text for block in message.content if isinstance(block, TextBlock))
    return failure('The SDK ended without a result.')


async def interrupt_and_drain(client, pending):
    interrupt = asyncio.create_task(client.interrupt())
    try:
        # A result can arrive before the interrupt acknowledgement, or without it.
        return await asyncio.shield(pending)
    finally:
        interrupt.cancel()
        await asyncio.gather(interrupt, return_exceptions=True)


async def run_agent(request):
    stderr = deque(maxlen=12)
    client = ClaudeSDKClient(options=build_options(request, stderr.append))
    pending = asyncio.create_task(receive_result(client, request['task']))
    timed_out = False
    try:
        done, _ = await asyncio.wait([pending], timeout=request['timeout'])
        if done:
            result = pending.result()
        else:
            timed_out = True
            result = await asyncio.wait_for(interrupt_and_drain(client, pending), INTERRUPT_GRACE)
    except Exception as error:
        if timed_out:
            result = failure('')
        else:
            detail = '\n'.join(filter(None, [str(error), *stderr]))[-4000:]
            kind = 'credits_exhausted' if 'credit balance is too low' in detail.casefold() else 'error'
            result = failure(detail or type(error).__name__, kind)
    finally:
        if not pending.done():
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)
        try:
            await client.disconnect()
        except Exception as error:
            if not timed_out and result['kind'] == 'ok':
                result.update(kind='error', error='SDK disconnect failed: %s' % error)
    if timed_out:
        result.update(kind='timeout', error='Timed out after %ss.' % request['timeout'])
    return result


def main():
    try:
        request = json.load(sys.stdin)
        result = asyncio.run(run_agent(request))
    except Exception as error:
        result = failure(str(error) or type(error).__name__)
    print(json.dumps(result))


if __name__ == '__main__':
    main()
