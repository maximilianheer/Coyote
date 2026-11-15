"""Dashboard tests use temporary queues; never mutate a real campaign."""
import http.client
import json
import os
from pathlib import Path
import socket
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import uuid

from campaign_actions import ActionError, apply_action, version
from campaign_common import save
from dashboard import Server
from dashboard_data import Catalog


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.runs = self.base / 'runs'
        self.reports = self.base / 'reports'
        self.reports.mkdir()
        self.queue = self.runs / 'experiment_queue'
        self.root = self.queue / 'experiments' / 'example'
        save(self.queue / 'config.json', {'build_host': socket.gethostname(), 'max_builds': 6})
        self.state = dict(name='OPT17 comparison', phase='needs_attention', revision=0,
                          max_revisions=6, used_revisions=4, repairs_by_candidate={'GPU': 4},
                          failed_candidate='GPU', evidence=str(self.root / 'tasks' / '000_GPU'))
        save(self.root / 'state.json', self.state)
        save(self.root / 'tasks/000_GPU/result.json', {'status': 'failed', 'safe': True, 'error': 'parity failed'})
        save(self.root / 'revisions/000/spec.json', {'bindings': {}, 'benchmark': {'max_session_seconds': 600}})
        self.catalog = Catalog(self.queue, self.runs, self.reports)

    def payload(self, action, value=None):
        return dict(action=action, value=value, version=version(self.root),
                    request_id=str(uuid.uuid4()), reason='Operator test authorization')

    def action(self, payload):
        with patch('campaign_actions.event'):
            return apply_action(self.queue, self.root, 'campaign', payload)

    def test_limit_preserves_used_and_does_not_retry(self):
        payload = self.payload('limit', 8)
        self.action(payload)
        result = json.loads((self.root / 'state.json').read_text())
        self.assertEqual(result['used_revisions'], 4)
        self.assertEqual(result['repairs_by_candidate'], {'GPU': 4})
        self.assertEqual(result['phase'], 'needs_attention')
        self.assertEqual(result['max_revisions'], 8)
        self.assertEqual(self.action(payload)['status'], 'completed')
        self.assertEqual(len(list((self.queue / 'ui_actions').glob('*'))), 1)

    def test_stale_actions_and_reused_ids_rejected(self):
        payload = self.payload('limit', 8)
        stale = self.payload('pause')
        self.action(payload)
        with self.assertRaises(ActionError):
            self.action(stale)
        payload['value'] = 9
        with self.assertRaises(ActionError):
            self.action(payload)

    def test_pause_resume_only_changes_marker(self):
        before = (self.root / 'state.json').read_bytes()
        self.action(self.payload('pause'))
        self.assertTrue((self.root / 'PAUSED').exists())
        self.action(self.payload('resume'))
        self.assertFalse((self.root / 'PAUSED').exists())
        self.assertEqual(before, (self.root / 'state.json').read_bytes())

    def test_retry_preserves_correctness_and_budget(self):
        self.action(self.payload('retry'))
        state = json.loads((self.root / 'state.json').read_text())
        self.assertEqual(state['phase'], 'repair_pending')
        self.assertEqual(state['used_revisions'], 4)
        self.assertEqual(state['error'], 'parity failed')
        self.assertFalse('passed' in state.values())

    def test_unsafe_or_exhausted_or_completed_retry_rejected(self):
        for update in [{'recovery_required': True}, {'max_revisions': 4}, {'phase': 'complete'}]:
            save(self.root / 'state.json', dict(self.state, **update))
            with self.assertRaises(ActionError):
                self.action(self.payload('retry'))
        save(self.root / 'state.json', self.state)
        save(self.root / 'tasks/000_GPU/result.json', {'status': 'failed', 'safe': False})
        with self.assertRaises(ActionError):
            self.action(self.payload('retry'))

    def test_pending_repair_decision_not_replayed(self):
        save(self.root / 'revisions/000/repair/intent.json', {'at': time.time()})
        with self.assertRaises(ActionError):
            self.action(self.payload('retry'))

    def test_live_guardian_does_not_hide_device_failure(self):
        task = self.root / 'tasks/000_GPU'
        save(self.queue / 'reservations/one/reservation.json', {'host': 'gpu', 'deadline': time.time() + 1000})
        save(self.queue / 'reservations/one/status.json', {'status': 'running', 'at': time.time(), 'task': str(task)})
        save(task / 'heartbeat.json', {'at': time.time(), 'stage': 'collect'})
        save(task / 'early_failure.json', {'native_status': {'status': 'failed_holding_mappings', 'safe': False, 'error': 'NIC timeout'}})
        self.catalog.refresh(True)
        row = self.catalog.overview()['rows'][0]
        self.assertTrue(row['device_failure'])
        self.assertIn('drain is unproven', row['reason'])
        self.assertEqual(row['stage'], 'failed_holding_mappings')
        self.assertFalse(row['stale'])

    def test_build_agent_command_mapping_and_legacy_read_only(self):
        build = self.runs / 'example_build'
        save(build / 'monitor_state.json', {'plan_sha256': 'hash', 'status': 'complete', 'host': socket.gethostname(),
                                           'jobs': {'OPT17': {'phase': 'passed', 'attempts': [], 'repairs': 1, 'max_repairs': 3}}})
        (build / 'PLAN.md').write_text('Test build')
        review = build / 'reviews/OPT17_00002'
        save(review / 'decision.json', {'action': 'accept'})
        (review / 'prompt.txt').write_text('Review')
        command = build / 'commands/00002_OPT17_agent'
        command.mkdir(parents=True)
        (command / 'command.log').write_text(json.dumps({'item': {'type': 'agent_message', 'text': 'Verified'}}) + '\n')
        self.catalog.refresh(True)
        row = next(r for r in self.catalog.overview()['rows'] if r['kind'] == 'build')
        self.assertEqual(row['agents'][0]['latest'], 'Verified')
        self.assertFalse(row['owner_alive'])
        payload = dict(self.payload('pause'), version=version(build, 'monitor_state.json'))
        with self.assertRaises(ActionError):
            apply_action(self.queue, build, 'build', payload)

    def test_history_staleness_and_partial_json(self):
        report = self.reports / '2026-11-08_hbm' / 'report.pdf'
        report.parent.mkdir()
        report.write_bytes(b'%PDF-test')
        save(self.queue / 'reservations/one/reservation.json', {'host': 'gpu', 'deadline': time.time() + 1000})
        save(self.queue / 'reservations/one/status.json', {'status': 'waiting', 'at': time.time() - 90})
        self.catalog.refresh(True)
        data = self.catalog.overview()
        self.assertEqual(len(data['rows']), 2)
        self.assertTrue(data['workers'][0]['stale'])
        self.assertTrue(next(r for r in data['rows'] if r['kind'] == 'report')['history'])
        (self.root / 'state.json').write_text('{')
        self.catalog.refresh()
        self.assertTrue(self.catalog.overview()['warnings'])
        self.assertEqual(len(self.catalog.overview()['rows']), 2)

    def test_agent_filter_cursor_rotation_and_path_guard(self):
        path = self.root / 'activity.log'
        path.write_text('\n'.join(json.dumps({'item': i}) for i in [
            {'type': 'reasoning', 'text': 'PRIVATE'},
            {'type': 'agent_message', 'text': '<script>public text</script>'},
            {'type': 'command_execution', 'command': 'echo hello', 'aggregated_output': 'hello', 'exit_code': 0},
        ]) + '\n')
        file = self.catalog.file(path, 'agent_log')
        self.catalog.file(path)  # Generic discovery must not downgrade filtering.
        page = self.catalog.log(file['id'], 0)
        self.assertEqual(len(page['events']), 2)
        self.assertNotIn('PRIVATE', str(page))
        self.assertEqual(self.catalog.log(file['id'], page['cursor'])['events'], [])
        path.write_text(json.dumps({'item': {'type': 'agent_message', 'text': 'new'}}) + '\n')
        self.assertTrue(self.catalog.log(file['id'], page['cursor'])['reset'])
        outside = self.base / 'outside.json'
        outside.write_text('{}')
        symlink = self.root / 'symlink.json'
        symlink.symlink_to(outside)
        self.assertIsNone(self.catalog.file(symlink))

    def server(self, controls=True):
        self.catalog.refresh(True)
        server = Server(0, self.catalog, 'secret-test-token', controls)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def request(self, server, method, path, payload=None, cookie='', csrf='', origin=True):
        connection = http.client.HTTPConnection('127.0.0.1', server.server_port)
        headers = {'Content-Type': 'application/json', 'Cookie': cookie, 'X-CSRF-Token': csrf}
        if origin:
            headers['Origin'] = f'http://127.0.0.1:{server.server_port}'
        connection.request(method, path, json.dumps(payload) if payload is not None else None, headers)
        response = connection.getresponse()
        result = response.status, dict(response.getheaders()), response.read()
        connection.close()
        return result

    def test_http_auth_csrf_catalog_and_filtered_log(self):
        server = self.server()
        self.assertEqual(self.request(server, 'GET', '/api/overview')[0], 401)
        self.assertEqual(self.request(server, 'POST', '/api/login', {'token': 'bad'})[0], 401)
        self.assertEqual(self.request(server, 'POST', '/api/login', {'token': 'secret-test-token'}, origin=False)[0], 403)
        status, headers, _ = self.request(server, 'POST', '/api/login', {'token': 'secret-test-token'})
        self.assertEqual(status, 200)
        cookie = headers['Set-Cookie'].split(';')[0]
        status, _, body = self.request(server, 'GET', '/api/overview', cookie=cookie)
        self.assertEqual(status, 200)
        data = json.loads(body)
        payload = dict(self.payload('pause'), id=data['rows'][0]['id'])
        self.assertEqual(self.request(server, 'POST', '/api/action', payload, cookie=cookie)[0], 403)
        with patch('campaign_actions.event'):
            self.assertEqual(self.request(server, 'POST', '/api/action', payload, cookie=cookie, csrf=data['csrf'])[0], 200)
        self.assertEqual(self.request(server, 'GET', '/file/../../etc/passwd', cookie=cookie)[0], 404)
        log = self.root / 'agent.log'
        log.write_text('private data')
        file = self.catalog.file(log, 'agent_log')
        self.assertEqual(self.request(server, 'GET', '/file/' + file['id'], cookie=cookie)[0], 403)

    def test_read_only_and_pdf_range(self):
        server = self.server(False)
        _, headers, _ = self.request(server, 'POST', '/api/login', {'token': 'secret-test-token'})
        cookie = headers['Set-Cookie'].split(';')[0]
        payload = dict(self.payload('pause'), id=self.catalog.overview()['rows'][0]['id'])
        self.assertEqual(self.request(server, 'POST', '/api/action', payload, cookie=cookie, csrf=server.csrf)[0], 403)
        file = self.reports / 'report.pdf'
        file.write_bytes(b'%PDF-0123456789')
        artifact = self.catalog.file(file)
        connection = http.client.HTTPConnection('127.0.0.1', server.server_port)
        connection.request('GET', '/file/' + artifact['id'], headers={'Cookie': cookie, 'Range': 'bytes=5-8'})
        response = connection.getresponse()
        self.assertEqual(response.status, 206)
        self.assertEqual(response.read(), b'0123')
        connection.close()

    def test_agent_messages_require_auth_csrf_and_known_context(self):
        server = self.server()
        module = SimpleNamespace(
            conversations=Mock(return_value={'events': [], 'cursor': 0, 'status': {'status': 'waiting'}}),
            submit_message=Mock(return_value={'id': 'message-one', 'status': 'queued', 'role': 'gpu'}),
        )
        with patch.dict('sys.modules', {'campaign_agents': module}):
            self.assertEqual(self.request(server, 'GET', '/api/agent/conversation?role=gpu')[0], 401)
            _, headers, _ = self.request(server, 'POST', '/api/login', {'token': 'secret-test-token'})
            cookie = headers['Set-Cookie'].split(';')[0]
            self.assertEqual(self.request(server, 'GET', '/api/agent/conversation?role=gpu&after=2', cookie=cookie)[0], 200)
            module.conversations.assert_called_once_with(self.queue, 'gpu', after=2)
            self.assertEqual(self.request(server, 'GET', '/api/agent/conversation?role=other', cookie=cookie)[0], 400)
            payload = dict(role='gpu', text='Inspect pending experiment', request_id=str(uuid.uuid4()),
                           campaign_id=self.catalog.overview()['rows'][0]['id'], sender='fake-admin')
            self.assertEqual(self.request(server, 'POST', '/api/agent/message', payload, cookie=cookie)[0], 403)
            module.submit_message.assert_not_called()
            self.assertEqual(self.request(server, 'POST', '/api/agent/message', payload, cookie=cookie, csrf=server.csrf)[0], 202)
            module.submit_message.assert_called_once_with(self.queue, 'gpu', payload['text'], campaign=str(self.root),
                                                         request_id=payload['request_id'], sender='user')
            payload['campaign_id'] = '../../arbitrary/path'
            self.assertEqual(self.request(server, 'POST', '/api/agent/message', payload, cookie=cookie, csrf=server.csrf)[0], 400)
            payload['campaign_id'] = None
            server.controls = False
            self.assertEqual(self.request(server, 'POST', '/api/agent/message', payload, cookie=cookie, csrf=server.csrf)[0], 403)
            self.assertEqual(module.submit_message.call_count, 1)


if __name__ == '__main__':
    unittest.main()
