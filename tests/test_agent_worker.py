"""Offline tests for SDK option mapping and result handling."""
import asyncio
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

try:
    import agent_worker as worker
except ModuleNotFoundError as error:
    if error.name != 'claude_agent_sdk':
        raise
    worker = None


def message(**changes):
    fields = dict(subtype='success', result='answer', is_error=False, stop_reason='end_turn',
                  terminal_reason='completed', errors=None, total_cost_usd=0.28,
                  model_usage={'model-id': {'costUSD': 0.28}}, num_turns=2,
                  session_id='session', permission_denials=[{'tool_name': 'Read'}])
    fields.update(changes)
    return SimpleNamespace(**fields)


@unittest.skipIf(worker is None, 'claude-agent-sdk is not installed')
class AgentWorker(unittest.TestCase):
    def request(self, mode='edit', budget=None):
        return dict(workspace=str(Path.cwd()), model='test-model-id', mode=mode,
                    max_budget_usd=budget, task='test task', timeout=0.02)

    def test_options(self):
        cases = [
            ('readonly', ['Read', 'Glob', 'Grep'], 'dontAsk'),
            ('edit', ['Read', 'Glob', 'Grep', 'Edit', 'Write'], 'acceptEdits'),
            ('yolo', ['Read', 'Glob', 'Grep', 'Edit', 'Write', 'Bash'], 'bypassPermissions'),
        ]
        for mode, tools, permissions in cases:
            with self.subTest(mode=mode):
                options = worker.build_options(self.request(mode))
                self.assertEqual(options.tools, tools)
                self.assertEqual(options.permission_mode, permissions)
                self.assertEqual(options.allowed_tools, [])
                self.assertEqual(options.setting_sources, [])
                self.assertTrue(options.strict_mcp_config)
                self.assertEqual(options.mcp_servers, {})
                self.assertEqual(options.cwd, str(Path.cwd()))
                self.assertEqual(options.model, 'test-model-id')
                self.assertIsNone(options.max_budget_usd)
                self.assertEqual(options.system_prompt['preset'], 'claude_code')
                self.assertIn('CLAUDE.md', options.system_prompt['append'])
                self.assertIn('AGENTS.md', options.system_prompt['append'])
                self.assertEqual(Path(options.cli_path).parent.name, '_bundled')
        self.assertEqual(worker.build_options(self.request(budget=1.25)).max_budget_usd, 1.25)

    def test_classifies_sdk_results(self):
        cases = [
            (message(), '', 'ok'),
            (message(is_error=True, stop_reason='refusal', result=None), 'I decline', 'error'),
            (message(is_error=True, terminal_reason='api_error',
                     result='Your CREDIT BALANCE IS TOO LOW'), '', 'credits_exhausted'),
            (message(is_error=True, terminal_reason='api_error', result=None),
             'Credit balance is too low', 'credits_exhausted'),
            (message(subtype='error_during_execution', errors=['Could not start']), '', 'error'),
            (message(subtype='error_max_budget_usd', is_error=True, result=None), '', 'max_budget'),
            (message(result='The string "credit balance is too low"'), '', 'ok'),
        ]
        for msg, assistant_text, expected in cases:
            with self.subTest(expected=expected, message=msg):
                result = worker.classify_result(msg, assistant_text)
                self.assertEqual(result['kind'], expected)
                self.assertEqual(result['total_cost_usd'], 0.28)
                self.assertEqual(result['num_turns'], 2)
                self.assertEqual(result['permission_denials'], [{'tool_name': 'Read'}])
        self.assertEqual(worker.classify_result(cases[1][0], 'I decline')['error'], 'I decline')

    def test_timeout_interrupts_and_collects_result_cost(self):
        class FakeClient:
            def __init__(self, options):
                self.interrupted = asyncio.Event()

            async def connect(self):
                pass

            async def query(self, task):
                pass

            async def receive_response(self):
                await self.interrupted.wait()
                yield message(terminal_reason='aborted_streaming')

            async def interrupt(self):
                self.interrupted.set()
                await asyncio.sleep(60)

            async def disconnect(self):
                pass

        with patch.object(worker, 'ClaudeSDKClient', FakeClient), \
                patch.object(worker, 'ResultMessage', SimpleNamespace):
            result = asyncio.run(worker.run_agent(self.request()))
        self.assertEqual(result['kind'], 'timeout')
        self.assertEqual(result['total_cost_usd'], 0.28)


if __name__ == '__main__':
    unittest.main()
