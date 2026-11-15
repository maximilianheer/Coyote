"""Routine progress stays visible without obscuring actionable ntfy alerts."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import campaign_common as common


class NotificationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.queue = Path(self.temp.name)
        common.save(self.queue / 'config.json', {'notifications': True})

    def notices(self):
        return [common.read(path) for path in (self.queue / 'notifications').glob('*.json')]

    def agent_notice(self, identifier, message, *, role='gpu', action=False, turn=1):
        campaign = self.queue / 'experiments/current'
        if not (campaign / 'state.json').exists():
            common.save(campaign / 'state.json', {'recovery_episode': 'failed_attempt_1'})
        directory = self.queue / 'agents' / role / 'inbox' / identifier
        common.save(directory / 'message.json', {'campaign': str(campaign)})
        common.save(directory / 'state.json', {'status': 'waiting', 'turns': turn})
        key = str(directory / 'turns' / f'{turn:03d}')
        common.event(self.queue, key, message, action_required=action,
                     agent='benchmark' if role == 'gpu' else 'build')
        return directory

    def test_reworded_agent_progress_is_activity_only(self):
        self.agent_notice('a', 'Read evidence; GPU recovery pending at 5/20')
        self.agent_notice('b', 'Verified sources; still waiting for GPU recovery', role='build')
        common.event(self.queue, 'actual_failure', 'GPU-host recover failed: new error', agent='benchmark')
        with patch.object(common.subprocess, 'run', return_value=Mock(returncode=0)) as send:
            common.deliver(self.queue)
        self.assertEqual(send.call_count, 1)
        self.assertEqual(sum(item.get('suppression_reason') == 'agent_summary_activity_only'
                             for item in self.notices()), 2)

    def recovery_notice(self, identifier, cause, attempt='original_attempt'):
        root = self.queue / 'recovery_tasks' / identifier
        common.save(root / 'plan.json', {'kind': 'recover', 'context': {
            'attempt': attempt, 'variant': {'id': 'OPT17'}}})
        common.save(root / 'receipt.json', {'error': cause, 'stage': 'preconditions'})
        common.event(self.queue, identifier, 'Queued qualified GPU-host recovery: ' + str(root), agent='benchmark')
        common.event(self.queue, identifier + ':failed',
                     'GPU-host recover failed: Recovery did not establish scoped quiescence. ' + str(root),
                     agent='benchmark')

    def test_recovery_alert_explains_real_cause_and_suppresses_same_cause_retry(self):
        self.recovery_notice('recover_a1', 'Missing current kernel_log')
        with patch.object(common.subprocess, 'run', return_value=Mock(returncode=0)) as send:
            common.deliver(self.queue)
            self.recovery_notice('recover_a2', 'Missing current kernel_log')
            common.deliver(self.queue)
            self.recovery_notice('recover_a3', 'PCI transaction remains pending')
            common.deliver(self.queue)
        self.assertEqual(send.call_count, 2)
        messages = [call.args[0][-2] for call in send.call_args_list]
        self.assertIn('Missing current kernel_log', messages[0])
        self.assertIn('stage preconditions', messages[0])
        self.assertIn('recover_a3', messages[1])
        self.assertIn('PCI transaction remains pending', messages[1])
        self.assertEqual(sum(item.get('suppression_reason') == 'duplicate_recovery_failure_for_episode'
                             for item in self.notices()), 1)

    def test_same_recovery_failure_in_new_incident_is_not_suppressed(self):
        with patch.object(common.subprocess, 'run', return_value=Mock(returncode=0)) as send:
            self.recovery_notice('recover_b1', 'PCI transaction remains pending')
            common.deliver(self.queue)
            self.recovery_notice('recover_b2', 'PCI transaction remains pending', attempt='new_incident')
            common.deliver(self.queue)
        self.assertEqual(send.call_count, 2)

    def test_reworded_reboot_request_once_across_agents_and_restart(self):
        self.agent_notice('a', 'Authorize a coordinated host reboot.', action=True)
        with patch.object(common.subprocess, 'run', return_value=Mock(returncode=0)) as send:
            common.deliver(self.queue)
            self.agent_notice('b', 'Please approve the proposed GPU host reboot.', role='build', action=True)
            self.agent_notice('a', 'Authorize a coordinated host reboot.', action=True, turn=2)
            common.deliver(self.queue)
        self.assertEqual(send.call_count, 1)
        self.assertEqual(sum(item.get('suppression_reason') == 'duplicate_action_for_episode'
                             for item in self.notices()), 2)

    def test_new_episode_and_distinct_user_action_notify_again(self):
        self.agent_notice('a', 'Authorize a host reboot.', action=True)
        with patch.object(common.subprocess, 'run', return_value=Mock(returncode=0)) as send:
            common.deliver(self.queue)
            common.save(self.queue / 'experiments/current/state.json', {'recovery_episode': 'failed_attempt_2'})
            self.agent_notice('b', 'Authorize a host reboot.', action=True)
            self.agent_notice('c', 'Renew the server booking.', action=True)
            common.deliver(self.queue)
        self.assertEqual(send.call_count, 3)

    def test_superseded_and_obsolete_turn_actions_are_not_delivered(self):
        directory = self.agent_notice('a', 'Authorize a host reboot.', action=True)
        common.save(directory / 'state.json', {'status': 'superseded', 'turns': 1})
        directory = self.agent_notice('b', 'Provide credentials.', action=True)
        common.save(directory / 'state.json', {'status': 'running', 'turns': 2})
        with patch.object(common.subprocess, 'run') as send:
            common.deliver(self.queue)
        send.assert_not_called()
        self.assertEqual({item['suppression_reason'] for item in self.notices()},
                         {'superseded_agent_instruction', 'obsolete_agent_turn'})

    def test_legacy_progress_is_suppressed_but_evidence_preserved(self):
        common.event(self.queue, 'diagnose_1', 'Queued passive GPU diagnostics; quarantine remains held: task1', agent='benchmark')
        common.event(self.queue, 'diagnose_1:passed', 'GPU-host inspect completed: task1', agent='benchmark')
        with patch.object(common.subprocess, 'run') as send:
            common.deliver(self.queue)
            common.deliver(self.queue)
        send.assert_not_called()
        for notice in self.notices():
            self.assertTrue(notice['delivered'])
            self.assertTrue(notice['suppressed'])
            self.assertEqual(notice['tries'], 0)
            self.assertIn('task1', notice['message'])

    def test_failures_actions_and_milestones_are_delivered_once(self):
        for key, message, action in [
            ('failure', 'GPU-host inspect failed: task1', False),
            ('action', 'GPU-host inspect completed: credentials required', True),
            ('recovery', 'GPU-host recover completed: task2', False),
            ('benchmark', 'Benchmark measurements started', False),
        ]:
            common.event(self.queue, key, message, action_required=action, agent='benchmark')
        with patch.object(common.subprocess, 'run', return_value=Mock(returncode=0)) as send:
            common.deliver(self.queue)
            common.deliver(self.queue)
        self.assertEqual(send.call_count, 4)
        self.assertTrue(all(item['delivery_outcome'] == 'sent' for item in self.notices()))

    def test_backlog_delivery_follows_occurrence_not_directory_order(self):
        folder = self.queue / 'notifications'
        for name, timestamp in [('a', 2), ('z', 1)]:
            common.save(folder / (name + '.json'), dict(key=name, message=name, occurred_at=timestamp,
                        delivered=False, tries=0, next_try=0))
        with patch.object(common.subprocess, 'run', return_value=Mock(returncode=0)) as send:
            common.deliver(self.queue)
        messages = [call.args[0][-2] for call in send.call_args_list]
        self.assertEqual(messages, ['[BUILD AGENT] z', '[BUILD AGENT] a'])

    def test_legacy_delivery_skips_when_dispatcher_owns_lock(self):
        common.event(self.queue, 'benchmark', 'Benchmark started', agent='benchmark')
        with common.lock(self.queue / 'notify.lock'):
            with patch.object(common.subprocess, 'run') as send:
                common.deliver(self.queue)
        send.assert_not_called()
        self.assertFalse(self.notices()[0]['delivered'])

    def test_failed_delivery_retries_without_recreating_work(self):
        common.event(self.queue, 'failure', 'Benchmark failed', agent='benchmark')
        with patch.object(common.subprocess, 'run', return_value=Mock(returncode=1)) as send:
            common.deliver(self.queue)
            common.deliver(self.queue)
        self.assertEqual(send.call_count, 1)
        self.assertFalse(self.notices()[0]['delivered'])
        self.assertEqual(self.notices()[0]['tries'], 1)


if __name__ == '__main__':
    unittest.main()
