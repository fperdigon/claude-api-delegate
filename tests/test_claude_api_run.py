"""Offline wrapper tests with fake worker and key command executables."""
import importlib.machinery
import importlib.util
import io
import json
import os
import shlex
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'claude-api-run'
KEY = 'fake-test-api-key'
TASK = 'distinct task text for the offline test'

FAKE_KEY_COMMAND = r'''#!/usr/bin/env python3
import pathlib, sys
base = pathlib.Path(__file__).resolve().parent
assert sys.argv[1:3] == ['read', 'item with spaces']
key = pathlib.Path(sys.argv[3])
(base / 'key-path').write_text(str(key))
key.write_text('fake-test-api-key\n')
if (base / 'key-fail').exists():
    print('fake-test-api-key', file=sys.stderr)
    sys.exit(1)
'''

FAKE_WORKER = r'''#!/usr/bin/env python3
import json, os, pathlib, signal, subprocess, sys, time
base = pathlib.Path(__file__).resolve().parent
request = json.load(sys.stdin)
key_file = (base / 'key-path').read_text() if (base / 'key-path').exists() else None
settings = json.loads((base / 'worker-settings').read_text()) if (base / 'worker-settings').exists() else {}
if settings.get('hang'):
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    child = subprocess.Popen([sys.executable, '-c',
        'import signal,sys,time; signal.signal(signal.SIGTERM, signal.SIG_IGN); '
        'from pathlib import Path; Path(sys.argv[1]).touch(); time.sleep(1); Path(sys.argv[2]).touch()',
        str(base / 'child-ready'), str(base / 'child-survived')])
    while not (base / 'child-ready').exists():
        time.sleep(0.01)
else:
    child = None
record = {'argv': sys.argv[1:], 'cwd': os.getcwd(), 'env': dict(os.environ),
          'request': request, 'key_file': key_file,
          'key_mode': oct(os.stat(key_file).st_mode & 0o777) if key_file else None,
          'pid': os.getpid(), 'child': child.pid if child else None}
(base / 'record.json').write_text(json.dumps(record))
if settings.get('hang'):
    time.sleep(60)
if settings.get('crash'):
    print('worker crashed with ' + os.environ['ANTHROPIC_API_KEY'], file=sys.stderr)
    sys.exit(1)
response = {'kind': 'ok', 'result': 'agent answer', 'total_cost_usd': 0.25,
            'model_usage': {'test-model': {'costUSD': 0.25}}, 'num_turns': 2,
            'session_id': 'test-session', 'permission_denials': [], 'error': ''}
response.update(settings)
print(json.dumps(response))
'''


def load_wrapper():
    loader = importlib.machinery.SourceFileLoader('claude_api_run_test', str(SCRIPT))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


class ClaudeApiRun(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        tempdir = patch.object(tempfile, 'tempdir', str(self.base))
        tempdir.start()
        self.addCleanup(tempdir.stop)
        self.cfg = self.base / 'cfg'
        self.state = self.base / 'state'
        self.ws = self.base / 'project'
        self.cfg.mkdir()
        self.ws.mkdir()
        self.out = self.base / 'record.json'
        self.log = self.state / 'runs.log'
        for name, body in (('worker', FAKE_WORKER), ('keycmd', FAKE_KEY_COMMAND)):
            path = self.base / name
            path.write_text(body)
            path.chmod(0o755)
        self.env = dict(os.environ, CLAUDE_API_RUN_CONFIG_DIR=str(self.cfg),
                        CLAUDE_API_RUN_STATE_DIR=str(self.state),
                        CLAUDE_API_RUN_WORKER_CMD=shlex.quote(str(self.base / 'worker')),
                        TMPDIR=str(self.base), LANG='C.UTF-8',
                        ANTHROPIC_API_KEY='caller-key', ANTHROPIC_BASE_URL='caller-url',
                        CLAUDE_CONFIG_DIR='caller-config', CALLER_API_TOKEN='caller-token',
                        GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1',
                        GIT_CEILING_DIRECTORIES=str(self.base),
                        TZ='UTC0')

    def configure(self, **extra):
        values = {'CLAUDE_API_RUN_KEY_COMMAND':
                  '%s read "item with spaces" {out}' % shlex.quote(str(self.base / 'keycmd'))}
        if extra.get('CLAUDE_API_RUN_KEY_FILE'):
            values.clear()
        values.update(extra)
        (self.cfg / 'env').write_text(''.join('%s=%s\n' % item for item in values.items()))

    def run_tool(self, *args, code=0, stdin=None, script=SCRIPT):
        result = subprocess.run([sys.executable, str(script), *args], env=self.env,
                                capture_output=True, text=True, input=stdin, timeout=12)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result

    def run_task(self, *args, **kwargs):
        return self.run_tool('run', '--workspace', str(self.ws), *args, **kwargs)

    def record(self):
        return json.loads(self.out.read_text())

    def worker_settings(self, **settings):
        (self.base / 'worker-settings').write_text(json.dumps(settings))

    def assert_key_removed(self):
        key_file = Path((self.base / 'key-path').read_text())
        self.assertFalse(key_file.parent.exists())

    def git(self, *args):
        return subprocess.check_output(['git', '-C', str(self.ws), *args],
                                       env=self.env, stderr=subprocess.PIPE, text=True).strip()

    def test_run_minimal_env_and_key_removed(self):
        self.configure()
        result = self.run_task(TASK)
        self.assertEqual(result.stdout, 'agent answer\n')
        self.assertIn('claude-sonnet-5-6 (edit)', result.stderr)
        self.assertIn('cost: ~$0.2500 (estimate)', result.stderr)
        rec = self.record()
        self.assertEqual(rec['request']['task'], TASK)
        self.assertIsNone(rec['request']['max_budget_usd'])
        self.assertEqual(rec['argv'], [])
        self.assertEqual(rec['cwd'], str(self.ws))
        self.assertEqual(rec['request']['workspace'], str(self.ws))
        self.assertEqual(set(rec['env']), {
            'PATH', 'HOME', 'LANG', 'TERM', 'NO_COLOR', 'ANTHROPIC_API_KEY',
            'CLAUDE_CONFIG_DIR', 'CLAUDE_CODE_DISABLE_AUTO_MEMORY',
            'CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC',
        })
        self.assertEqual(rec['env']['ANTHROPIC_API_KEY'], KEY)
        self.assertEqual(rec['env']['CLAUDE_CONFIG_DIR'], str(self.state / 'home'))
        self.assertEqual((self.state / 'home').stat().st_mode & 0o777, 0o700)
        self.assertEqual(rec['key_mode'], '0o600')
        self.assert_key_removed()
        log = self.log.read_text()
        self.assertNotIn(TASK, log)
        self.assertNotIn(KEY, log)
        entry = json.loads(log)
        self.assertEqual(set(entry), {'at', 'workspace', 'model', 'mode', 'exit',
                                      'seconds', 'cost_usd', 'turns'})
        self.assertEqual((entry['exit'], entry['cost_usd'], entry['turns']), (0, 0.25, 2))

    def test_modes_models_budget_json_and_stdin(self):
        self.configure(CLAUDE_API_RUN_MODEL_OPUS='custom-opus')
        result = self.run_task('--readonly', '--model', 'opus', '--max-budget', '1.5',
                               '--json', '-', stdin=TASK)
        self.assertEqual(json.loads(result.stdout)['session_id'], 'test-session')
        self.assertEqual(json.loads(result.stdout)['model_usage']['test-model']['costUSD'], 0.25)
        request = self.record()['request']
        self.assertEqual((request['task'], request['mode'], request['model'],
                          request['max_budget_usd']), (TASK, 'readonly', 'custom-opus', 1.5))
        self.run_task('--yolo', '--model', 'explicit-id', TASK)
        request = self.record()['request']
        self.assertEqual((request['mode'], request['model']), ('yolo', 'explicit-id'))
        env = self.record()['env']
        self.assertNotIn('CLAUDE_CODE_SUBPROCESS_ENV_SCRUB', env)
        command = 'printf "%s|%s" "${ANTHROPIC_API_KEY-unset}" "a b"'
        output = subprocess.check_output([env['CLAUDE_CODE_SHELL_PREFIX'], command], env=env, text=True)
        self.assertEqual(output, 'unset|a b')

    def test_unconfigured_and_bad_config(self):
        self.assertIn('NOT READY', self.run_tool('status', code=2).stdout)
        self.assertIn('not configured', self.run_task(TASK, code=2).stderr)
        for name, value, message in [
            ('KEY_COMMAND', 'read', 'must contain {out}'),
            ('KEY_COMMAND', "read 'missing {out}", 'valid command'),
            ('MONTHLY_BUDGET', 'NaN', 'nonnegative'),
            ('MONTHLY_BUDGET', '-1', 'nonnegative'),
            ('CYCLE_DAY', '0', '1 to 31'),
            ('CYCLE_DAY', '32', '1 to 31'),
            ('CYCLE_DAY', '1.5', '1 to 31'),
        ]:
            with self.subTest(name=name, value=value):
                self.configure(**{'CLAUDE_API_RUN_' + name: value})
                self.assertIn(message, self.run_task(TASK, code=2).stderr)
        with (self.cfg / 'env').open('a') as config:
            config.write('CLAUDE_API_RUN_KEY_FILE=/unused\n')
        self.assertIn('only one of', self.run_tool('status', code=2).stdout)
        self.assertFalse(self.out.exists())

    def test_denied_workspaces(self):
        self.configure()
        denied = self.base / 'private'
        denied.mkdir()
        child = denied / 'child'
        child.mkdir()
        (self.cfg / 'deny-paths').write_text('# private projects\n' + str(denied) + '\n')
        link = self.ws / 'alias'
        link.symlink_to(child)
        for path in (child, link, Path.home(), Path('/'), self.base / 'missing'):
            with self.subTest(path=path):
                result = self.run_tool('run', '--workspace', str(path), TASK, code=3)
                self.assertIn('REFUSED', result.stderr)
        self.assertFalse(self.out.exists())

    def test_allowed_code_folder_inside_a_denied_one(self):
        self.configure()
        denied = self.base / 'private'
        for name in ('code', 'code-fix/sub', 'data', 'data/code'):
            (denied / name).mkdir(parents=True)
        (self.cfg / 'deny-paths').write_text(str(denied) + '\n')
        (self.cfg / 'allow-paths').write_text('# code only\n' + str(denied) + '/code*\n')
        link = denied / 'code-link'
        link.symlink_to(denied / 'data')
        for path in (denied / 'code', denied / 'code-fix' / 'sub'):
            with self.subTest(path=path):
                self.run_tool('run', '--workspace', str(path), TASK)
        for path in (denied, denied / 'data', denied / 'data' / 'code', denied / 'code' / '..', link, Path.home()):
            with self.subTest(path=path):
                self.assertIn('REFUSED', self.run_tool('run', '--workspace', str(path), TASK, code=3).stderr)

    def test_key_file_and_failed_key_command(self):
        key_file = self.cfg / 'api-key'
        key_file.write_text(KEY + '\n')
        self.configure(CLAUDE_API_RUN_KEY_FILE=str(key_file))
        key_file.chmod(0o644)
        result = self.run_task(TASK, code=4)
        self.assertIn('readable by other users', result.stderr)
        key_file.chmod(0o600)
        self.run_task(TASK)
        self.assertEqual(self.record()['env']['ANTHROPIC_API_KEY'], KEY)
        self.assertTrue(key_file.exists())
        self.configure()
        (self.base / 'key-fail').touch()
        result = self.run_task(TASK, code=4)
        self.assertIn('did not write the key', result.stderr)
        self.assertNotIn(KEY, result.stderr)
        self.assert_key_removed()

    def test_result_exit_codes_and_key_cleanup(self):
        self.configure()
        for kind, code, message in [
            ('error', 1, 'test error'),
            ('credits_exhausted', 5, 'credits ran out'),
            ('max_budget', 7, 'git diff'),
            ('timeout', 124, 'timed out'),
        ]:
            with self.subTest(kind=kind):
                self.worker_settings(kind=kind, error='test error')
                result = self.run_task('--json', TASK, code=code)
                self.assertIn(message, result.stderr)
                self.assertEqual(json.loads(result.stdout)['kind'], kind)
                entry = json.loads(self.log.read_text().splitlines()[-1])
                self.assertEqual((entry['exit'], entry['cost_usd']), (code, 0.25))
                self.assert_key_removed()

    def test_worker_crash_stderr_redacted(self):
        self.configure()
        self.worker_settings(crash=True)
        result = self.run_task(TASK, code=1)
        self.assertIn('worker crashed with [redacted]', result.stderr)
        self.assertNotIn(KEY, result.stderr)
        self.assertIsNone(json.loads(self.log.read_text())['cost_usd'])
        self.assert_key_removed()

    def test_interrupt_kills_group_and_removes_key(self):
        self.configure()
        self.worker_settings(hang=True)
        with subprocess.Popen([sys.executable, str(SCRIPT), 'run', '--workspace',
                               str(self.ws), TASK], env=self.env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as proc:
            try:
                deadline = time.monotonic() + 5
                while not self.out.exists() and proc.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertTrue(self.out.exists())
                proc.send_signal(signal.SIGINT)
                _, stderr = proc.communicate(timeout=8)
                self.assertEqual(proc.returncode, 1, stderr)
                self.assertIn('interrupted', stderr)
            finally:
                if proc.poll() is None:
                    proc.kill()
        self.assertFalse((self.base / 'child-survived').exists())
        self.assert_key_removed()

    def test_backstop_kills_group(self):
        self.configure()
        self.worker_settings(hang=True)
        wrapper = load_wrapper()
        with patch.dict(os.environ, self.env), patch.object(wrapper, 'CONFIG_DIR', self.cfg), \
                patch.object(wrapper, 'STATE_DIR', self.state), \
                patch.object(wrapper, 'WORKER_CMD', self.env['CLAUDE_API_RUN_WORKER_CMD']), \
                patch.object(wrapper, 'WORKER_GRACE', 0.25), \
                patch.object(wrapper, 'KILL_GRACE', 0.1), \
                patch('sys.stdout', new_callable=io.StringIO), \
                patch('sys.stderr', new_callable=io.StringIO) as stderr:
            self.assertEqual(wrapper.main(['run', '--workspace', str(self.ws),
                                          '--timeout', '0.15', TASK]), 124)
        self.assertIn('timed out', stderr.getvalue())
        self.assertTrue((self.base / 'child-ready').exists())
        self.assertFalse((self.base / 'child-survived').exists())
        self.assert_key_removed()

    def test_monthly_cap_exact_boundary_and_corrupt_lines(self):
        self.configure(CLAUDE_API_RUN_MONTHLY_BUDGET='0.30')
        self.state.mkdir()
        now = datetime.now().astimezone().isoformat()
        last_cycle = (date.today().replace(day=1) - timedelta(days=1)).isoformat()
        self.log.write_text('bad json\n[]\n' + ''.join(json.dumps({'at': at, 'cost_usd': cost}) + '\n'
                            for at, cost in [(last_cycle, 99), (now, None), (now, 0.1)]))
        self.worker_settings(total_cost_usd=0.2)
        self.run_task(TASK)
        result = self.run_tool('ping', code=6)
        self.assertIn('renews', result.stderr)
        status = self.run_tool('status').stdout
        self.assertIn('$0.30', status)
        self.assertIn('1 with unknown cost', status)
        self.assertEqual(len(self.log.read_text().splitlines()), 6)

    def test_cycle_day_31_clamps_to_february_and_returns_to_31(self):
        wrapper = load_wrapper()
        self.assertEqual(wrapper.cycle_dates(date(2025, 2, 27), 31),
                         (date(2025, 1, 31), date(2025, 2, 28)))
        self.assertEqual(wrapper.cycle_dates(date(2025, 2, 28), 31),
                         (date(2025, 2, 28), date(2025, 3, 31)))
        self.assertEqual(wrapper.cycle_dates(date(2024, 2, 29), 31),
                         (date(2024, 2, 29), date(2024, 3, 31)))

    def test_status_ping_and_symlink(self):
        self.configure()
        link = self.base / 'claude-api-run'
        link.symlink_to(SCRIPT)
        status = self.run_tool('status', script=link).stdout
        self.assertIn('READY', status)
        self.assertIn(str(ROOT / '.venv/bin/python'), status)
        self.assertNotIn(KEY, status)
        self.assertNotIn('item with spaces', status)
        result = self.run_tool('ping', script=link)
        self.assertIn('claude-haiku-5-5 (readonly)', result.stderr)
        rec = self.record()
        self.assertEqual(rec['request']['task'], 'Reply with exactly: OK')
        self.assertFalse(Path(rec['cwd']).exists())
        self.assertEqual(json.loads(self.log.read_text())['mode'], 'readonly')

    def test_worktree_subfolder_and_name_errors(self):
        self.configure()
        self.assertIn('not a git repository', self.run_task('--worktree', 'topic', TASK, code=1).stderr)
        self.git('init')
        self.git('config', 'user.name', 'Test Author')
        self.git('config', 'user.email', 'test@example.invalid')
        subdir = self.ws / 'package'
        subdir.mkdir()
        tracked = subdir / 'example.py'
        tracked.write_text('committed = True\n')
        self.git('add', '.')
        self.git('commit', '-m', 'Initial fixture')
        tracked.write_text('uncommitted = True\n')
        result = self.run_tool('run', '--workspace', str(subdir), '--worktree', 'topic', TASK)
        worktree = self.state / 'worktrees/project-topic'
        self.assertIn('claude-api-run/topic', result.stderr)
        self.assertIn('uncommitted changes are not included', result.stderr)
        self.assertEqual(self.record()['cwd'], str(worktree / 'package'))
        self.assertEqual((worktree / 'package/example.py').read_text(), 'committed = True\n')
        self.assertIn('already exists', self.run_task('--worktree', 'topic', TASK, code=1).stderr)
        self.assertIn('invalid worktree name', self.run_task('--worktree', '../topic', TASK, code=1).stderr)
        self.run_task('--worktree', TASK)
        self.assertTrue(Path(self.record()['cwd']).is_dir())

    def test_models_pagination_and_http_failure(self):
        wrapper = load_wrapper()
        pages = [
            io.StringIO('{"data":[{"id":"first"}],"last_id":"first","has_more":true}'),
            io.StringIO('{"data":[{"id":"second"}],"has_more":false}'),
        ]
        self.configure()
        with patch.object(wrapper, 'CONFIG_DIR', self.cfg), patch.dict(os.environ, self.env), \
                patch.object(wrapper.urllib.request, 'urlopen', side_effect=pages) as open_url, \
                patch('sys.stdout', new_callable=io.StringIO) as stdout:
            self.assertEqual(wrapper.main(['models']), 0)
        self.assertEqual(stdout.getvalue().splitlines(), ['first', 'second'])
        first, second = [call.args[0] for call in open_url.call_args_list]
        self.assertEqual(first.full_url, 'https://api.anthropic.com/v1/models')
        self.assertEqual(second.full_url, first.full_url + '?after_id=first')
        self.assertEqual(first.get_header('X-api-key'), KEY)
        self.assertEqual(first.get_header('Anthropic-version'), '2023-06-01')
        error = wrapper.urllib.error.HTTPError(first.full_url, 401, KEY, {}, io.BytesIO())
        with patch.object(wrapper, 'CONFIG_DIR', self.cfg), patch.dict(os.environ, self.env), \
                patch.object(wrapper.urllib.request, 'urlopen', side_effect=error), \
                patch('sys.stderr', new_callable=io.StringIO) as stderr:
            self.assertEqual(wrapper.main(['models']), 1)
        self.assertIn('HTTP 401', stderr.getvalue())
        self.assertNotIn(KEY, stderr.getvalue())
        self.assert_key_removed()


if __name__ == '__main__':
    unittest.main()
