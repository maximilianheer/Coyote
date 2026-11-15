"""Recovery must retain the booked control channel without relaxing device gates."""

from pathlib import Path
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

import campaign_resume
import campaign_watchdog
import campaign_worker as worker
from campaign_common import HERE, REPO, read, save, repository_root


class ControlRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='control-recovery-test-')
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.queue = self.base / 'queue'
        self.local = self.base / 'booking'
        self.local.mkdir()

    def test_frozen_engine_keeps_real_repository_workspace(self):
        engine = REPO / 'hls4ml/optimize/runs/experiment_queue/reservations/example/engine'
        self.assertEqual(repository_root(engine), REPO)

    def test_task_timeout_does_not_stop_booking_or_kill_guardian(self):
        task = self.queue / 'experiments/demo/tasks/001_test'
        attempt = self.base / 'attempt'
        save(task / 'claim.json', dict(run=str(self.base), attempt=str(attempt),
             session={'variant': 'test', 'round': 1}, max_seconds=1))
        save(attempt / 'status.json', {'status': 'running', 'stage': 'collect'})
        child = Mock()
        child.poll.return_value = None
        with patch.object(worker, 'spawn_record', return_value=child), \
                patch.object(worker.time, 'monotonic', side_effect=[0, 2]):
            self.assertFalse(worker.execute_task(task, self.local))
        self.assertTrue((task / 'STOP').exists())
        self.assertFalse((self.local / 'STOP').exists())
        self.assertFalse(read(task / 'result.json')['safe'])
        child.terminate.assert_not_called()
        child.kill.assert_not_called()

    def test_control_only_waits_for_matching_receipt(self):
        task = self.queue / 'experiments/demo/tasks/test'
        attempt = self.base / 'attempt'
        save(task / 'claim.json', dict(reservation='book', attempt=str(attempt)))
        save(task / 'result.json', dict(status='failed', safe=False))
        self.assertFalse(worker.control_reconciled(self.queue, {'id': 'book'}))
        receipt = dict(status='passed', safe=True, attempt='different', device_quiescent=True,
                       original_ownership_retired=True, evidence=['proof'])
        save(attempt / 'recovery_receipt.json', receipt)
        self.assertFalse(worker.control_reconciled(self.queue, {'id': 'book'}))
        receipt['attempt'] = str(attempt)
        save(attempt / 'recovery_receipt.json', receipt)
        self.assertTrue(worker.control_reconciled(self.queue, {'id': 'book'}))

    def test_recover_schedules_existing_shutdown_without_clearing_stop(self):
        import socket
        save(self.queue / 'config.json', {'benchmark_host': socket.gethostname()})
        save(self.base / 'current.json', {'local': str(self.local)})
        save(self.local / 'reservation.json', {'deadline': time.time() + 2000})
        save(self.local / 'supervisor.json', {'pid': 1})
        (self.local / 'STOP').touch()
        with patch.object(worker, 'local_base', return_value=self.base), \
                patch.object(worker, 'alive', return_value=True), \
                patch('campaign_resume.schedule', return_value='scheduled') as schedule:
            self.assertEqual(worker.recover(self.queue), 'scheduled')
            schedule.assert_called_once_with(self.queue, self.local)
        self.assertTrue((self.local / 'STOP').exists())

    def test_handoff_never_extends_either_clock(self):
        spec = dict(deadline=time.time() + 120, monotonic_deadline=time.monotonic() - 1)
        self.assertLess(campaign_resume.remaining(spec), 0)

    def test_worker_crash_restarts_control_but_keeps_agent_and_deadline(self):
        token = 'test-control-' + self.base.name
        marker = self.local / 'launches'
        child_script = self.local / 'worker.py'
        # The first controller leaves an agent-like child, then exits. The
        # replacement must not kill that child or grant itself more booking time.
        child_script.write_text(
            'from pathlib import Path\nimport subprocess,sys,time\n'
            f'p=Path({str(marker)!r})\n'
            'n=int(p.read_text()) if p.exists() else 0\np.write_text(str(n+1))\n'
            'if n == 0:\n'
            ' child=subprocess.Popen([sys.executable,"-c","import time; time.sleep(60)"],start_new_session=True)\n'
            f' Path({str(self.local / "agent_pid")!r}).write_text(str(child.pid))\n'
            ' raise SystemExit(7)\n'
            'time.sleep(60)\n')
        original = dict(token=token, deadline=time.time() + 40,
                        monotonic_deadline=time.monotonic() + 40, cleanup_seconds=1,
                        restart_control=True, max_control_restarts=3,
                        command=[sys.executable, str(child_script)])
        # Leave the production 30-second restart margin, then exercise an
        # explicit stop with a one-second fixture cleanup allowance.
        save(self.local / 'reservation.json', original)
        process = subprocess.Popen([sys.executable, str(HERE / 'campaign_watchdog.py'), str(self.local)])
        try:
            end = time.monotonic() + 8
            while not (self.local / 'control_restart.json').exists() and time.monotonic() < end:
                time.sleep(.1)
            self.assertTrue((self.local / 'control_restart.json').exists())
            self.assertFalse((self.local / 'STOP').exists())
            self.assertTrue((self.local / 'CONTROL_ONLY.json').exists())
            pid = int((self.local / 'agent_pid').read_text())
            self.assertIsNotNone(campaign_watchdog.identity(pid))
            self.assertEqual(read(self.local / 'reservation.json'), original)
            (self.local / 'STOP').touch()
            self.assertEqual(process.wait(timeout=6), 0)
            for _ in range(30):
                if not campaign_watchdog.owned(token, {}):
                    break
                time.sleep(.1)
            self.assertEqual(campaign_watchdog.owned(token, {}), {})
        finally:
            if process.poll() is None:
                (self.local / 'STOP').touch(exist_ok=True)
                process.wait(timeout=6)

    def test_detached_handoff_preserves_stop_and_deadline(self):
        import shutil
        root = self.base / 'handoff'
        modules = self.base / 'fake_control'
        root.mkdir()
        modules.mkdir()
        shutil.copy2(HERE / 'campaign_resume.py', root / 'resume.py')
        (modules / 'campaign_common.py').write_text(
            'import json\ndef read(path, default=None):\n'
            ' return json.loads(path.read_text()) if path.exists() else default\n')
        (modules / 'runner.py').write_text('def alive(record):\n return False\n')
        replacement = self.base / 'replacement'
        replacement.mkdir()
        spec = dict(queue=str(self.queue), previous=str(self.local), orchestration=str(modules),
                    deadline=time.time() + 120, monotonic_deadline=time.monotonic() + 120,
                    cleanup_seconds=1)
        save(root / 'request.json', spec)
        save(self.base / 'current.json', {'local': str(self.local)})
        save(self.local / 'terminal.json', {'status': 'deadline', 'forced': True})
        (self.local / 'STOP').touch()
        save(replacement / 'reservation.json', dict(deadline=spec['deadline'],
                                                  monotonic_deadline=spec['monotonic_deadline']))
        (modules / 'campaign_worker.py').write_text(
            'from pathlib import Path\n'
            f'def local_base():\n return Path({str(self.base)!r})\n'
            f'def recover(queue):\n return Path({str(replacement)!r})\n')
        result = subprocess.run([sys.executable, str(root / 'resume.py'), 'supervise', str(root)], timeout=10)
        self.assertEqual(result.returncode, 0)
        receipt = read(root / 'result.json')
        self.assertEqual(receipt['status'], 'resumed')
        self.assertEqual(receipt['deadline'], spec['deadline'])
        self.assertTrue((self.local / 'STOP').exists())


if __name__ == '__main__':
    unittest.main()
