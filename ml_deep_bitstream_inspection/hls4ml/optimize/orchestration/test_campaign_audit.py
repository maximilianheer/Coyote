"""Device-free audit ownership, sealing, history and failure regression checks."""
import os
from unittest.mock import patch

import campaign_audit
from campaign_common import read, save, sha
from test_recovery import RecoveryTests


class AuditTests(RecoveryTests):
    def audit(self, safe=True):
        self.marker.unlink()
        save(self.attempt / 'status.json', dict(status='passed', safe=True))
        source = self.base / 'audit_source'
        source.mkdir()
        entry = source / 'audit.py'
        entry.write_text(
            'import json,sys\nfrom pathlib import Path\n'
            'r=json.loads(Path(sys.argv[-1]).read_text())\n'
            f'v=dict(status="passed",safe={safe!r},contexts_closed=True,evidence=["fixture"])\n'
            'v["audit"]=r["audit"]\n'
            'Path(r["output"]).write_text(json.dumps(v))\n')
        save(source / 'source_validation.json', dict(status='passed',
             evidence_hashes={'audit.py': sha(entry)}))
        authorization = self.queue / 'user_order.json'
        save(authorization, dict(sender='user', campaign=str(self.task.parents[1])))
        return campaign_audit.enqueue(self.queue, self.task, source, ['audit.py'], authorization, 10)

    def run_audit(self, root, allow=True, owner=None):
        with patch('campaign_agents.reservation_for', return_value=self.reservation), \
                patch.dict(os.environ, COYOTE_BENCH_OWNER=owner or self.reservation['token']):
            return campaign_audit.execute(self.queue, root, self.reservation, self.local, allow)

    def test_completed_history_is_unchanged(self):
        root = self.audit()
        before = (self.attempt / 'status.json').read_bytes()
        self.assertTrue(self.run_audit(root))
        self.assertEqual(read(root / 'state.json')['status'], 'passed')
        self.assertFalse(self.marker.exists())
        self.assertEqual(before, (self.attempt / 'status.json').read_bytes())
        self.assertFalse((self.attempt / 'recovery_receipt.json').exists())

    def test_failed_cleanup_retains_only_audit_quarantine(self):
        root = self.audit(safe=False)
        self.run_audit(root)
        self.assertEqual(read(root / 'state.json')['status'], 'failed')
        self.assertEqual(read(self.marker)['attempt'], str(root))

    def test_quarantine_and_active_lease_block_execution(self):
        root = self.audit()
        save(self.marker, dict(attempt='another'))
        self.assertFalse(self.run_audit(root))
        self.assertEqual(read(self.marker)['attempt'], 'another')
        self.marker.unlink()
        with campaign_audit.lock(self.lease):
            self.assertFalse(self.run_audit(root))
        self.assertFalse((root / 'runner').exists())

    def test_source_and_owner_checks_precede_markers(self):
        root = self.audit()
        with self.assertRaisesRegex(RuntimeError, 'owner'):
            self.run_audit(root, owner='wrong')
        (root / 'source/audit.py').write_text('tampered')
        with self.assertRaisesRegex(ValueError, 'source changed'):
            self.run_audit(root)
        self.assertFalse(self.marker.exists())

    def test_active_task_and_cleanup_window_block_audit(self):
        root = self.audit()
        self.assertFalse(self.run_audit(root, allow=False))
        self.reservation['deadline'] = 0
        self.assertFalse(self.run_audit(root))
        self.assertFalse((root / 'runner').exists())

    def test_audit_recovery_preserves_completed_predecessor(self):
        from campaign_recovery import context, enqueue_recovery, execute
        root = self.audit(safe=False)
        self.run_audit(root)
        save(self.queue / 'reservations/new/reservation.json', self.reservation)
        details = context(self.queue, root)
        self.assertEqual(details['attempt'], str(root))
        self.assertEqual(details['predecessor_task'], str(self.task))
        source = self.base / 'repair'
        source.mkdir()
        (source / 'repair.py').write_text(
            'import json,sys\nfrom pathlib import Path\n'
            'r=json.loads(Path(sys.argv[-1]).read_text())\n'
            'v=dict(attempt=r["attempt"],status="passed",safe=True,'
            'device_quiescent=True,original_ownership_retired=True,evidence=["fixture"])\n'
            'Path(r["output"]).write_text(json.dumps(v))\n')
        repair = enqueue_recovery(self.queue, root, source, ['repair.py'], 10)
        before = (self.attempt / 'status.json').read_bytes()
        self.assertTrue(execute(self.queue, repair, self.reservation, self.local))
        self.assertFalse(self.marker.exists())
        self.assertTrue((root / 'recovery_receipt.json').exists())
        self.assertEqual(before, (self.attempt / 'status.json').read_bytes())
        self.assertFalse((self.attempt / 'recovery_receipt.json').exists())

    def test_audit_recovery_cannot_release_another_owner(self):
        from campaign_recovery import enqueue_recovery, execute
        root = self.audit(safe=False)
        self.run_audit(root)
        save(self.queue / 'reservations/new/reservation.json', self.reservation)
        repair = enqueue_recovery(self.queue, root, root / 'source', ['audit.py'], 10)
        save(self.marker, dict(attempt='another'))
        with self.assertRaisesRegex(ValueError, 'another attempt'):
            execute(self.queue, repair, self.reservation, self.local)
        self.assertEqual(read(self.marker)['attempt'], 'another')

    def test_audit_correction_charges_once_without_reopening_campaign(self):
        from campaign_budget import queue_audit_correction
        from campaign_common import tree
        audit = self.audit(safe=False)
        self.run_audit(audit)
        save(self.queue / 'reservations/new/reservation.json', self.reservation)
        campaign = self.task.parents[1]
        order = self.queue / 'user_order.json'
        save(campaign / 'state.json', dict(phase='complete_provisional', used_revisions=11,
             max_revisions=20, correction_budget=dict(policy='shared_campaign',
             authorization=str(order), authorization_sha256=sha(order), recovery_corrections={})))
        source = audit / 'source'
        validation = self.base / 'validation.json'
        evidence = self.base / 'test_evidence.json'
        save(evidence, dict(status='passed'))
        save(validation, dict(status='passed', source_hashes=tree(source),
                              evidence_hashes={evidence.name: sha(evidence)}))
        with patch('campaign_agents.reservation_for', return_value=self.reservation), \
                patch('campaign_agents.gpu_owned', return_value=True):
            first = queue_audit_correction(self.queue, campaign, self.local, audit,
                                           source, validation, ['audit.py'], 10)
            second = queue_audit_correction(self.queue, campaign, self.local, audit,
                                            source, validation, ['audit.py'], 10)
        self.assertEqual(first, second)
        state = read(campaign / 'state.json')
        self.assertEqual(state['used_revisions'], 12)
        self.assertEqual(state['phase'], 'complete_provisional')
        self.assertNotIn('recovery_required', state)
