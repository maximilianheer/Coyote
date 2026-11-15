"""Device-free end-to-end, interruption, provenance and exclusion tests."""

import copy
import fcntl
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import yaml

import benchctl
from bench_common import deliver, lock, notify, read, sha, verify
from runner import alive

HERE = Path(__file__).resolve().parent


class Experiments(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='benchctl-test-')
        self.base = Path(self.temporary.name)
        self.spec = yaml.safe_load((HERE / 'examples/simulated.yaml').read_text())
        self.spec['adapter']['root'] = str(HERE / 'examples/simulated')
        self.spec['inputs'][0]['path'] = str(HERE / 'examples/simulated/input.txt')
        self.spec['environment']['require']['host'] = socket.gethostname()
        self.spec['environment']['lease'] = str(self.base / 'device.lock')
        self.spec['protocol'].update(rounds=1, repetitions=3, warmups=1)
        self.spec['report']['recipes'] = []
        self.processes = []

    def tearDown(self):
        # Test-only cleanup if an assertion fails while an intentional unsafe
        # guardian is holding the synthetic lease. No hardware is addressed.
        for path in self.base.glob('runs/*/sessions/*/attempt_*/identity.json'):
            record = read(path)
            if alive(record):
                os.kill(record['pid'], signal.SIGTERM)
        for process in self.processes:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=10)
        for pid, child in list(benchctl.LIVE_GUARDIANS.items()):
            child.wait(timeout=10)
            del benchctl.LIVE_GUARDIANS[pid]
        self.temporary.cleanup()

    def prepare(self):
        path = self.base / 'spec.yaml'
        path.write_text(yaml.safe_dump(self.spec))
        return benchctl.prepare(path, self.base / 'runs')

    def launch(self, run, command='run'):
        log = (self.base / f'controller_{len(self.processes)}.log').open('w')
        process = subprocess.Popen([sys.executable, str(HERE / 'benchctl.py'), command, str(run)],
                                   stdout=log, stderr=subprocess.STDOUT)
        log.close()
        self.processes.append(process)
        return process

    def wait_for(self, predicate, timeout=30):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            value = predicate()
            if value:
                return value
            time.sleep(0.1)
        self.fail('Timed out waiting for simulated state')

    def test_complete_repeat_derive_and_report_revision(self):
        self.spec['protocol']['rounds'] = 2
        run = self.prepare()
        self.assertEqual(self.launch(run).wait(timeout=45), 0)
        state = read(run / 'state.json')
        self.assertEqual(state['status'], 'complete')
        report = Path(state['report'])
        self.assertEqual(read(report / 'data/review.json')['accepted_trials'], 12)
        self.assertEqual(read(report / 'data/speedups.json')[0]['ratio'], 2)
        expected = 1000 + Path(self.spec['inputs'][0]['path']).stat().st_size * 10 + 1
        statistics = read(report / 'data/statistics.json')
        candidate = next(row for row in statistics if row['variant'] == 'candidate'
                         and row['round'] == 'pooled')
        self.assertEqual(candidate['median'], expected)
        self.assertEqual(candidate['count'], 6)
        self.assertTrue((report / 'figures/01_latency.svg').exists())
        original_hash = sha(report / 'report.pdf')
        repeat = benchctl.repeat(run, self.base / 'runs')
        self.assertEqual(read(run / 'definition.json'), read(repeat / 'definition.json'))
        benchctl.run_campaign(repeat)
        first = read(report / 'data/trials.json')
        second_report = Path(read(repeat / 'state.json')['report'])
        second = read(second_report / 'data/trials.json')
        self.assertNotEqual(first[0]['trial_id'], second[0]['trial_id'])
        self.assertEqual(first[0]['metrics'], second[0]['metrics'])
        with patch('benchctl.launch', side_effect=AssertionError('Report accessed hardware')):
            regenerated = benchctl.render(run)
        self.assertNotEqual(regenerated, report)
        self.assertEqual(sha(report / 'report.pdf'), original_hash)
        self.spec['revision'] = 'v2'
        self.spec['variants'][1]['settings']['scale'] = 0.5
        path = self.base / 'changed.yaml'
        path.write_text(yaml.safe_dump(self.spec))
        derived = benchctl.prepare(path, self.base / 'runs', run)
        self.assertEqual(read(derived / 'lineage.json')['operation'], 'derive')
        self.assertIn('0.5', (derived / 'definition.diff').read_text())

    def test_hash_and_environment_gates(self):
        local = self.base / 'input.bin'
        local.write_bytes(b'original')
        self.spec['inputs'][0]['path'] = str(local)
        run = self.prepare()
        local.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'Asset changed'):
            verify(run)
        local.write_bytes(b'original')
        (run / 'snapshot/adapter/adapter.py').write_text('modified')
        with self.assertRaisesRegex(ValueError, 'snapshot changed'):
            verify(run)
        self.spec['environment']['require']['host'] = 'wrong-host'
        wrong = self.prepare()
        with self.assertRaisesRegex(ValueError, 'Environment mismatch'):
            benchctl.run_campaign(wrong)

    def test_failed_session_stops_and_resume_keeps_completed_sessions(self):
        self.spec['variants'][1]['settings']['fail_once_stage'] = 'collect'
        run = self.prepare()
        with self.assertRaisesRegex(RuntimeError, 'Session stopped'):
            benchctl.run_campaign(run)
        state = read(run / 'state.json')
        self.assertEqual([s['status'] for s in state['sessions']], ['passed', 'failed'])
        accepted = run / state['sessions'][0]['attempts'][0]
        digest = sha(accepted / 'evidence.json')
        with self.assertRaisesRegex(ValueError, 'explicit resume'):
            benchctl.run_campaign(run)
        benchctl.run_campaign(run, resume=True)
        state = read(run / 'state.json')
        self.assertEqual(len(state['sessions'][1]['attempts']), 2)
        self.assertEqual(sha(accepted / 'evidence.json'), digest)
        failed = run / state['sessions'][1]['attempts'][0]
        self.assertFalse(read(failed / 'status.json')['eligible'])
        self.assertEqual(read(Path(state['report']) / 'data/review.json')['accepted_trials'], 6)

    def test_controller_kill_reconciles_live_session(self):
        self.spec['variants'] = self.spec['variants'][:1]
        self.spec['report'].pop('baseline')
        self.spec['variants'][0]['settings']['stage_delay'] = 0.25
        run = self.prepare()
        controller = self.launch(run)
        def active():
            paths = list(run.glob('sessions/*/attempt_01/identity.json'))
            return paths[0] if paths else None
        identity_path = self.wait_for(active)
        command = Path(f'/proc/{controller.pid}/cmdline').read_bytes()
        self.assertIn(str(run / 'snapshot/engine/benchctl.py').encode(), command)
        controller.kill()
        controller.wait(timeout=5)
        self.assertTrue(alive(read(identity_path)))
        benchctl.run_campaign(run, resume=True)
        session = read(run / 'state.json')['sessions'][0]
        self.assertEqual(session['status'], 'passed')
        self.assertEqual(len(session['attempts']), 1)

    def test_unsafe_cleanup_retains_lease(self):
        self.spec['variants'] = self.spec['variants'][:1]
        self.spec['report'].pop('baseline')
        self.spec['variants'][0]['settings']['unsafe_once'] = True
        run = self.prepare()
        with self.assertRaisesRegex(RuntimeError, 'Session stopped'):
            benchctl.run_campaign(run)
        attempt = run / read(run / 'state.json')['sessions'][0]['attempts'][0]
        self.assertTrue(alive(read(attempt / 'identity.json')))
        with self.assertRaises(BlockingIOError):
            with lock(self.spec['environment']['lease']):
                pass
        # Each new attempt also intentionally fails its first cleanup, so this
        # resume safely releases the old session and stops at the new unsafe one.
        with self.assertRaisesRegex(RuntimeError, 'Session stopped'):
            benchctl.run_campaign(run, resume=True)
        self.assertTrue(read(attempt / 'status.json')['safe'])

    def test_device_lease_and_accepted_evidence_guard(self):
        run = self.prepare()
        with lock(self.spec['environment']['lease']):
            with self.assertRaisesRegex(RuntimeError, 'Session stopped'):
                benchctl.run_campaign(run)
        benchctl.run_campaign(run, resume=True)
        state = read(run / 'state.json')
        attempt = run / state['sessions'][0]['attempts'][0]
        # The initial lease failure has no accepted evidence; inspect the last.
        attempt = run / state['sessions'][0]['attempts'][-1]
        trials = next(attempt.glob('*_collect/trials.jsonl'))
        trials.write_text(trials.read_text() + '{}\n')
        with self.assertRaisesRegex(ValueError, 'evidence changed'):
            benchctl.render(run)

    def test_notifications_retry_without_dispatch(self):
        self.spec['notifications'] = True
        run = self.prepare()
        notify(run, 'test', 'Simulated notification')
        with patch('bench_common.subprocess.run', side_effect=OSError('offline')):
            deliver(run)
        record = read(next((run / 'notifications').glob('*.json')))
        self.assertFalse(record['delivered'])
        self.assertEqual(record['tries'], 1)
        self.assertEqual(read(run / 'state.json')['status'], 'prepared')
        with lock(run / 'notifications.lock'):
            deliver(run)
        self.assertEqual(read(run / 'state.json')['status'], 'prepared')

    def test_unaccepted_build_rejected(self):
        manifest = self.base / 'builds.json'
        manifest.write_text(json.dumps({'candidate': {'verification': {'status': 'failed'}}}))
        self.spec['variants'][0]['image'] = {'manifest': str(manifest), 'job': 'candidate'}
        with self.assertRaisesRegex(ValueError, 'not accepted'):
            self.prepare()

    def test_admission_failure_prevents_collection(self):
        self.spec['variants'][0]['settings']['fail_once_stage'] = 'admit'
        run = self.prepare()
        with self.assertRaisesRegex(RuntimeError, 'Session stopped'):
            benchctl.run_campaign(run)
        self.assertFalse(list(run.glob('sessions/**/*_collect')))
        state = read(run / 'state.json')
        self.assertEqual(state['sessions'][1]['status'], 'pending')

    def test_stage_timeout_stops_owned_command(self):
        self.spec['protocol']['timeout_seconds'] = 1
        self.spec['variants'][0]['settings']['stage_delay'] = 2
        run = self.prepare()
        # Cleanup also times out: guardian must retain the simulated lease.
        with self.assertRaisesRegex(RuntimeError, 'Session stopped'):
            benchctl.run_campaign(run)
        state = read(run / 'state.json')
        attempt = run / state['sessions'][0]['attempts'][0]
        self.assertEqual(read(attempt / 'status.json')['status'], 'unsafe')
        self.assertFalse(list(attempt.glob('*_collect')))


if __name__ == '__main__':
    unittest.main()
