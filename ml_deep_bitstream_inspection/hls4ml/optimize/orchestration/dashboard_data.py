"""Read-only, bounded adapters for live orchestration and historical artifacts."""
import hashlib
import json
import os
from pathlib import Path
import socket
import threading
import time

from campaign_actions import retry_problem, version
from bench_admission import resolve_admission
from runner import alive

DONE = {'complete', 'complete_provisional', 'passed', 'accepted', 'cancelled', 'superseded', 'archive'}
PRUNE = {'snapshot', 'snapshots', 'bundle', 'candidate', 'input', 'source', 'sources',
         'engine', 'firmware', 'work', 'hw', 'sw', 'native_build', '.git', '.venv',
         'venv', '__pycache__', 'jobs', 'checkpoints', 'bitstreams', 'ui_actions', 'ip', 'sim', 'syn'}
EXTENSIONS = {'.pdf', '.png', '.jpg', '.jpeg', '.webp', '.csv', '.json', '.jsonl',
              '.txt', '.md', '.rpt', '.log', '.bit', '.ltx'}


def identifier(path, suffix=''):
    return hashlib.sha256((str(path) + ':' + suffix).encode()).hexdigest()[:24]


def mtime(path):
    try:
        return path.stat().st_mtime
    except OSError:
        return 0


class Catalog:
    def __init__(self, queue, runs, reports):
        self.queue = Path(queue).resolve()
        self.runs = Path(runs).resolve()
        self.reports = Path(reports).resolve()
        self.roots = (self.runs, self.reports)
        self.mutex = threading.RLock()
        self.cache = {}
        self.entries = {}
        self.files = {}
        self.latest = dict(rows=[], workers=[], agents=[], indexing=True, warnings=[])
        self.discovered_at = 0
        self.discovery_error = ''
        self.read_errors = {}
        self.excerpts = {}
        self.stop = threading.Event()

    def allowed(self, path):
        resolved = Path(path).resolve()
        return any(resolved.is_relative_to(root) for root in self.roots)

    def read(self, path):
        path = Path(path)
        try:
            stat = path.stat()
            if stat.st_size > 16 * 1024 * 1024:
                return {}
            signature = (stat.st_mtime_ns, stat.st_size)
            previous = self.cache.get(path)
            if previous and previous[0] == signature:
                return previous[1]
            value = json.loads(path.read_text())
            if not isinstance(value, dict):
                return {}
            self.read_errors.pop(path, None)
            self.cache[path] = (signature, value)
            return value
        except (OSError, ValueError) as error:
            if path in self.cache:
                self.read_errors[path] = str(error)
            # Retain the last good value during an NFS write, but expose staleness.
            return self.cache.get(path, (None, {}))[1]

    def shallow(self, root, depth=2):
        pending = [(root, 0)]
        visited = 0
        while pending and visited < 4000:
            current, level = pending.pop()
            visited += 1
            try:
                with os.scandir(current) as items:
                    for item in items:
                        if item.is_symlink():
                            continue
                        path = Path(item.path)
                        if item.is_file(follow_symlinks=False):
                            yield path
                        elif level < depth and item.name not in PRUNE and not item.name.startswith('.'):
                            pending.append((path, level + 1))
            except OSError:
                continue

    def file(self, path, kind='artifact'):
        path = Path(path)
        if path.suffix.lower() not in EXTENSIONS or not self.allowed(path) or not path.is_file():
            return None
        key = identifier(path.resolve())
        if self.files.get(key, {}).get('kind') == 'agent_log':
            kind = 'agent_log'
        self.files[key] = dict(path=path.resolve(), kind=kind)
        return dict(id=key, name=path.name, path=str(path), kind=kind, modified=mtime(path))

    def add(self, entries, path, kind, **extra):
        if self.allowed(path):
            key = identifier(path, kind + str(extra.get('job', '')))
            entries[key] = dict(id=key, root=path, kind=kind, **extra)

    def discover(self):
        entries = {}
        for root in sorted((self.queue / 'experiments').glob('*')):
            if not (root / 'state.json').is_file():
                continue
            self.add(entries, root, 'campaign')
            for monitor in root.glob('revisions/*/builds/*/monitor_state.json'):
                state = self.read(monitor)
                for job in state.get('jobs', {}):
                    self.add(entries, monitor.parent, 'build', job=job, parent=root)
        for root in sorted((self.queue / 'preparations').glob('*')):
            if (root / 'state.json').is_file():
                self.add(entries, root, 'preparation')
        # Legacy controllers and report packages are discovered without entering
        # generated source, synthesis, checkpoint or attempt work trees.
        for root in sorted(self.runs.iterdir()):
            if not root.is_dir() or root == self.queue or root.is_symlink():
                continue
            found = False
            for path in self.shallow(root, 3):
                if path.name == 'monitor_state.json':
                    state = self.read(path)
                    if state.get('plan_sha256') and isinstance(state.get('jobs'), dict):
                        for job in state['jobs']:
                            self.add(entries, path.parent, 'build', job=job)
                    else:
                        self.add(entries, path.parent, 'archive')
                    found = True
                elif path.name == 'definition.json' and (path.parent / 'state.json').exists():
                    self.add(entries, path.parent, 'benchmark')
                    found = True
                elif path.name == 'campaign_outcome.json':
                    self.add(entries, path.parent, 'archive', category='benchmarks')
                    found = True
            if not found:
                self.add(entries, root, 'archive')
        for path in self.shallow(self.reports, 3):
            if path.suffix.lower() == '.pdf' and not {'figures', 'plots', 'images'}.intersection(path.relative_to(self.reports).parts[:-1]):
                self.add(entries, path, 'report')
        self.entries = entries
        self.discovered_at = time.time()

    def worker_records(self):
        workers = []
        for path in sorted((self.queue / 'reservations').glob('*/reservation.json')):
            spec = self.read(path)
            status = self.read(path.parent / 'status.json')
            task = Path(status['task']) if status.get('task') else None
            heartbeat = self.read(task / 'heartbeat.json') if task else {}
            at = heartbeat.get('at', status.get('at', spec.get('started_at', 0)))
            state = status.get('status', 'starting')
            expired = spec.get('deadline', 0) <= time.time()
            failure = self.read(task / 'early_failure.json').get('native_status', {}) if task else {}
            workers.append(dict(id=path.parent.name, host=spec.get('host'), status=state,
                                deadline=spec.get('deadline'), cleanup_at=spec.get('deadline', 0) - spec.get('cleanup_seconds', 900),
                                heartbeat=at, stale=state not in {'stopped', 'exited'} and time.time() - at > 60,
                                expired=expired, task=str(task) if task else None,
                                stage=failure.get('status', heartbeat.get('stage')),
                                device_failure=bool(failure)))
        return workers

    def agents(self, root, kind, job=None):
        directories = []
        if kind == 'campaign':
            directories += list(root.glob('revisions/*/repair')) + list(root.glob('revisions/*/review'))
            directories += list(root.glob('tasks/*/early_diagnosis'))
            directories += list(root.glob('recovery_followups/*/agent')) + list(root.glob('recovery_followups/*/review'))
            directories += list(root.glob('recovery_followups/user_only_revision/*/review'))
        elif kind == 'preparation':
            directories = [root / 'agent']
        elif kind == 'build':
            directories = list((root / 'reviews').glob((job + '_*') if job else '*'))
        records = []
        for directory in sorted(directories):
            launch = self.read(directory / 'launch.json')
            intent = self.read(directory / 'intent.json')
            decision = self.read(directory / 'decision.json')
            log = directory / 'runner/command.log'
            if not log.exists():
                log = directory / 'command.log'
            if kind == 'build':
                # Buildctl stores agent prompts under reviews and command output
                # under commands, sharing the same monotonically assigned sequence.
                job, sequence = directory.name.rsplit('_', 1)
                command = root / 'commands' / f'{sequence}_{job}_agent'
                log = command / 'command.log'
                launch = self.read(command / 'identity.json')
                intent = {'host': self.read(root / 'monitor_state.json').get('host')}
            if not launch and not decision and not log.exists():
                continue
            active = bool(launch and intent.get('host') == socket.gethostname() and alive(launch))
            state = 'working' if active else ('finished' if decision else 'unconfirmed')
            prompt = self.file(directory / 'prompt.txt', 'prompt')
            log_file = self.file(log, 'agent_log')
            excerpt = ''
            if log_file:
                signature = (mtime(log), log.stat().st_size)
                cached = self.excerpts.get(log)
                if cached and cached[0] == signature:
                    page = cached[1]
                else:
                    page = self.log(log_file['id'], None, 32768)
                    self.excerpts[log] = (signature, page)
                messages = [item['text'] for item in page['events'] if item['type'] == 'message']
                excerpt = messages[-1][-1500:] if messages else ''
            records.append(dict(id=identifier(directory), name=str(directory.relative_to(root)),
                                status=state, active=active, updated=mtime(log), prompt=prompt,
                                log=log_file, decision=decision, latest=excerpt))
        return records

    def row(self, entry, workers):
        root, kind = entry['root'], entry['kind']
        row = dict(id=entry['id'], name=root.name, root=str(root), kind=kind,
                   category='builds', status='archive', history=True, stage='', reason='',
                   modified=mtime(root), paused=(root / 'PAUSED').exists(),
                   used=None, limit=None, control_kind=None, version=None, agents=[],
                   admission='unknown', completed=0, total=None, error='')
        if kind == 'campaign':
            state = self.read(root / 'state.json')
            revision = root / 'revisions' / f"{state.get('revision', 0):03d}"
            spec = self.read(revision / 'spec.json')
            row.update(name=state.get('name', root.name), category='benchmarks' if spec.get('benchmark') else 'builds',
                       status=state.get('phase', 'unknown'), used=state.get('used_revisions'), limit=state.get('max_revisions'),
                       revision=state.get('revision'), error=state.get('error', ''),
                       completed=sum(x == 'passed' for x in state.get('sessions', {}).values()),
                       modified=mtime(root / 'state.json'), control_kind='campaign')
            if state.get('superseded_by'):
                row.update(status='superseded', reason='Replaced by ' + Path(state['superseded_by']).name)
            if state.get('benchmark_run'):
                run = Path(state['benchmark_run'])
                definition = self.read(run / 'definition.json')
                row['variants'] = [v['id'] for v in definition.get('variants', [])]
                row['total'] = len(self.read(run / 'state.json').get('sessions', []))
                row['admission'] = (resolve_admission(run) or definition.get('report', {})).get('scientific_admission', 'unclassified')
            if state.get('recovery_required'):
                row['reason'] = 'Device recovery required; benchmark dispatch is quarantined.'
            elif row['status'] == 'repair_pending':
                row['reason'] = f"Waiting for repair · {row['used']}/{row['limit']} corrective attempts used"
            elif row['status'] == 'needs_attention':
                row['reason'] = row['error'] or 'Coordinator needs attention; inspect the failure evidence.'
            active = next((w for w in reversed(workers) if w['task'] and
                           Path(w['task']).is_relative_to(root) and not w['expired'] and w['status'] == 'running'), None)
            if active:
                row.update(stage=active['stage'] or 'Starting session', worker=active['id'],
                           heartbeat=active['heartbeat'], stale=active['stale'])
                row['reason'] = ('Worker heartbeat is stale; activity unconfirmed.' if active['stale'] else
                                 Path(active['task']).name + ' · ' + row['stage'])
            elif row['status'] == 'ready' and not row['reason']:
                available = next((w for w in reversed(workers) if not w['expired'] and not w['stale'] and w['status'] != 'stopped'), None)
                if not available:
                    row['reason'] = 'Waiting for a booked GPU worker.'
                elif time.time() + spec.get('benchmark', {}).get('max_session_seconds', 0) >= available['cleanup_at']:
                    row['reason'] = 'Waiting for a booking with enough time for this session and cleanup.'
                else:
                    row['reason'] = 'Waiting for dispatch or a resource lease; exact blocker not recorded.'
            if active:
                task = Path(active['task'])
                failure = self.read(task / 'early_failure.json').get('native_status', {})
                if str(failure.get('status', '')).startswith(('failed', 'unsafe')):
                    row['reason'] = 'Device task failed: ' + str(failure.get('error', failure['status']))
                    row['stage'] = failure['status']
                    row['device_failure'] = True
                    if failure.get('safe') is False:
                        row['reason'] += ' · Mappings retained; drain is unproven. A live worker is not measurement progress.'
            row['retry_problem'] = retry_problem(root, state) if state else 'State unavailable'
        elif kind == 'build':
            state = self.read(root / 'monitor_state.json')
            job = state.get('jobs', {}).get(entry['job'], {})
            row.update(name=entry['job'], status=job.get('phase', 'unknown'),
                       used=job.get('repairs'), limit=job.get('max_repairs'),
                       modified=mtime(root / 'monitor_state.json'), host=state.get('host'),
                       control_kind='build' if state.get('plan_sha256') else None,
                       reason=job.get('error', job.get('reason', '')), attempts=len(job.get('attempts', [])))
            process = job.get('command', {}).get('identity') or {}
            row['owner_alive'] = bool(state.get('host') == socket.gethostname() and process and alive(process))
            if row['status'] in {'build', 'validate', 'verify'} and not row['owner_alive']:
                row['reason'] = 'Recorded stage has no confirmed live local runner. ' + row['reason']
            if entry.get('parent'):
                row['parent'] = identifier(entry['parent'], 'campaign')
            row['admission'] = 'Build accepted; board validation is separate' if row['status'] == 'passed' else 'Not build-accepted'
        elif kind == 'preparation':
            state = self.read(root / 'state.json')
            row.update(status=state.get('phase', 'unknown'), reason=state.get('error', ''),
                       modified=mtime(root / 'state.json'), name='Preparation · ' + root.name)
            if state.get('superseded_by'):
                row.update(status='superseded', reason='Follow-up preparation queued')
        elif kind == 'benchmark':
            state = self.read(root / 'state.json')
            spec = self.read(root / 'definition.json')
            row.update(category='benchmarks', name=spec.get('name', root.name),
                       status=state.get('status', 'unknown'), admission=(resolve_admission(root) or spec.get('report', {})).get('scientific_admission', 'unclassified'),
                       modified=mtime(root / 'state.json'))
        elif kind == 'report':
            row.update(category='benchmarks', name=root.stem, report=self.file(root), reason='Existing report · original date and qualifications preserved')
        else:
            row.update(category=entry.get('category', 'builds'), reason='Historical archive · controller format not normalized; read-only')
        row['agents'] = self.agents(root, kind, entry.get('job'))
        row['agent_activity'] = next((a['latest'] or a['name'] for a in reversed(row['agents']) if a['active']), '')
        row['history'] = row['status'] in DONE
        if row['paused']:
            row['reason'] = 'Dispatch paused; active work is allowed to finish. ' + row['reason']
        if row['control_kind']:
            try:
                row['version'] = version(root, 'monitor_state.json' if kind == 'build' else 'state.json')
            except (OSError, ValueError):
                row['control_kind'] = None
        return row

    def refresh(self, discover=False):
        with self.mutex:
            try:
                if discover or time.time() - self.discovered_at >= 60:
                    self.discover()
                workers = self.worker_records()
                rows = []
                warnings = []
                for entry in list(self.entries.values()):
                    try:
                        rows.append(self.row(entry, workers))
                    except (OSError, ValueError, KeyError, TypeError) as error:
                        warnings.append(entry['root'].name + ': ' + str(error))
                rows.sort(key=lambda item: item['modified'], reverse=True)
                agents = [dict(a, campaign=row['id']) for row in rows for a in row['agents'] if a['active']]
                self.latest = dict(rows=rows, workers=workers, agents=agents, updated_at=time.time(),
                                   discovered_at=self.discovered_at, indexing=False, warnings=warnings + [str(p) + ': retained last good JSON; ' + e for p, e in self.read_errors.items()],
                                   max_builds=self.read(self.queue / 'config.json').get('max_builds', 6),
                                   build_observations=sum(row['kind'] == 'build' and row['status'] in {'build', 'validate', 'verify'} for row in rows),
                                   build_confirmed=sum(row.get('owner_alive', False) and row['status'] in {'build', 'validate', 'verify'} for row in rows))
            except OSError as error:
                self.latest['warnings'] = [str(error)]

    def run(self):
        while not self.stop.is_set():
            self.refresh()
            self.stop.wait(5)

    def overview(self):
        # Publish complete snapshots atomically; NFS discovery must not block readers.
        return self.latest

    def detail(self, key):
        with self.mutex:
            entry = self.entries[key]
            row = next(item for item in self.latest['rows'] if item['id'] == key)
            root = entry['root']
            attempts, artifacts = [], []
            progress = []
            if entry['kind'] in {'campaign', 'build'}:
                for receipt in sorted((self.queue / 'ui_actions').glob('*.json'), key=mtime, reverse=True)[:200]:
                    action = self.read(receipt)
                    signature = action.get('signature', [])
                    if len(signature) >= 4 and signature[0] == str(root):
                        attempts.append(dict(name='Operator action: ' + signature[1], status=action.get('status', 'unknown'),
                                             started=action.get('at'), error=signature[3], evidence=self.file(receipt)))
            directories = [root.parent] if entry['kind'] == 'report' else [root]
            if entry['kind'] == 'campaign':
                active = next((w for w in reversed(self.latest['workers']) if w.get('task') and
                               Path(w['task']).is_relative_to(root) and not w['expired'] and w['status'] == 'running'), None)
                if active:
                    from campaign_progress import task_progress
                    progress = task_progress(Path(active['task']))
                for revision in sorted((root / 'revisions').glob('*')):
                    state = self.read(revision / 'spec.json')
                    attempts.append(dict(name='Revision ' + revision.name, status='source revision',
                                         evidence=self.file(revision / 'ancestry.json')))
                    for claim_file in sorted((root / 'tasks').glob(revision.name + '_*/claim.json')):
                        claim = self.read(claim_file)
                        attempt = Path(claim.get('attempt', '/missing'))
                        if not self.allowed(attempt):
                            continue
                        status = self.read(attempt / 'status.json')
                        result = self.read(claim_file.parent / 'result.json')
                        attempts.append(dict(name=claim_file.parent.name, status=status.get('stage', status.get('status', 'unconfirmed')),
                                             safe=result.get('safe', status.get('safe')), error=status.get('error'),
                                             started=claim.get('at'), evidence=self.file(attempt / 'status.json')))
                        directories.append(attempt)
                state = self.read(root / 'state.json')
                for name in ['report', 'recovery_action']:
                    if state.get(name) and self.allowed(state[name]):
                        path = Path(state[name])
                        directories.append(path.parent if path.is_file() else path)
            elif entry['kind'] == 'build':
                job = self.read(root / 'monitor_state.json').get('jobs', {}).get(entry['job'], {})
                for attempt in job.get('attempts', []):
                    path = Path(attempt['path'])
                    if not self.allowed(path):
                        continue
                    attempts.append(dict(name='Attempt ' + str(attempt['number']), status=attempt.get('status', 'unknown'),
                                         started=attempt.get('started_at'), error=attempt.get('hypothesis'), evidence=self.file(path / 'work/verification.json')))
                    directories.append(path / 'work')
                    directories.append(path)
                command = job.get('command', {}).get('directory')
                if command and self.allowed(command):
                    directories.append(Path(command))
                manifest = self.read(root / 'artifact_manifest.json').get(entry['job'], {})
                for item in manifest.get('files', {}).values():
                    path = Path(item['path'])
                    if not path.is_absolute():
                        path = root / path
                    artifact = self.file(path)
                    if artifact:
                        artifacts.append(artifact)
            elif entry['kind'] == 'benchmark':
                for path in sorted(root.glob('sessions/*/attempt_*/status.json')):
                    state = self.read(path)
                    attempts.append(dict(name=str(path.parent.relative_to(root)), status=state.get('status', 'unknown'),
                                         error=state.get('error'), evidence=self.file(path)))
                    directories.append(path.parent)
            directories = list(dict.fromkeys(reversed(directories)))
            for directory in directories:
                for path in self.shallow(directory, 2):
                    # Agent JSONL must be rendered as public activity, never as
                    # arbitrary raw reasoning events. Agent logs have own tab.
                    if path.name == 'command.log' and any(x in path.parts for x in ['repair', 'review', 'agent', 'reviews', 'early_diagnosis']):
                        continue
                    if path.name == 'command.log' and path.parent.name.endswith('_agent'):
                        continue
                    artifact = self.file(path)
                    if artifact:
                        artifacts.append(artifact)
                    if len(artifacts) >= 600:
                        break
                if len(artifacts) >= 600:
                    break
            unique = {a['id']: a for a in artifacts}
            statistics = []
            for artifact in unique.values():
                path = Path(artifact['path'])
                if path.name == 'statistics.json' and path.stat().st_size < 5 * 1024 * 1024:
                    try:
                        values = json.loads(path.read_text())
                        if isinstance(values, list):
                            statistics.extend(dict(value, evidence=artifact['id']) for value in values[:200]
                                              if isinstance(value, dict) and {'variant', 'metric', 'median', 'unit'} <= value.keys())
                    except (OSError, ValueError):
                        pass
            return dict(row=row, attempts=attempts, artifacts=list(unique.values()), artifact_limit=600, progress=progress, statistics=statistics[:200])

    def log(self, key, cursor=None, size=262144):
        info = self.files[key]
        path = info['path']
        if not self.allowed(path):
            raise ValueError('Artifact moved outside the catalog')
        size = max(1024, min(size, 262144))
        total = path.stat().st_size
        reset = cursor is not None and int(cursor) > total
        if reset:
            cursor = 0
        start = max(0, total - size) if cursor is None else max(0, min(int(cursor), total))
        with path.open('rb') as handle:
            handle.seek(start)
            data = handle.read(size)
        skip = 0
        if start and cursor is None:
            skip = data.find(b'\n') + 1
        complete = data.rfind(b'\n') + 1
        if not complete:
            return dict(events=[], cursor=start + len(data) if len(data) == size else start,
                        start=start, total=total, truncated=bool(data), updated=mtime(path))
        events = []
        for line in data[skip:complete].decode(errors='replace').splitlines():
            if info['kind'] != 'agent_log':
                events.append(dict(type='output', text=line[:24000]))
                continue
            try:
                event = json.loads(line)
            except ValueError:
                continue
            item = event.get('item', {})
            if item.get('type') == 'agent_message':
                events.append(dict(type='message', text=item.get('text', '')[:24000]))
            elif item.get('type') == 'command_execution':
                events.append(dict(type='command', text=item.get('command', '')[:8000],
                                   output=item.get('aggregated_output', '')[-24000:],
                                   status=event.get('type'), exit_code=item.get('exit_code')))
        return dict(events=events, cursor=start + complete, start=start, total=total,
                    truncated=start > 0, reset=reset, updated=mtime(path))
