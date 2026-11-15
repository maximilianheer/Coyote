"""Recovery follow-up state transitions, budgets and immutable evidence gates."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import campaign_recovery_loop as loop
from campaign_common import read, save, sha, tree


class FollowupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.queue = Path(self.temp.name)
        self.root = self.queue / 'experiments/demo'
        self.failed = self.queue / 'recovery_tasks/failed'
        source = self.failed / 'source'
        source.mkdir(parents=True)
        (source / 'recover.py').write_text('raise RuntimeError("permission")\n')
        save(source / 'qualification.json', {'identity': 'fixed'})
        save(self.failed / 'plan.json', dict(source_hashes=tree(source), argv=['recover.py'],
             timeout=180, context=dict(task=str(self.root / 'task'), attempt='original')))
        save(self.failed / 'state.json', dict(status='failed', plan_sha256=sha(self.failed / 'plan.json')))
        self.state = dict(recovery_required=True, recovery_action=str(self.failed),
                          used_revisions=3, max_revisions=3, evidence=str(self.root / 'task'))
        save(self.root / 'task/claim.json', {'attempt': 'original'})

    def test_old_recovery_receipt_cannot_release_new_attempt(self):
        state = read(self.failed / 'state.json')
        state['status'] = 'passed'
        save(self.failed / 'state.json', state)
        save(self.failed / 'result.json', dict(status='passed', safe=True, attempt='original',
             device_quiescent=True, original_ownership_retired=True, evidence=['old proof']))
        save(self.root / 'task/claim.json', {'attempt': 'different-new-attempt'})
        loop.advance(self.queue, self.root, self.state)
        self.assertTrue(self.state['recovery_required'])
        self.assertIn('recovery_receipt_mismatch', self.state)

    def test_shared_allowance_supersedes_old_two_correction_loop(self):
        self.state.update(used_revisions=8, max_revisions=20,
                          correction_budget={'policy': 'shared_campaign'},
                          recovery_followup={'used': 2, 'maximum': 2, 'status': 'needs_attention'})
        with patch('campaign_agents.submit_message') as message, patch.object(loop, 'launch_agent') as launch:
            loop.advance(self.queue, self.root, self.state)
            message.assert_called_once()
            self.assertIn('allowance remaining: 12', message.call_args.args[2])
            launch.assert_not_called()
        self.assertEqual(self.state['used_revisions'], 8)
        self.assertEqual(self.state['recovery_followup']['used'], 2)

    def start(self):
        with patch.object(loop, 'launch_agent') as launch:
            loop.advance(self.queue, self.root, self.state)
            launch.assert_called_once()
        return Path(self.state['recovery_followup']['directory'])

    def candidate(self, directory):
        (directory / 'candidate/recover.py').write_text('print("tested correction")\n')
        (directory / 'test.log').write_text('test passed\n')
        save(directory / 'validation.json', dict(status='passed',
             source_hashes=tree(directory / 'candidate'), evidence_hashes={'test.log': sha(directory / 'test.log')}))
        save(directory / 'agent/decision.json', dict(action='retry', explanation='tested'))

    def test_failure_starts_once_without_changing_build_budget(self):
        self.start()
        with patch.object(loop, 'launch_alive', return_value=True), patch.object(loop, 'launch_agent') as launch:
            loop.advance(self.queue, self.root, self.state)
            launch.assert_not_called()
        self.assertEqual(self.state['used_revisions'], 3)
        self.assertEqual(self.state['recovery_followup']['used'], 1)
        self.assertTrue(self.state['recovery_required'])

    def test_iterative_tested_repair_queues_without_separate_review(self):
        self.state['execution_policy'] = 'iterative'
        directory = self.start()
        self.candidate(directory)
        successor = self.queue / 'recovery_tasks/successor'
        with patch.object(loop, 'launch_alive', return_value=False), \
                patch.object(loop, 'launch_agent') as launch, \
                patch.object(loop, 'enqueue_recovery', return_value=successor) as enqueue:
            loop.advance(self.queue, self.root, self.state)
        launch.assert_not_called()
        enqueue.assert_called_once()
        self.assertEqual(self.state['recovery_followup']['status'], 'queued')
        self.assertTrue(self.state['recovery_required'])

    def test_review_then_handoff_requires_identical_reviewed_sources(self):
        directory = self.start()
        self.candidate(directory)
        with patch.object(loop, 'launch_alive', return_value=False), patch.object(loop, 'launch_agent') as launch:
            loop.advance(self.queue, self.root, self.state)
            launch.assert_called_once()
        self.assertEqual(self.state['recovery_followup']['status'], 'reviewing')
        save(directory / 'review/decision.json', dict(action='accept', explanation='verified'))
        with patch.object(loop, 'launch_alive', return_value=False), \
                patch.object(loop, 'enqueue_recovery', return_value=self.queue / 'new') as enqueue:
            loop.advance(self.queue, self.root, self.state)
            enqueue.assert_called_once()
        self.assertTrue(self.state['recovery_required'])
        self.assertEqual(self.state['recovery_action'], str(self.queue / 'new'))

    def test_installation_wait_does_not_consume_attempts_or_claim_recovery(self):
        directory = self.start()
        self.candidate(directory)
        save(directory / 'review_pins.json', tree(directory / 'candidate'))
        save(directory / 'review/decision.json', dict(action='accept', explanation='reviewed'))
        save(directory / 'prerequisite.json', dict(kind='process_inspector', sha256='helper-hash'))
        self.state['recovery_followup']['status'] = 'reviewing'
        with patch.object(loop, 'launch_alive', return_value=False), patch.object(loop, 'enqueue_recovery') as enqueue:
            loop.advance(self.queue, self.root, self.state)
            enqueue.assert_not_called()
        self.assertEqual(self.state['recovery_followup']['status'], 'awaiting_prerequisite')
        self.assertEqual(self.state['recovery_followup']['used'], 1)
        from campaign_common import BENCH_HOST
        save(self.queue / 'host_readiness' / BENCH_HOST / 'process_inspector.json',
             dict(host=BENCH_HOST, sha256='helper-hash'))
        with patch.object(loop, 'launch_alive', return_value=False), \
                patch.object(loop, 'enqueue_recovery', return_value=self.queue / 'new') as enqueue:
            loop.advance(self.queue, self.root, self.state)
            enqueue.assert_called_once()
        self.assertTrue(self.state['recovery_required'])

    def test_user_only_policy_never_queues_root_helper(self):
        directory = self.start()
        self.candidate(directory)
        save(directory / 'review_pins.json', tree(directory / 'candidate'))
        save(directory / 'review/decision.json', dict(action='accept', explanation='reviewed'))
        save(directory / 'prerequisite.json', dict(kind='process_inspector', sha256='helper'))
        save(self.queue / 'config.json', dict(recovery_installation_policy='user_only'))
        self.state['recovery_followup']['status'] = 'reviewing'
        with patch.object(loop, 'launch_alive', return_value=False), patch.object(loop, 'enqueue_recovery') as enqueue:
            loop.advance(self.queue, self.root, self.state)
            enqueue.assert_not_called()
        self.assertEqual(self.state['recovery_followup']['status'], 'superseded_user_only')
        self.assertTrue(self.state['recovery_required'])

    def test_changed_qualification_cannot_be_reviewed(self):
        directory = self.start()
        self.candidate(directory)
        save(directory / 'candidate/qualification.json', {'identity': 'changed'})
        validation = read(directory / 'validation.json')
        validation['source_hashes'] = tree(directory / 'candidate')
        save(directory / 'validation.json', validation)
        with self.assertRaisesRegex(ValueError, 'qualification'):
            loop.validated_candidate(directory, self.failed / 'source')

    def test_missing_evidence_or_changed_source_cannot_pass(self):
        directory = self.start()
        self.candidate(directory)
        (directory / 'test.log').write_text('changed')
        with self.assertRaisesRegex(ValueError, 'evidence'):
            loop.validated_candidate(directory, self.failed / 'source')

    def test_interrupted_agent_has_bounded_successor(self):
        self.start()
        with patch.object(loop, 'launch_alive', return_value=False):
            loop.advance(self.queue, self.root, self.state)
        self.assertEqual(self.state['recovery_followup']['status'], 'pending')
        self.start()
        with patch.object(loop, 'launch_alive', return_value=False):
            loop.advance(self.queue, self.root, self.state)
        self.assertEqual(self.state['recovery_followup']['status'], 'needs_attention')
        self.assertEqual(self.state['recovery_followup']['used'], 2)

    def test_exhausted_budget_never_launches(self):
        self.state['recovery_followup'] = dict(used=2, maximum=2, status='pending')
        with patch.object(loop, 'launch_agent') as launch:
            loop.advance(self.queue, self.root, self.state)
            launch.assert_not_called()
        self.assertEqual(self.state['recovery_followup']['status'], 'needs_attention')

    def test_passed_state_without_valid_receipt_cannot_unquarantine(self):
        task = read(self.failed / 'state.json')
        task['status'] = 'passed'
        save(self.failed / 'state.json', task)
        save(self.failed / 'result.json', dict(status='passed', safe=False))
        with self.assertRaises(ValueError):
            loop.advance(self.queue, self.root, self.state)
        self.assertTrue(self.state['recovery_required'])

    def test_verified_receipt_resumes_campaign(self):
        task = read(self.failed / 'state.json')
        task['status'] = 'passed'
        save(self.failed / 'state.json', task)
        save(self.failed / 'result.json', dict(status='passed', safe=True, attempt='original',
             device_quiescent=True, original_ownership_retired=True, evidence=['actual receipt']))
        loop.advance(self.queue, self.root, self.state)
        self.assertFalse(self.state['recovery_required'])


if __name__ == '__main__':
    unittest.main()
