"""Device-free checks for sealed diagnostics beside a quarantined guardian."""
import os
from pathlib import Path
import unittest
from unittest.mock import patch

import campaign_recovery as recovery
from campaign_common import read, save, sha
from test_recovery import RecoveryTests


class PassiveDiagnosticTests(RecoveryTests):
    def diagnostic(self):
        source = self.base / 'diagnostic'
        source.mkdir()
        entry = source / 'inspect.py'
        # Even a command asserting safe=true cannot issue a recovery receipt.
        entry.write_text(
            'import json,os,sys\nfrom pathlib import Path\n'
            'r=json.loads(Path(sys.argv[-1]).read_text())\n'
            'assert os.environ["COYOTE_BENCH_STOP"].endswith("/STOP")\n'
            'assert float(os.environ["COYOTE_BENCH_DEADLINE"]) == r["reservation_deadline"]\n'
            'Path(r["output"]).write_text(json.dumps({"safe":True}))\n'
            'raise SystemExit(1)\n')
        save(source / 'source_validation.json', dict(status='passed',
             evidence_hashes={'inspect.py': sha(entry)}))
        self.reservation['queue'] = str(self.queue)
        save(self.task / 'result.json', dict(attempt=str(self.attempt), safe=False, status='failed'))
        return recovery.enqueue_diagnostic(self.queue, self.task, source, ['inspect.py'], 10)

    def execute_diagnostic(self, root):
        with patch('campaign_agents.reservation_for', return_value=self.reservation), \
                patch.dict(os.environ, COYOTE_BENCH_OWNER=self.reservation['token']), \
                patch('campaign_recovery.original_task_processes', return_value={123: {}}):
            return recovery.execute(self.queue, root, self.reservation, self.local, allow_recovery=False)

    def test_passive_command_runs_with_live_guardian_without_release(self):
        root = self.diagnostic()
        before = self.marker.read_bytes()
        with recovery.lock(self.lease):
            self.assertTrue(self.execute_diagnostic(root))
        result = read(root / 'result.json')
        self.assertEqual(result['returncode'], 1)
        self.assertFalse(result['safe'])
        self.assertFalse(result['device_quiescent'])
        self.assertFalse(result['original_ownership_retired'])
        self.assertEqual(self.marker.read_bytes(), before)
        self.assertFalse((self.attempt / 'recovery_receipt.json').exists())

    def test_separate_pending_state_and_idempotency(self):
        root = self.diagnostic()
        self.assertEqual(read(root / 'state.json')['status'], 'queued_diagnostic')
        self.assertEqual(root, recovery.enqueue_diagnostic(
            self.queue, self.task, self.base / 'diagnostic', ['inspect.py'], 10))

    def test_retry_preserves_completed_predecessor(self):
        first = self.diagnostic()
        self.execute_diagnostic(first)
        result = (first / 'result.json').read_bytes()
        second = recovery.enqueue_diagnostic(self.queue, self.task, self.base / 'diagnostic',
                                             ['inspect.py'], 10, predecessor=first)
        self.assertNotEqual(first, second)
        self.assertEqual((first / 'result.json').read_bytes(), result)
        self.assertEqual(read(second / 'plan.json')['predecessor']['path'], str(first))

    def test_source_tampering_blocks_command(self):
        root = self.diagnostic()
        (root / 'source/inspect.py').write_text('raise RuntimeError("tampered")')
        self.execute_diagnostic(root)
        self.assertEqual(read(root / 'state.json')['status'], 'failed')
        self.assertFalse((root / 'runner').exists())
        self.assertTrue(self.marker.exists())

    def test_other_attempt_blocks_passive_command(self):
        root = self.diagnostic()
        save(self.marker, dict(attempt='another'))
        self.execute_diagnostic(root)
        self.assertEqual(read(root / 'state.json')['status'], 'failed')
        self.assertFalse((root / 'runner').exists())

    def test_wrong_booking_owner_blocks_command(self):
        root = self.diagnostic()
        with patch('campaign_agents.reservation_for', return_value=self.reservation), \
                patch.dict(os.environ, COYOTE_BENCH_OWNER='wrong'):
            recovery.execute(self.queue, root, self.reservation, self.local)
        self.assertEqual(read(root / 'state.json')['status'], 'failed')
        self.assertFalse((root / 'runner').exists())

    def test_deadline_and_validation_remain_mandatory(self):
        root = self.diagnostic()
        self.reservation['deadline'] = 0
        self.assertFalse(self.execute_diagnostic(root))
        (self.base / 'diagnostic/inspect.py').write_text('changed')
        with self.assertRaisesRegex(ValueError, 'validation evidence changed'):
            recovery.enqueue_diagnostic(self.queue, self.task, self.base / 'diagnostic', ['inspect.py'], 10)


if __name__ == '__main__':
    unittest.main()
