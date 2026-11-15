"""Device-free checks for quarantine-independent diagnostics and scoped recovery."""
import json
import importlib.util
import os
import subprocess
from pathlib import Path
import socket
import tempfile
import time
import unittest
from unittest.mock import patch

import campaign_recovery as recovery
import campaign_worker
from campaign_common import read, save


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.queue = self.base / 'queue'
        self.task = self.queue / 'experiments/demo/tasks/000_round_01_TEST'
        self.run = self.base / 'run'
        self.attempt = self.run / 'attempt'
        self.attempt.mkdir(parents=True)
        self.lease = self.base / 'device.lock'
        self.reservation = dict(id='new', token='test-new-owner', host=socket.gethostname(),
                                deadline=time.time() + 1200, monotonic_deadline=time.monotonic() + 1200,
                                cleanup_seconds=60)
        save(self.queue / 'reservations/old/reservation.json', dict(self.reservation, id='old', token='test-old-owner'))
        save(self.run / 'definition.json', dict(environment=dict(lease=str(self.lease)),
              variants=[dict(id='TEST', settings={})]))
        save(self.task / 'claim.json', dict(run=str(self.run), attempt=str(self.attempt),
              reservation='old', session=dict(variant='TEST')))
        save(self.attempt / 'status.json', dict(status='unsafe', safe=False))
        self.marker = Path(str(self.lease) + '.bench-unsafe.json')
        save(self.marker, dict(attempt=str(self.attempt)))
        self.local = self.base / 'local'
        self.local.mkdir()

    def tearDown(self):
        self.temp.cleanup()

    def action(self, valid=True):
        source = self.base / ('source_' + str(valid))
        source.mkdir()
        receipt = dict(status='passed', safe=valid, device_quiescent=True,
                       original_ownership_retired=True, evidence=['fixture only'])
        (source / 'recover.py').write_text(
            'import json,sys\nfrom pathlib import Path\n'
            'r=json.loads(Path(sys.argv[1]).read_text())\n'
            f'v={receipt!r}\n'
            'v["attempt"]=r["attempt"]\n'
            'Path(r["output"]).write_text(json.dumps(v))\n')
        return recovery.enqueue_recovery(self.queue, self.task, source, ['recover.py'], timeout=10)

    def test_inspection_runs_with_quarantine_and_preserves_it(self):
        root = recovery.enqueue_inspection(self.queue, self.task)
        self.assertEqual(root, recovery.enqueue_inspection(self.queue, self.task))
        with patch('campaign_recovery.inspect', return_value={'status': 'passed', 'scope': 'read only'}):
            self.assertTrue(recovery.execute(self.queue, root, self.reservation, self.local))
        self.assertTrue(self.marker.exists())
        self.assertFalse(read(self.attempt / 'status.json')['safe'])

    def test_live_previous_processes_prevent_recovery(self):
        root = self.action()
        with patch('campaign_recovery.owned', return_value={123: {'pid': 123}}):
            self.assertFalse(recovery.execute(self.queue, root, self.reservation, self.local))
        self.assertEqual(read(root / 'state.json')['status'], 'queued')
        self.assertTrue(self.marker.exists())

    def test_control_worker_is_not_a_failed_task_but_unknown_process_is(self):
        root = self.action()
        plan = read(root / 'plan.json')
        plan['context']['reservation']['local'] = '/tmp/booking'
        process = {123: {'pid': 123}}

        def data(path):
            if path.name == 'environ':
                return b'COYOTE_BENCH_OWNER=test-old-owner\0'
            return b'python\0/path/campaign_worker.py\0_run\0--local\0/tmp/booking\0'

        with patch('campaign_recovery.owned', return_value=process), \
                patch.object(Path, 'read_bytes', data):
            self.assertEqual(recovery.original_task_processes(plan), {})
        with patch('campaign_recovery.owned', return_value=process), \
                patch.object(Path, 'read_bytes', return_value=b'unknown\0'):
            self.assertEqual(recovery.original_task_processes(plan), process)

    def test_task_marker_survives_control_like_command(self):
        root = self.action()
        plan = read(root / 'plan.json')
        process = {123: {'pid': 123}}
        with patch('campaign_recovery.owned', return_value=process), \
                patch.object(Path, 'read_bytes', return_value=('COYOTE_BENCH_TASK=' + str(self.task)).encode()):
            self.assertEqual(recovery.original_task_processes(plan), process)

    def test_inspection_poll_cannot_launch_recovery(self):
        root = self.action()
        self.assertFalse(recovery.execute(self.queue, root, self.reservation, self.local, allow_recovery=False))
        self.assertEqual(read(root / 'state.json')['status'], 'queued')

    def test_recovery_releases_only_matching_scope_and_preserves_failure(self):
        root = self.action()
        with patch('campaign_recovery.owned', return_value={}):
            self.assertTrue(recovery.execute(self.queue, root, self.reservation, self.local))
        self.assertFalse(self.marker.exists())
        self.assertEqual(read(self.attempt / 'status.json')['status'], 'unsafe')
        self.assertTrue(read(self.attempt / 'recovery_receipt.json')['safe'])

    def test_recovery_submission_is_idempotent(self):
        root = self.action()
        repeated = recovery.enqueue_recovery(self.queue, self.task, self.base / 'source_True', ['recover.py'], timeout=10)
        self.assertEqual(root, repeated)

    def test_invalid_receipt_cannot_release(self):
        root = self.action(valid=False)
        with patch('campaign_recovery.owned', return_value={}):
            recovery.execute(self.queue, root, self.reservation, self.local)
        self.assertEqual(read(root / 'state.json')['status'], 'failed')
        self.assertTrue(self.marker.exists())

    def test_other_attempt_ownership_blocks(self):
        root = self.action()
        save(self.marker, dict(attempt='/different/attempt'))
        with patch('campaign_recovery.owned', return_value={}):
            with self.assertRaisesRegex(ValueError, 'another attempt'):
                recovery.execute(self.queue, root, self.reservation, self.local)
        self.assertTrue(self.marker.exists())

    def test_plan_and_source_changes_block_execution(self):
        root = self.action()
        (root / 'source/recover.py').write_text('raise RuntimeError("changed")')
        with patch('campaign_recovery.owned', return_value={}):
            with self.assertRaisesRegex(ValueError, 'source changed'):
                recovery.execute(self.queue, root, self.reservation, self.local)
        save(root / 'plan.json', {'changed': True})
        with self.assertRaisesRegex(ValueError, 'plan changed'):
            recovery.runnable(root, self.reservation)

    def test_cleanup_window_blocks_new_actions(self):
        root = self.action()
        self.reservation['monotonic_deadline'] = time.monotonic() + 65
        self.assertFalse(recovery.runnable(root, self.reservation))

    def test_bootstrap_retains_existing_deadline_and_quarantine(self):
        old = self.base / 'previous_worker'
        old.mkdir()
        save(self.queue / 'config.json', {'benchmark_host': socket.gethostname()})
        save(self.base / 'current.json', {'local': str(old)})
        save(old / 'reservation.json', self.reservation)
        save(old / 'terminal.json', {'status': 'deadline', 'forced': True})
        with patch('campaign_worker.local_base', return_value=self.base), \
                patch('campaign_worker.alive', return_value=False), \
                patch('campaign_worker.start') as start:
            campaign_worker.recover(self.queue)
        self.assertLessEqual(start.call_args.args[1], 1200)
        self.assertGreater(start.call_args.args[1], 1100)
        self.assertEqual(start.call_args.kwargs, {})
        self.assertTrue(self.marker.exists())

    def test_bootstrap_refuses_missing_or_expired_booking(self):
        save(self.queue / 'config.json', {'benchmark_host': socket.gethostname()})
        with patch('campaign_worker.local_base', return_value=self.base):
            with self.assertRaisesRegex(RuntimeError, 'No existing booking'):
                campaign_worker.recover(self.queue)
        old = self.base / 'old'
        old.mkdir()
        save(self.base / 'current.json', {'local': str(old)})
        save(old / 'reservation.json', dict(self.reservation, deadline=time.time() - 1))
        save(old / 'terminal.json', {'status': 'deadline'})
        with patch('campaign_worker.local_base', return_value=self.base), \
                patch('campaign_worker.alive', return_value=False):
            with self.assertRaisesRegex(RuntimeError, 'insufficient time'):
                campaign_worker.recover(self.queue)

    def test_unsafe_task_keeps_worker_control_loop_alive(self):
        save(self.local / 'reservation.json', dict(self.reservation, shared=str(self.base / 'shared')))
        save(self.queue / 'config.json', {})
        calls = []
        def control(*args):
            calls.append('poll')
            if len(calls) == 2:
                (self.local / 'STOP').touch()
                return True
            return False
        with patch('campaign_recovery.poll', side_effect=control), \
                patch('campaign_worker.next_task', return_value=self.task), \
                patch('campaign_worker.execute_task', return_value=False):
            campaign_worker.run(self.queue, self.local)
        self.assertEqual(len(calls), 2)
        self.assertTrue(list((self.queue / 'recovery_tasks').glob('*/plan.json')))


class PristineStateTests(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).parent / 'adapters/opt17_recovery/recover.py'
        spec = importlib.util.spec_from_file_location('preopen_recovery', path)
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)
        self.samples = []
        for tick in (100, 200, 300):
            row = [0] * 64
            row[4] = 0x4342595400070011
            row[5] = tick
            row[12], row[13], row[15] = 7500000000, 250, 4
            self.samples.append(row)

    def test_pristine_state_is_accepted(self):
        self.module.pristine(self.samples)

    def test_busy_armed_configured_or_transfer_state_rejected(self):
        for register in [0, 1, 2, 6, 7, 9, 14, 16, 24, 38, 48, 50, 53, 61, 63]:
            with self.subTest(register=register):
                changed = [list(row) for row in self.samples]
                changed[1][register] = 1
                with self.assertRaises(RuntimeError):
                    self.module.pristine(changed)

    def test_wrong_image_or_stopped_clock_rejected(self):
        self.samples[1][4] = 0x434259540007000C
        with self.assertRaises(RuntimeError):
            self.module.pristine(self.samples)
        self.samples[1][4] = 0x4342595400070011
        self.samples[1][5] = self.samples[0][5]
        with self.assertRaises(RuntimeError):
            self.module.pristine(self.samples)

    def test_permission_denial_uses_checked_read_only_privileged_inspection(self):
        receipt = dict(status='passed', scope='read_only_proc', uid=os.getuid(), pids=[123])
        result = subprocess.CompletedProcess([], 0, 'COYOTE_PROCESS_INSPECTION=' + json.dumps(receipt), '')
        with patch.object(self.module, 'inspect_processes', side_effect=PermissionError('non-dumpable')), \
                patch.object(self.module, 'inspector_command', return_value=['sudo', '-n', '/usr/local/sbin/coyote-bench-process-inspect', 'old']), \
                patch.object(self.module.subprocess, 'run', return_value=result) as run:
            self.assertEqual(self.module.checked_process_inspection('/tmp/request.json', 'old'), [123])
        command = run.call_args.args[0]
        self.assertEqual(command[0], '/usr/bin/script')
        self.assertIn('/usr/local/sbin/coyote-bench-process-inspect', command[4])
        self.assertNotIn('main(', command[4])

    def test_missing_installed_helper_blocks(self):
        with patch.object(self.module.Path, 'exists', return_value=False):
            with self.assertRaisesRegex(RuntimeError, 'bench install-inspector'):
                self.module.inspector_command('old')

    def test_helper_identity_change_blocks(self):
        from types import SimpleNamespace
        metadata = SimpleNamespace(st_uid=0, st_mode=0o100755)
        with patch.object(self.module.Path, 'exists', return_value=True), \
                patch.object(self.module.Path, 'lstat', return_value=metadata), \
                patch.object(self.module, 'digest', side_effect=['installed', 'expected']):
            with self.assertRaisesRegex(RuntimeError, 'identity differs'):
                self.module.inspector_command('old')

    def test_nonroot_or_writable_helper_blocks(self):
        from types import SimpleNamespace
        for uid, mode in [(1000, 0o100755), (0, 0o100777), (0, 0o120755)]:
            metadata = SimpleNamespace(st_uid=uid, st_mode=mode)
            with patch.object(self.module.Path, 'exists', return_value=True), \
                    patch.object(self.module.Path, 'lstat', return_value=metadata):
                with self.assertRaisesRegex(RuntimeError, 'root-owned'):
                    self.module.inspector_command('old')

    def test_real_ownership_failure_is_not_bypassed(self):
        with patch.object(self.module, 'inspect_processes', side_effect=RuntimeError('original owner alive')), \
                patch.object(self.module.subprocess, 'run') as run:
            with self.assertRaisesRegex(RuntimeError, 'original owner alive'):
                self.module.checked_process_inspection('/tmp/request.json', 'old')
        run.assert_not_called()

    def test_privileged_failure_cannot_be_reported_as_clean(self):
        with patch.object(self.module, 'inspect_processes', side_effect=PermissionError()), \
                patch.object(self.module, 'inspector_command', return_value=['sudo', '-n', 'helper', 'old']), \
                patch.object(self.module.subprocess, 'run', side_effect=subprocess.CalledProcessError(1, ['sudo'])):
            with self.assertRaises(subprocess.CalledProcessError):
                self.module.checked_process_inspection('/tmp/request.json', 'old')


if __name__ == '__main__':
    unittest.main()
