"""Ownership-scoped recovery rejects live/reused/unknown evidence without sudo."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest


class OwnershipTests(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).parent / 'adapters/opt17_preopen_recovery/recover.py'
        spec = importlib.util.spec_from_file_location('preopen', path)
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.proc = self.root / 'proc'
        boot = self.proc / 'sys/kernel/random/boot_id'
        boot.parent.mkdir(parents=True)
        boot.write_text('test-boot')
        self.local = self.root / 'old'
        self.attempt = self.root / 'attempt'
        self.old = dict(id='old', token='old-token', host='gpu-host', local=str(self.local))
        self.write(self.local / 'reservation.json', self.old)
        self.write(self.local / 'terminal.json', dict(status='deadline', forced=True, at=200, pids=[42]))
        self.write(self.attempt / 'session_budget.json', dict(started_at=100))
        self.identities = []
        for pid, relative in [(10, self.local / 'supervisor.json'),
                              (20, self.attempt / 'identity.json'),
                              (30, self.attempt / '00_preflight/identity.json'),
                              (40, self.attempt / '01_setup/identity.json'),
                              (50, self.attempt / '02_admit/identity.json'),
                              (60, self.attempt / '03_cleanup/identity.json')]:
            record = dict(pid=pid, start_ticks='100', boot_id='test-boot')
            self.write(relative, record)
        self.request = dict(reservation=self.old, attempt=str(self.attempt))

    def write(self, path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value))

    def process(self, pid, start=100, group=None, session=None, state='S'):
        fields = [state, '1', str(group or pid), str(session or pid)] + ['0'] * 15 + [str(start)]
        path = self.proc / str(pid) / 'stat'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f'{pid} (process name) ' + ' '.join(fields))

    def verify(self):
        return self.module.verify_retired(self.request, self.proc)

    def test_retired_identities_pass_without_environ_or_fd_reads(self):
        # Unrelated processes need no readable environ/maps/fd information.
        self.process(58273)
        self.assertEqual(self.verify()['boot_id'], 'test-boot')

    def test_live_original_identity_blocks(self):
        self.process(50)
        with self.assertRaisesRegex(RuntimeError, 'still alive'):
            self.verify()

    def test_orphan_in_old_group_blocks(self):
        self.process(99, group=50)
        with self.assertRaisesRegex(RuntimeError, 'orphan'):
            self.verify()

    def test_detached_group_in_old_session_blocks(self):
        self.process(99, group=99, session=50)
        with self.assertRaisesRegex(RuntimeError, 'orphan'):
            self.verify()

    def test_live_terminal_pid_blocks(self):
        self.process(42)
        with self.assertRaisesRegex(RuntimeError, 'terminal-watchdog'):
            self.verify()

    def test_missing_terminal_evidence_blocks(self):
        (self.local / 'terminal.json').unlink()
        with self.assertRaises(FileNotFoundError):
            self.verify()

    def test_wrong_reservation_blocks(self):
        self.write(self.local / 'reservation.json', dict(self.old, token='different'))
        with self.assertRaisesRegex(RuntimeError, 'identity mismatch'):
            self.verify()

    def test_new_boot_does_not_silently_count_as_recovery(self):
        (self.proc / 'sys/kernel/random/boot_id').write_text('new-boot')
        with self.assertRaisesRegex(RuntimeError, 'rebooted'):
            self.verify()

    def test_missing_stage_cannot_be_replaced_by_arbitrary_extra_identities(self):
        (self.attempt / '02_admit/identity.json').unlink()
        self.write(self.attempt / 'extra/identity.json', dict(pid=70, start_ticks='100', boot_id='test-boot'))
        with self.assertRaises(FileNotFoundError):
            self.verify()

    def test_incomplete_identity_evidence_blocks(self):
        (self.local / 'supervisor.json').unlink()
        with self.assertRaises(FileNotFoundError):
            self.verify()

    def test_old_termination_cannot_qualify_new_failure(self):
        self.write(self.local / 'terminal.json', dict(status='exited', forced=False, at=99))
        with self.assertRaisesRegex(RuntimeError, 'predates'):
            self.verify()

    def test_pristine_hardware_is_still_required(self):
        samples = []
        for tick in (10, 20, 30):
            row = [0] * 64
            row[4], row[5] = 0x4342595400070011, tick
            row[12], row[13], row[15] = 7500000000, 250, 4
            samples.append(row)
        self.module.pristine(samples)
        for index in (0, 1, 2, 18, 24, 38, 48, 63):
            bad = [row[:] for row in samples]
            bad[1][index] = 1
            with self.assertRaises(RuntimeError):
                self.module.pristine(bad)


if __name__ == '__main__':
    unittest.main()
