"""Shared accounting must preserve history and fail closed at the total limit."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import campaign_budget as budget
from campaign_common import read, save, sha, tree


class SharedBudgetTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.queue = Path(self.temporary.name)
        self.root = self.queue / 'experiments' / 'test'
        self.task = self.root / 'tasks' / 'failed'
        save(self.task / 'claim.json', {'attempt': 'original_attempt'})
        save(self.root / 'state.json', dict(used_revisions=5, max_revisions=20,
             repairs_by_candidate={'OPT17': 5}, recovery_required=True,
             evidence=str(self.task)))
        self.authorization = self.queue / 'order.json'
        save(self.authorization, dict(sender='user', campaign=str(self.root)))
        self.history = []
        for number in range(2):
            task = self.queue / 'recovery_tasks' / str(number)
            save(task / 'source' / 'source.json', {'number': number})
            save(task / 'plan.json', dict(context=dict(task=str(self.task),
                 attempt='original_attempt'), source_hashes=tree(task / 'source')))
            self.history.append(task)
        self.candidate = self.root / 'work' / 'candidate'
        save(self.candidate / 'new.json', {'number': 3})
        self.log = self.candidate.parent / 'test.log'
        self.log.write_text('passed\n')
        self.validation = self.candidate.parent / 'validation.json'
        save(self.validation, dict(status='passed', source_hashes=tree(self.candidate),
             evidence_hashes={'test.log': sha(self.log)}))

    def adopt(self):
        return budget.adopt_shared(self.queue, self.root, self.authorization, self.history)

    def submit(self):
        with patch('campaign_agents.reservation_for'), patch('campaign_agents.gpu_owned', return_value=True):
            return budget.queue_correction(self.queue, self.root, '/local', self.candidate,
                                           self.validation, ['lifecycle.py'])

    def test_import_is_idempotent_and_preserves_original_counters(self):
        self.adopt()
        state = self.adopt()
        self.assertEqual(state['used_revisions'], 7)
        self.assertEqual(state['max_revisions'], 20)
        self.assertEqual(state['repairs_by_candidate'], {'OPT17': 5})
        self.assertEqual(len(state['correction_budget']['recovery_corrections']), 2)

    def test_charge_survives_sealing_failure_and_repeated_submission(self):
        self.adopt()
        with patch('campaign_recovery.enqueue_recovery', side_effect=OSError('interrupted')):
            with self.assertRaises(OSError):
                self.submit()
        with patch('campaign_recovery.enqueue_recovery', return_value=self.queue / 'recovery_tasks' / 'new'):
            self.submit()
            self.submit()
        self.assertEqual(read(self.root / 'state.json')['used_revisions'], 8)

    def test_total_limit_blocks_even_with_unused_candidate_allowance(self):
        self.adopt()
        state = read(self.root / 'state.json')
        state['used_revisions'] = 20
        save(self.root / 'state.json', state)
        self.assertEqual(budget.remaining(state, 5), 0)
        with patch('campaign_recovery.enqueue_recovery') as enqueue:
            with self.assertRaisesRegex(RuntimeError, 'budget exhausted'):
                self.submit()
            enqueue.assert_not_called()

    def test_changed_validation_cannot_charge(self):
        self.adopt()
        self.log.write_text('changed')
        with self.assertRaisesRegex(ValueError, 'evidence changed'):
            self.submit()
        self.assertEqual(read(self.root / 'state.json')['used_revisions'], 7)

    def test_foreign_history_and_changed_authorization_rejected(self):
        self.adopt()
        save(self.authorization, dict(sender='user', campaign=str(self.root), changed=True))
        with self.assertRaisesRegex(ValueError, 'authorization changed'):
            self.adopt()
        plan = read(self.history[0] / 'plan.json')
        plan['context']['task'] = '/other/tasks/failed'
        save(self.history[0] / 'plan.json', plan)
        with self.assertRaisesRegex(ValueError, 'another campaign'):
            self.adopt()

    def test_legacy_budget_unchanged(self):
        self.assertEqual(budget.remaining({'used_revisions': 20, 'max_revisions': 20}, 5), 15)

    def test_receipt_stage_requires_completed_current_lifecycle_and_is_uncharged(self):
        self.adopt()
        prior = self.queue / 'recovery_tasks' / 'correction'
        with patch('campaign_recovery.enqueue_recovery', return_value=prior):
            self.submit()
        save(prior / 'state.json', {'status': 'failed'})
        record = dict(attempt='original_attempt', stage='reload')
        save(prior / 'lifecycle_evidence.json', record)
        stage = self.queue / 'recovery_tasks' / 'receipt'
        save(stage / 'plan.json', dict(source_hashes=tree(self.candidate),
             argv=['receipt.py'], timeout=180))
        with patch('campaign_agents.reservation_for'), patch('campaign_agents.gpu_owned', return_value=True):
            with patch('campaign_recovery.enqueue_recovery', return_value=stage):
                args = (self.queue, self.root, '/local', self.candidate, self.validation, ['receipt.py'], prior)
                with self.assertRaisesRegex(ValueError, 'Lifecycle must complete'):
                    budget.queue_receipt_stage(*args)
                record['stage'] = 'lifecycle_complete_pending_receipt'
                save(prior / 'lifecycle_evidence.json', record)
                self.assertEqual(budget.queue_receipt_stage(*args), stage)
                self.assertEqual(budget.queue_receipt_stage(*args), stage)
        self.assertEqual(read(self.root / 'state.json')['used_revisions'], 8)


if __name__ == '__main__':
    unittest.main()
