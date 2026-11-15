"""Renewal must respect both device ownership and the newly declared booking."""

from contextlib import ExitStack
from pathlib import Path
import socket
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

import campaign_worker as worker
from campaign_common import read, save


class RenewalTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='bench-renew-test-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.queue = self.root / 'queue'
        self.base = self.root / 'local'
        self.previous = self.base / 'old'
        self.previous.mkdir(parents=True)
        self.old = {
            'id': 'old',
            'token': 'test-old-owner',
            'deadline': time.time() + 600,
            'monotonic_deadline': time.monotonic() + 600,
            'cleanup_seconds': 900,
        }
        save(self.queue / 'config.json', {'benchmark_host': socket.gethostname()})
        save(self.previous / 'reservation.json', self.old)
        save(self.previous / 'supervisor.json', {'pid': 123, 'start': 'old'})
        self.clean_terminal()
        save(self.base / 'current.json', {'local': str(self.previous)})
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(worker, 'local_base', return_value=self.base))
        self.alive = stack.enter_context(patch.object(worker, 'alive', return_value=False))
        self.owned = stack.enter_context(patch.object(worker, 'owned', return_value={}))
        stack.enter_context(patch.object(worker, 'identity', return_value={'pid': 456, 'start': 'new'}))
        self.launch = stack.enter_context(patch.object(worker.subprocess, 'Popen', return_value=Mock(pid=456)))

    def clean_terminal(self):
        save(self.previous / 'terminal.json', {'status': 'exited', 'forced': False, 'returncode': 0})

    def claim(self, safe=None):
        task = self.queue / 'experiments/example/tasks/old-task'
        run = self.root / 'run'
        self.lease = self.root / 'board.lock'
        save(run / 'definition.json', {'environment': {'lease': str(self.lease)}, 'variants': []})
        save(task / 'claim.json', {'reservation': 'old', 'run': str(run)})
        if safe is not None:
            save(task / 'result.json', {'status': 'failed', 'safe': safe})
        return task

    def test_new_deadline_and_identity_preserve_previous_evidence(self):
        before = time.time()
        local = worker.renew(self.queue, 18000)
        new = read(local / 'reservation.json')
        self.assertNotEqual(local, self.previous)
        self.assertEqual(read(self.previous / 'reservation.json'), self.old)
        self.assertEqual(new['renews_reservation'], 'old')
        self.assertNotIn('resumes_reservation', new)
        self.assertGreaterEqual(new['deadline'], before + 18000)
        self.assertLessEqual(new['deadline'], time.time() + 18000)
        self.assertEqual(new['deadline'] - new['booking_declared_at'], 18000)
        self.launch.assert_called_once()

    def test_waits_for_clean_exit_before_launch(self):
        (self.previous / 'terminal.json').unlink()
        self.alive.side_effect = [True, True, False]

        def finish_cleanup(_seconds):
            self.launch.assert_not_called()
            self.assertTrue((self.previous / 'STOP').exists())
            self.clean_terminal()

        with patch.object(worker.time, 'sleep', side_effect=finish_cleanup):
            worker.renew(self.queue, 3600)
        self.launch.assert_called_once()

    def test_cleanup_does_not_extend_declared_booking(self):
        self.alive.side_effect = [True, True, False]
        clock = {'wall': 10000.0, 'mono': 20000.0}

        def cleanup_delay(_seconds):
            clock['wall'] += 120
            clock['mono'] += 120

        with patch.object(worker.time, 'time', side_effect=lambda: clock['wall']), \
                patch.object(worker.time, 'monotonic', side_effect=lambda: clock['mono']), \
                patch.object(worker.time, 'sleep', side_effect=cleanup_delay):
            local = worker.renew(self.queue, 3600)
        new = read(local / 'reservation.json')
        self.assertEqual(new['deadline'], 13600)
        self.assertEqual(new['monotonic_deadline'], 23600)
        self.assertEqual(new['deadline'] - new['started_at'], 3480)

    def test_start_still_resumes_original_deadline(self):
        local = worker.start(self.queue, 18000)
        new = read(local / 'reservation.json')
        self.assertEqual(new['resumes_reservation'], 'old')
        self.assertLessEqual(new['deadline'], self.old['deadline'])
        self.assertNotIn('renews_reservation', new)

    def test_start_does_not_stop_live_worker(self):
        self.alive.return_value = True
        with patch.object(worker, 'print_status'):
            self.assertEqual(worker.start(self.queue, 18000), self.previous)
        self.assertFalse((self.previous / 'STOP').exists())
        self.launch.assert_not_called()

    def test_forced_or_missing_termination_blocks_and_notifies(self):
        for terminal in [{}, {'status': 'deadline', 'forced': True},
                         {'status': 'exited', 'forced': False, 'returncode': 1}]:
            with self.subTest(terminal=terminal):
                save(self.previous / 'terminal.json', terminal)
                with self.assertRaisesRegex(RuntimeError, 'clean termination'):
                    worker.renew(self.queue, 3600)
        self.launch.assert_not_called()
        notices = [read(path) for path in (self.queue / 'notifications').glob('*.json')]
        self.assertEqual(len(notices), 3)
        self.assertTrue(all(item['message'].startswith('[BENCHMARK AGENT] ACTION REQUIRED:') for item in notices))

    def test_unresolved_task_blocks_even_after_old_deadline(self):
        self.old['deadline'] = time.time() - 10
        save(self.previous / 'reservation.json', self.old)
        task = self.claim()
        for result in [None, {'status': 'failed', 'safe': False}]:
            if result:
                save(task / 'result.json', result)
            with self.assertRaisesRegex(RuntimeError, 'unresolved device task'):
                worker.renew(self.queue, 3600)
        self.launch.assert_not_called()

    def test_safe_failure_can_renew_but_quarantine_cannot(self):
        self.claim(safe=True)
        marker = Path(str(self.lease) + '.bench-unsafe.json')
        save(marker, {'reason': 'unresolved hardware'})
        with self.assertRaisesRegex(RuntimeError, 'quarantined'):
            worker.renew(self.queue, 3600)
        self.assertTrue(marker.exists())
        self.launch.assert_not_called()
        # Test fixture clearance represents an independent device reconciliation.
        marker.unlink()
        worker.renew(self.queue, 3600)
        self.launch.assert_called_once()

    def test_surviving_owned_process_blocks(self):
        self.owned.return_value = {789: {'start': 'survivor'}}
        with self.assertRaisesRegex(RuntimeError, 'owned processes'):
            worker.renew(self.queue, 3600)
        self.launch.assert_not_called()

    def test_wrong_host_and_excess_duration_do_not_stop_worker(self):
        with patch.object(worker.socket, 'gethostname', return_value='other-host'):
            with self.assertRaisesRegex(RuntimeError, 'booked benchmark host'):
                worker.renew(self.queue, 3600)
        for seconds in [0, -1, 18001, float('nan')]:
            with self.assertRaises(ValueError):
                worker.renew(self.queue, seconds)
        self.assertFalse((self.previous / 'STOP').exists())
        self.launch.assert_not_called()

    def test_booking_with_no_useful_time_does_not_launch(self):
        with self.assertRaisesRegex(RuntimeError, 'insufficient time'):
            worker.renew(self.queue, 60)
        self.launch.assert_not_called()

    def test_renew_without_previous_worker_starts_booking(self):
        (self.base / 'current.json').unlink()
        local = worker.renew(self.queue, 3600)
        self.assertNotIn('renews_reservation', read(local / 'reservation.json'))
        self.launch.assert_called_once()

    def test_explicit_recovery_booking_preserves_unsafe_predecessor(self):
        task = self.claim(safe=False)
        attempt = self.root / 'failed-attempt'
        claim = read(task / 'claim.json')
        claim['attempt'] = str(attempt)
        save(task / 'claim.json', claim)
        marker = Path(str(self.lease) + '.bench-unsafe.json')
        save(marker, {'reason': 'unresolved DMA'})
        save(self.previous / 'terminal.json', {'status': 'deadline', 'forced': True})
        before = time.time()

        local = worker.recover(self.queue, 7200)
        spec = read(local / 'reservation.json')

        self.assertGreaterEqual(spec['deadline'], before + 7200)
        self.assertLessEqual(spec['deadline'], time.time() + 7200)
        self.assertEqual(spec['recovery_predecessors'], ['old'])
        self.assertTrue((local / 'CONTROL_ONLY.json').exists())
        self.assertFalse(worker.control_reconciled(self.queue, spec))
        self.assertTrue(marker.exists())
        self.assertFalse(read(task / 'result.json')['safe'])
        self.assertEqual(read(self.previous / 'reservation.json'), self.old)
        self.launch.assert_called_once()

    def test_recovery_without_declaration_cannot_extend_expired_booking(self):
        self.old['deadline'] = time.time() - 1
        save(self.previous / 'reservation.json', self.old)
        with self.assertRaisesRegex(RuntimeError, 'insufficient time'):
            worker.recover(self.queue)
        self.launch.assert_not_called()

    def test_recovery_booking_rejects_other_worker_or_modified_deadline(self):
        path = self.previous / 'recovery_bookings' / 'declared.json'
        now = time.time()
        mono = time.monotonic()
        booking = dict(previous=str(self.previous), host=socket.gethostname(), duration=7200,
                       declared_at=now, declared_monotonic=mono,
                       deadline=now + 7201, monotonic_deadline=mono + 7200)
        save(path, booking)
        with self.assertRaisesRegex(ValueError, 'Invalid'):
            worker.recovery_booking(self.previous, path)
        with self.assertRaisesRegex(ValueError, 'different worker'):
            worker.recovery_booking(self.root / 'other', path)


if __name__ == '__main__':
    unittest.main()
