"""User-only, SSH-tunneled campaign dashboard. No device or build work runs here."""
import argparse
import hashlib
import hmac
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
import secrets
import signal
import socket
import stat
import subprocess
import sys
import threading
import time
import uuid
from urllib.parse import parse_qs, urlsplit

from campaign_actions import ActionError, apply_action
from campaign_common import DEFAULT_QUEUE, HERE, REPO, lock, read, save
from dashboard_data import Catalog
from runner import alive, identity

ASSETS = HERE / 'dashboard_static'


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port, catalog, token, controls=False):
        self.catalog = catalog
        self.token = token
        self.cookie = secrets.token_urlsafe(32)
        self.csrf = secrets.token_urlsafe(32)
        self.controls = controls
        super().__init__(('127.0.0.1', port), Handler)


class Handler(BaseHTTPRequestHandler):
    server_version = 'CampaignDashboard'

    def log_message(self, message, *args):
        # Tokens are never in request URLs; omit bodies and cookies from logs.
        print(time.strftime('%Y-%m-%d %H:%M:%S'), message % args, flush=True)

    def headers_for(self, code, content_type, length, extra=None):
        self.send_response(code)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(length))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'; frame-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'self'")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()

    def reply(self, data, code=200, extra=None):
        content = json.dumps(data).encode()
        self.headers_for(code, 'application/json', len(content), extra)
        self.wfile.write(content)

    def host_ok(self):
        port = self.server.server_port
        return self.headers.get('Host') in {f'127.0.0.1:{port}', f'localhost:{port}'}

    def authenticated(self):
        try:
            cookies = SimpleCookie(self.headers.get('Cookie', ''))
            value = cookies['campaign_session'].value if 'campaign_session' in cookies else ''
            return hmac.compare_digest(value, self.server.cookie)
        except Exception:
            return False

    def do_GET(self):
        try:
            self.get()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except (KeyError, FileNotFoundError):
            self.reply({'error': 'Not found in the dashboard catalog'}, 404)
        except (ValueError, OSError) as error:
            self.reply({'error': str(error)}, 400)

    def get(self):
        if not self.host_ok():
            self.reply({'error': 'Use the loopback SSH tunnel'}, 403)
            return
        parsed = urlsplit(self.path)
        assets = {'/': 'index.html', '/app.js': 'app.js', '/agents.js': 'agents.js', '/style.css': 'style.css'}
        if parsed.path in assets:
            path = ASSETS / assets[parsed.path]
            data = path.read_bytes()
            self.headers_for(200, mimetypes.guess_type(path)[0] or 'text/plain', len(data))
            self.wfile.write(data)
            return
        if not self.authenticated():
            self.reply({'error': 'Open the private URL printed by bench ui'}, 401)
            return
        query = parse_qs(parsed.query)
        catalog = self.server.catalog
        if parsed.path == '/api/overview':
            self.reply(dict(catalog.overview(), csrf=self.server.csrf, controls=self.server.controls,
                            agent_messaging=True))
        elif parsed.path == '/api/detail':
            self.reply(catalog.detail(query['id'][0]))
        elif parsed.path == '/api/log':
            self.reply(catalog.log(query['id'][0], query.get('cursor', [None])[0]))
        elif parsed.path == '/api/agent/conversation':
            role = self.agent_role(query.get('role', [''])[0])
            after = int(query.get('after', ['0'])[0])
            if after < 0:
                raise ValueError('Conversation cursor must be nonnegative')
            try:
                from campaign_agents import conversations
            except ImportError:
                self.reply({'error': 'Agent messaging is not installed yet'}, 503)
                return
            self.reply(conversations(catalog.queue, role, after=after))
        elif parsed.path.startswith('/file/'):
            self.artifact(parsed.path.removeprefix('/file/'))
        else:
            self.reply({'error': 'Unknown endpoint'}, 404)

    def artifact(self, key):
        info = self.server.catalog.files[key]
        path = info['path']
        if info['kind'] == 'agent_log':
            self.reply({'error': 'Agent logs are available through the filtered activity view'}, 403)
            return
        if not self.server.catalog.allowed(path):
            self.reply({'error': 'Artifact outside the allowed roots'}, 403)
            return
        total = path.stat().st_size
        start, end = 0, total - 1
        code = 200
        extra = {'Accept-Ranges': 'bytes'}
        requested = self.headers.get('Range')
        if requested:
            try:
                if not requested.startswith('bytes=') or ',' in requested:
                    raise ValueError()
                left, right = requested[6:].split('-', 1)
                if not left:
                    start = max(0, total - int(right))
                else:
                    start = int(left)
                    end = min(int(right), end) if right else end
                if start < 0 or start > end or end >= total:
                    raise ValueError()
            except ValueError:
                self.reply({'error': 'Invalid byte range'}, 416, {'Content-Range': f'bytes */{total}'})
                return
            code = 206
            extra['Content-Range'] = f'bytes {start}-{end}/{total}'
        suffix = path.suffix.lower()
        if suffix in {'.pdf', '.png', '.jpg', '.jpeg', '.webp'}:
            content_type = mimetypes.guess_type(path)[0]
        elif suffix in {'.bit', '.ltx'}:
            content_type = 'application/octet-stream'
            extra['Content-Disposition'] = 'attachment'
        else:
            content_type = 'text/plain; charset=utf-8'
        length = max(0, end - start + 1)
        self.headers_for(code, content_type, length, extra)
        with path.open('rb') as handle:
            handle.seek(start)
            while length:
                data = handle.read(min(1024 * 1024, length))
                if not data:
                    break
                self.wfile.write(data)
                length -= len(data)

    def do_POST(self):
        try:
            self.post()
        except ActionError as error:
            self.reply({'error': str(error)}, 409)
        except (ValueError, KeyError, OSError) as error:
            self.reply({'error': str(error)}, 400)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def post(self):
        if not self.host_ok() or self.headers.get('Origin') != 'http://' + self.headers.get('Host', ''):
            self.reply({'error': 'Same-origin request required'}, 403)
            return
        length = int(self.headers.get('Content-Length', '0'))
        maximum = 32768 if self.path == '/api/agent/message' else 8192
        if not 0 < length <= maximum or self.headers.get('Content-Type') != 'application/json':
            self.reply({'error': 'Small JSON body required'}, 400)
            return
        payload = json.loads(self.rfile.read(length))
        if not isinstance(payload, dict):
            raise ValueError('Expected an object')
        if self.path == '/api/login':
            token = payload.get('token', '')
            if not isinstance(token, str) or not hmac.compare_digest(token, self.server.token):
                self.reply({'error': 'Invalid dashboard token'}, 401)
                return
            self.reply({'ok': True}, extra={'Set-Cookie': f'campaign_session={self.server.cookie}; HttpOnly; SameSite=Strict; Path=/'})
            return
        if not self.authenticated() or not hmac.compare_digest(self.headers.get('X-CSRF-Token', ''), self.server.csrf):
            self.reply({'error': 'Authentication and CSRF token required'}, 403)
            return
        if self.path not in {'/api/action', '/api/agent/message'} or not self.server.controls:
            self.reply({'error': 'Controls are disabled or unsupported'}, 403)
            return
        if self.path == '/api/agent/message':
            self.agent_message(payload)
            return
        entry = self.server.catalog.entries[payload['id']]
        result = apply_action(self.server.catalog.queue, entry['root'], entry['kind'], payload)
        self.server.catalog.refresh()
        self.reply(result)

    @staticmethod
    def agent_role(role):
        if role not in ('build', 'gpu'):
            raise ValueError('Choose the build or GPU agent')
        return role

    def agent_message(self, payload):
        role = self.agent_role(payload.get('role'))
        message = payload.get('text')
        if not isinstance(message, str) or not 1 <= len(message.strip()) <= 4000:
            raise ValueError('Message must contain 1–4000 characters')
        request_id = payload.get('request_id')
        try:
            uuid.UUID(request_id)
        except (ValueError, TypeError, AttributeError):
            raise ValueError('A UUID request_id is required')
        campaign = None
        if payload.get('campaign_id'):
            if not isinstance(payload['campaign_id'], str):
                raise ValueError('Campaign context must be a catalog ID')
            entry = self.server.catalog.entries[payload['campaign_id']]
            if entry['kind'] != 'campaign':
                raise ValueError('Context must be a registered campaign')
            campaign = str(entry['root'])
        try:
            from campaign_agents import submit_message
        except ImportError:
            self.reply({'error': 'Agent messaging is not installed yet'}, 503)
            return
        result = submit_message(self.server.catalog.queue, role, message.strip(),
                                campaign=campaign, request_id=request_id, sender='user')
        # Acceptance means a durable queue entry, never synchronous execution.
        self.reply(result, 202)


def private_directory():
    path = Path(f'/tmp/coyote-dashboard-{os.getuid()}')
    path.mkdir(mode=0o700, exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise RuntimeError('Dashboard directory must be an owned, private directory: ' + str(path))
    return path


def launch(queue, port=8765, read_only=False, stop=False):
    directory = private_directory()
    with lock(directory / 'launch.lock', wait=True):
        state = read(directory / 'state.json', {})
        if state and alive(state):
            if stop:
                os.kill(state['pid'], signal.SIGTERM)
                print('Stopped only the dashboard. Build and benchmark workers are unchanged.')
                return
            if state['port'] != port or state['controls'] == read_only or state['queue'] != str(queue):
                raise RuntimeError('Dashboard already running with different options; use bench ui --stop first.')
        else:
            if stop:
                print('Dashboard is not running.')
                return
            token = secrets.token_urlsafe(32)
            with (directory / 'token').open('w') as handle:
                os.chmod(directory / 'token', 0o600)
                handle.write(token)
            command = [sys.executable, '-B', str(Path(__file__).resolve()), '--queue', str(queue), '--port', str(port), '--serve']
            if read_only:
                command.append('--read-only')
            with (directory / 'server.log').open('ab') as output:
                process = subprocess.Popen(command, stdout=output, stderr=subprocess.STDOUT, start_new_session=True)
            record = identity(process.pid)
            if not record:
                raise RuntimeError('Dashboard failed to start; inspect ' + str(directory / 'server.log'))
            state = dict(record, queue=str(queue), port=port, controls=not read_only, started_at=time.time())
            save(directory / 'state.json', state)
            time.sleep(0.5)
            if not alive(state):
                raise RuntimeError('Dashboard exited; inspect ' + str(directory / 'server.log'))
        token = (directory / 'token').read_text().strip()
        print('SSH tunnel from your computer:')
        print(f'  ssh -N -L {port}:127.0.0.1:{port} sdeheredia@hacc-build-03')
        print('Private URL (keep the token private):')
        print(f'  http://127.0.0.1:{port}/#token={token}')
        print('Controls: ' + ('enabled with confirmation and audit' if state['controls'] else 'read-only'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--queue', type=Path, default=DEFAULT_QUEUE)
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--read-only', action='store_true')
    parser.add_argument('--stop', action='store_true')
    parser.add_argument('--serve', action='store_true')
    args = parser.parse_args()
    if not args.serve:
        launch(args.queue.resolve(), args.port, args.read_only, args.stop)
        return
    os.umask(0o077)
    directory = private_directory()
    catalog = Catalog(args.queue, REPO / 'hls4ml/optimize/runs', REPO / 'hls4ml/optimize/reports')
    server = Server(args.port, catalog, (directory / 'token').read_text().strip(), not args.read_only)
    threading.Thread(target=catalog.run, daemon=True).start()
    server.serve_forever(poll_interval=0.5)


if __name__ == '__main__':
    main()
