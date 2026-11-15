"""Device-free regression checks for the shared-home Codex handoff wrappers."""

import os
from pathlib import Path
import socket
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

import codex_host_handoff as handoff


class HostHandoffTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='codex-handoff-test-')
        self.root = Path(self.temporary.name)
        self.codex_home = self.root / 'codex'
        self.codex_home.mkdir()
        self.server = dict(pid=123, start_ticks='456', socket=str(self.root / 'server.sock'))

    def tearDown(self):
        self.temporary.cleanup()

    def test_reconnect_restores_link_without_duplicate_start(self):
        history = self.codex_home / 'session-history'
        history.write_text('preserve shared conversations')
        native = Mock(return_value=subprocess.CompletedProcess([], 0, '{}', ''))
        handoff.ensure_local_server(self.codex_home, discover=lambda: [self.server],
                                    run=native, record=lambda message: None)
        public = self.codex_home / 'app-server-control/app-server-control.sock'
        self.assertEqual(os.readlink(public), self.server['socket'])
        self.assertEqual(native.call_args.args[0], ['codex', 'app-server', 'daemon', 'version'])
        self.assertEqual(native.call_count, 1)
        self.assertEqual(history.read_text(), 'preserve shared conversations')

    def test_non_symlink_is_preserved(self):
        directory = self.codex_home / 'app-server-control'
        directory.mkdir()
        public = directory / 'app-server-control.sock'
        public.write_text('unexpected file')
        with self.assertRaisesRegex(RuntimeError, 'non-symlink'):
            handoff.repair_link(self.codex_home, self.server['socket'])
        self.assertEqual(public.read_text(), 'unexpected file')

    def test_ambiguous_or_unhealthy_daemon_is_not_restarted(self):
        native = Mock(return_value=subprocess.CompletedProcess([], 1, '', 'bad handshake'))
        with self.assertRaisesRegex(RuntimeError, 'Multiple local'):
            handoff.ensure_local_server(self.codex_home, discover=lambda: [self.server, self.server], run=native)
        native.assert_not_called()
        with self.assertRaisesRegex(RuntimeError, 'handshake failed'):
            handoff.ensure_local_server(self.codex_home, discover=lambda: [self.server], run=native)
        self.assertEqual(native.call_count, 1)

    def test_start_only_when_no_local_server_exists(self):
        discovery = Mock(side_effect=[[], [self.server]])
        native = Mock(return_value=subprocess.CompletedProcess([], 0))
        handoff.ensure_local_server(self.codex_home, discover=discovery, run=native)
        self.assertEqual(native.call_args.args[0], ['codex', 'app-server', 'daemon', 'start'])

    def test_discovery_distinguishes_managed_server_from_updater(self):
        proc = self.root / 'proc'
        (proc / 'net').mkdir(parents=True)
        runtime = Path('/tmp') / f'codex-daemon-{os.getuid()}'
        runtime.mkdir(mode=0o700, exist_ok=True)
        endpoint = runtime / ('test-' + self.root.name)
        listener = socket.socket(socket.AF_UNIX)
        try:
            listener.bind(str(endpoint))
            listener.listen()
            (proc / 'net/unix').write_text(
                'Num RefCount Protocol Flags Type St Inode Path\n'
                f'0: 2 0 00010000 0001 01 123 {endpoint}\n')
            for pid, arguments in [(101, ['codex', 'app-server', '--listen', 'unix://', '--managed-daemon']),
                                   (102, ['codex', 'app-server', 'daemon', 'pid-update-loop'])]:
                process = proc / str(pid)
                (process / 'fd').mkdir(parents=True)
                (process / 'cmdline').write_bytes(b'\0'.join(arg.encode() for arg in arguments))
                fields = ['S', '1'] + ['0'] * 17 + ['999']
                (process / 'stat').write_text(f'{pid} (codex) ' + ' '.join(fields))
                (process / 'fd/9').symlink_to('socket:[123]')
            result = handoff.local_daemons(proc)
            self.assertEqual(result, [dict(pid=101, start_ticks='999', socket=str(endpoint))])
        finally:
            listener.close()
            endpoint.unlink(missing_ok=True)

    def test_down_uses_native_graceful_stop(self):
        with patch('sys.argv', ['handoff', 'down']), \
             patch.dict(os.environ, {'CODEX_HOME': str(self.codex_home)}), \
             patch.object(handoff, 'local_daemons', return_value=[self.server]), \
             patch.object(handoff.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0)) as native:
            self.assertEqual(handoff.main(), 0)
            native.assert_called_once_with(['codex', 'app-server', 'daemon', 'stop'])


if __name__ == '__main__':
    unittest.main()
