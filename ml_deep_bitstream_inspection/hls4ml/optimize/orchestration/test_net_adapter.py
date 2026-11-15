"""Regression coverage for detached NET programming and notifications."""

import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from campaign_common import event, read
from bench_common import notify
import buildctl
from bench_report import collection_file

ADAPTER_PATH = Path(__file__).parent / 'adapters/net/adapter.py'
spec = importlib.util.spec_from_file_location('net_adapter', ADAPTER_PATH)
adapter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(adapter)


class NetAdapterTests(unittest.TestCase):
    def test_report_uses_declared_collection_and_preserves_raw_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            attempt = Path(directory)
            raw = attempt / 'native_collect'
            raw.mkdir()
            (raw / 'trials.jsonl').write_text('raw evidence must remain untouched\n')
            normalized = attempt / '03_collect'
            normalized.mkdir()
            (normalized / 'request.json').write_text('{"stage": "collect"}')
            expected = normalized / 'trials.jsonl'
            expected.write_text('normalized trials\n')
            self.assertEqual(collection_file(attempt), expected)
            duplicate = attempt / '04_collect'
            duplicate.mkdir()
            (duplicate / 'request.json').write_text('{"stage": "collect"}')
            with self.assertRaisesRegex(ValueError, 'exactly one collection stage'):
                collection_file(attempt)

    def test_build_review_prompt_handles_large_source_manifests(self):
        root = Path('/tmp/synthetic-large-manifest')
        job = dict(id='candidate', repairs=0, invariants={'large': 'x' * 350000},
                   template_hashes={'large': 'y' * 350000})
        prompt = buildctl.agent_prompt(root, {}, job, 'terminal', root / 'review')
        self.assertLess(len(prompt.encode()), 16384)
        self.assertIn(str(root / 'monitor_state.json'), prompt)
        self.assertIn("jobs['candidate']", prompt)

    def test_detached_programming_has_terminal_and_propagates_failure(self):
        source = (
            'import os, sys; '
            'assert os.isatty(os.open("/dev/tty", os.O_RDONLY)); '
            'assert os.environ["COYOTE_BENCH_OWNER"] == "test-owner"; '
            'print("controlled terminal active", flush=True); '
            'sys.exit(7)'
        )
        result = subprocess.run(
            adapter.terminal_command([sys.executable, '-c', source]),
            stdin=subprocess.DEVNULL, capture_output=True, text=True,
            start_new_session=True, timeout=10,
            env=dict(os.environ, COYOTE_BENCH_OWNER='test-owner'),
        )
        self.assertEqual(result.returncode, 7, result.stdout + result.stderr)
        self.assertIn('controlled terminal active', result.stdout)

    def test_action_required_is_explicit_and_durable(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            event(root, 'blocked', 'Please reconcile the device', action_required=True, agent='benchmark')
            event(root, 'started', 'Session started')
            records = [read(path) for path in (root / 'notifications').glob('*.json')]
            self.assertEqual(sum(r['message'].startswith('[BENCHMARK AGENT] ACTION REQUIRED:') for r in records), 1)
            notify(root, 'unsafe', 'Device recovery needed', action_required=True)
            records = [read(path) for path in (root / 'notifications').glob('*.json')]
            self.assertTrue(next(r for r in records if r['key'] == 'unsafe')['action_required'])
            state = {'notifications': {}}
            buildctl.event(root, state, 'review-blocked', 'Review needs intervention',
                           action_required=True)
            self.assertTrue(state['notifications']['review-blocked']['message'].startswith('[BUILD AGENT] ACTION REQUIRED:'))


if __name__ == '__main__':
    unittest.main()
