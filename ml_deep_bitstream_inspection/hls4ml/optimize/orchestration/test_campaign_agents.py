"""Mailbox, repair ownership and booking tests without accessing any device."""

import json
from pathlib import Path
import socket
import tempfile
import time
import unittest
from unittest.mock import patch

import campaign_agents as agents
from campaign_common import read, save


class AgentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.queue = self.root / 'queue'
        save(self.queue / 'config.json', dict(build_host=socket.gethostname(),
             benchmark_host=socket.gethostname(), notifications=False))
        self.campaign = self.queue / 'experiments/test'
        save(self.campaign / 'state.json', dict(phase='ready', revision=3))

    def test_idempotent_messages_and_conflicting_client_retry(self):
        first = agents.submit_message(self.queue, 'gpu', 'Investigate', 'test', 'key')
        self.assertEqual(first, agents.submit_message(self.queue, 'gpu', 'Investigate', 'test', 'key'))
        self.assertEqual(len(agents.conversations(self.queue, 'gpu')['events']), 1)
        with self.assertRaises(ValueError):
            agents.submit_message(self.queue, 'gpu', 'Different command', 'test', 'key')

    def test_roles_campaign_escape_and_payload_limits(self):
        for role, text, campaign in [('unknown', 'x', None), ('gpu', '', None),
                                     ('gpu', 'x' * 6001, None), ('gpu', 'x', str(self.root))]:
            with self.assertRaises(ValueError):
                agents.submit_message(self.queue, role, text, campaign)

    def test_new_user_order_precedes_revived_old_order(self):
        old = agents.submit_message(self.queue, 'gpu', 'Old recovery', 'test', 'old')
        new = agents.submit_message(self.queue, 'gpu', 'Changed recovery', 'test', 'new')
        internal = agents.submit_message(self.queue, 'gpu', 'Internal', 'test', 'internal', sender='build')
        inbox = self.queue / 'agents/gpu/inbox'
        pending = [inbox / item['id'] for item in [old, internal, new]]
        self.assertEqual([p.name for p in sorted(pending, key=agents.pending_order)],
                         [new['id'], old['id'], internal['id']])

    def test_dependency_signature_ignores_housekeeping_but_tracks_recovery(self):
        message = {'campaign': str(self.campaign)}
        before = agents.dependency_signature(self.queue, message, None)
        state = read(self.campaign / 'state.json')
        save(self.campaign / 'state.json', dict(state, heartbeat=time.time(),
                                               notification_sent=True, sessions={}))
        self.assertEqual(before, agents.dependency_signature(self.queue, message, None))
        save(self.campaign / 'state.json', dict(state, recovery_required=True))
        self.assertNotEqual(before, agents.dependency_signature(self.queue, message, None))

    def test_superseded_reboot_request_preserves_evidence(self):
        old = agents.submit_message(self.queue, 'gpu', 'Reboot proposal', 'test', 'old')
        new = agents.submit_message(self.queue, 'gpu', 'Try programming first', 'test', 'new')
        inbox = self.queue / 'agents/gpu/inbox'
        original = read(inbox / old['id'] / 'message.json')
        agents.supersede_messages(self.queue, 'gpu', [old['id']], new['id'])
        self.assertEqual(read(inbox / old['id'] / 'message.json'), original)
        self.assertEqual(read(inbox / old['id'] / 'state.json')['status'], 'superseded')
        orders = agents.recent_user_orders(self.queue, 'gpu', str(self.campaign))
        self.assertEqual([item['id'] for item in orders], [new['id']])
        turn = inbox / new['id'] / 'turns/001'
        self.assertIn('Try programming first', agents.agent_prompt(self.queue, 'gpu', orders[0], turn, None))

    def test_supersession_refuses_active_work_and_other_campaigns(self):
        old = agents.submit_message(self.queue, 'gpu', 'Running', 'test', 'old')
        new = agents.submit_message(self.queue, 'gpu', 'New direction', 'test', 'new')
        path = self.queue / 'agents/gpu/inbox' / old['id'] / 'state.json'
        save(path, {'status': 'running'})
        with self.assertRaisesRegex(ValueError, 'active turn'):
            agents.supersede_messages(self.queue, 'gpu', [old['id']], new['id'])
        save(path, {'status': 'queued'})
        save(self.queue / 'experiments/other/state.json', {'phase': 'ready'})
        other = agents.submit_message(self.queue, 'gpu', 'Other campaign', 'other', 'other')
        with self.assertRaisesRegex(ValueError, 'another campaign'):
            agents.supersede_messages(self.queue, 'gpu', [other['id']], new['id'])

    def test_cursor_does_not_repeat_or_drop_events(self):
        for number in range(205):
            agents.append_event(self.queue, 'gpu', 'message', str(number))
        page = agents.conversations(self.queue, 'gpu')
        self.assertEqual(page['cursor'], 200)
        next_page = agents.conversations(self.queue, 'gpu', page['cursor'])
        self.assertEqual([x['text'] for x in next_page['events']], [str(x) for x in range(200, 205)])

    def test_public_view_redacts_credentials(self):
        secret = 'password=abc123 token="private" Authorization: Bearer abcdef COYOTE_BENCH_OWNER=xyz'
        agents.append_event(self.queue, 'gpu', 'command', secret)
        result = agents.conversations(self.queue, 'gpu')['events'][0]['text']
        for value in ['abc123', 'private', 'abcdef', 'xyz']:
            self.assertNotIn(value, result)

    def test_stream_excludes_reasoning_and_partial_lines(self):
        log = self.root / 'agent.jsonl'
        log.write_text(json.dumps({'item': {'type': 'reasoning', 'text': 'private reasoning'}}) + '\n'
                       + json.dumps({'item': {'type': 'agent_message', 'text': 'Checking network'}}) + '\n'
                       + '{"item":')
        offset = agents.stream_events(self.queue, 'gpu', log, 0)
        events = agents.conversations(self.queue, 'gpu')['events']
        self.assertEqual([x['text'] for x in events], ['Checking network'])
        self.assertLess(offset, log.stat().st_size)
        self.assertEqual(agents.stream_events(self.queue, 'gpu', log, offset), offset)

    def booking(self):
        local = self.root / 'booking'
        save(local / 'reservation.json', dict(host=socket.gethostname(), queue=str(self.queue),
             id='booking', deadline=time.time() + 3600, monotonic_deadline=time.monotonic() + 3600,
             cleanup_seconds=900, token='private'))
        save(local / 'supervisor.json', dict(pid=123))
        return local

    @patch('campaign_agents.alive', return_value=True)
    def test_booking_deadline_cleanup_and_terminal_are_enforced(self, alive):
        local = self.booking()
        self.assertEqual(agents.reservation_for(self.queue, local)['id'], 'booking')
        original = read(local / 'reservation.json')
        expired = dict(original, monotonic_deadline=time.monotonic() - 1)
        save(local / 'reservation.json', expired)
        with self.assertRaisesRegex(RuntimeError, 'Insufficient'):
            agents.reservation_for(self.queue, local)
        save(local / 'reservation.json', original)
        save(local / 'terminal.json', dict(status='deadline'))
        with self.assertRaisesRegex(RuntimeError, 'stopping or stopped'):
            agents.reservation_for(self.queue, local)

    @patch('campaign_agents.alive', return_value=False)
    def test_no_agent_without_independent_watchdog(self, alive):
        with self.assertRaisesRegex(RuntimeError, 'watchdog'):
            agents.reservation_for(self.queue, self.booking())

    def test_failure_detection_does_not_consume_revision_budget(self):
        save(self.campaign / 'agent_policy.json', {'runtime_owner': 'gpu'})
        state = dict(phase='repair_pending', revision=3, used_revisions=6, max_revisions=6, error='DMA held')
        save(self.campaign / 'state.json', state)
        task = self.campaign / 'tasks/003_round_01'
        save(task / 'result.json', dict(status='failed', safe=False, error='cleanup failed'))
        agents.observe(self.queue)
        agents.observe(self.queue)
        self.assertEqual(read(self.campaign / 'state.json'), state)
        self.assertEqual(len(list((self.queue / 'agents/gpu/inbox').glob('*'))), 2)
        self.assertFalse((self.queue / 'notifications').exists())

    def test_long_failure_path_has_bounded_deduplicated_request_id(self):
        save(self.campaign / 'agent_policy.json', {'runtime_owner': 'gpu'})
        task = self.campaign / 'tasks' / ('003_' + 'x' * 180)
        self.assertGreater(len('failure:' + str(task)), 200)
        save(task / 'result.json', {'status': 'failed', 'error': 'admit failed'})
        agents.observe(self.queue)
        agents.observe(self.queue)
        messages = list((self.queue / 'agents/gpu/inbox').glob('*/message.json'))
        self.assertEqual(len(messages), 1)
        self.assertLessEqual(len(read(messages[0])['request_id']), 200)

    def test_controller_crash_loop_is_bounded_and_explicit_resume_clears_it(self):
        runtime = self.root / 'runtime'
        runtime.mkdir()
        with patch.object(agents, 'local_root', return_value=runtime), \
                patch.object(agents, 'alive', return_value=False), \
                patch.object(agents, 'spawn_record') as spawn, \
                patch.object(agents.time, 'time') as clock:
            for now in [1000, 1001, 1031, 1062, 1093, 1200]:
                clock.return_value = now
                agents.start(self.queue, 'build')
            self.assertEqual(spawn.call_count, 3)
            self.assertEqual(read(self.queue / 'agents/build/status.json')['status'], 'restart_blocked')
            agents.start(self.queue, 'build', resume=True)
            self.assertEqual(spawn.call_count, 4)

    def test_role_switches_preserve_build_autostart_while_gpu_is_disabled(self):
        config = read(self.queue / 'config.json')
        config.update(host_agents_enabled=False, host_agents_enabled_by_role={'build': True, 'gpu': False})
        save(self.queue / 'config.json', config)
        self.assertTrue(agents.enabled(self.queue, 'build'))
        self.assertFalse(agents.enabled(self.queue, 'gpu'))

    def test_native_failure_detected_while_guardian_still_collecting(self):
        save(self.campaign / 'agent_policy.json', {'runtime_owner': 'gpu'})
        task = self.campaign / 'tasks/003_round_01'
        attempt = self.root / 'attempt'
        save(task / 'claim.json', {'attempt': str(attempt)})
        save(attempt / 'status.json', {'stage': 'collect'})
        save(attempt / 'measurements/status.json', {'status': 'failed_holding_mappings', 'error': 'NIC retry'})
        agents.observe(self.queue)
        messages = agents.conversations(self.queue, 'gpu')['events']
        self.assertEqual(len(messages), 1)
        self.assertIn('NIC retry', messages[0]['text'])


if __name__ == '__main__':
    unittest.main()
