"""Shared experiment integrity, adapter protocol and notification utilities."""

from contextlib import contextmanager
import fcntl
import hashlib
import importlib.metadata
import json
import math
import os
from pathlib import Path
import platform
import socket
import subprocess
import sys
import time

from runner import alive, identity, save

TOPIC = 'https://ntfy.sh/coyote-build-sdeheredia'


def read(path):
    return json.loads(Path(path).read_text())


def sha(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as source:
        for block in iter(lambda: source.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def hashes(root):
    return {str(p.relative_to(root)): sha(p)
            for p in sorted(root.rglob('*')) if p.is_file() and '__pycache__' not in p.parts}


def validation_labels(run):
    """Propagate explicit skipped validation without promoting collection success."""
    from bench_admission import resolve_admission

    admitted = resolve_admission(run)
    if admitted is not None:
        return admitted
    spec = read(run / 'definition.json')
    provisional = spec['report'].get('scientific_admission') == 'provisional'
    statuses = []
    for session in read(run / 'state.json')['sessions']:
        attempt = run / session['attempts'][-1]
        statuses.append(read(attempt / 'status.json'))
    skipped = any(status.get('validation_status') == 'not_run' for status in statuses)
    labels = dict(scientific_admission='provisional' if provisional else 'standard',
                  eligible_for_primary_results=not provisional)
    if skipped:
        labels.update(correctness='not_run', validation_status='not_run',
                      qualification='skipped_by_user', eligible_for_primary_results=False)
    else:
        labels['correctness'] = 'pending_review' if provisional else 'passed'
    return labels


@contextmanager
def lock(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a') as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield handle


def environment(packages):
    return {
        'host': socket.gethostname(), 'python': platform.python_version(),
        'kernel': platform.release(), 'machine': platform.machine(),
        'packages': {name: importlib.metadata.version(name) for name in packages},
        'affinity': sorted(os.sched_getaffinity(0)),
    }


def verify(run, host=False):
    seal = read(run / 'seal.json')
    if sha(run / 'definition.json') != seal['definition_sha256']:
        raise ValueError('Frozen experiment definition changed')
    if hashes(run / 'snapshot') != seal['snapshot']:
        raise ValueError('Frozen adapter/framework snapshot changed')
    spec = read(run / 'definition.json')
    for item in spec['assets']:
        if sha(item['path']) != item['sha256']:
            raise ValueError('Asset changed: ' + item['path'])
    if host:
        current = environment(spec['environment']['packages'])
        for key, expected in spec['environment']['require'].items():
            if current.get(key) != expected:
                raise ValueError(f'Environment mismatch for {key}: {current.get(key)} != {expected}')
        for name, expected in spec['environment']['packages'].items():
            if current['packages'][name] != expected:
                raise ValueError('Package version mismatch: ' + name)
    return spec


def notify(run, key, message, action_required=False):
    if message.startswith('[BENCHMARK AGENT] '):
        message = message[len('[BENCHMARK AGENT] '):]
    if action_required and not message.startswith('ACTION REQUIRED'):
        message = 'ACTION REQUIRED: ' + message
    if not message.startswith('[BENCHMARK AGENT]'):
        message = '[BENCHMARK AGENT] ' + message
    directory = run / 'notifications'
    directory.mkdir(exist_ok=True)
    path = directory / (hashlib.sha256(key.encode()).hexdigest() + '.json')
    if not path.exists():
        save(path, {'key': key, 'message': message, 'action_required': action_required, 'tries': 0,
                    'delivered': False, 'next_try': 0})


def _deliver_pending(run):
    spec = read(run / 'definition.json')
    for path in sorted((run / 'notifications').glob('*.json')):
        record = read(path)
        if record['delivered'] or record['next_try'] > time.time():
            continue
        if not record['message'].startswith('[BENCHMARK AGENT]'):
            record['message'] = '[BENCHMARK AGENT] ' + record['message']
        if not spec['notifications']:
            record.update(delivered=True, suppressed=True)
        else:
            try:
                result = subprocess.run(
                    ['curl', '-fsS', '--max-time', '5', '-d', record['message'], TOPIC],
                    capture_output=True, timeout=7)
                record['delivered'] = result.returncode == 0
            except (OSError, subprocess.TimeoutExpired):
                record['delivered'] = False
        record['tries'] += 1
        record['next_try'] = time.time() + min(900, 10 * 2 ** min(record['tries'], 6))
        save(path, record)


def deliver(run):
    # Controller and device guardian can both drain the same durable outbox.
    # Serialize delivery, and never let notification IO stop hardware work.
    try:
        with lock(run / 'notifications.lock'):
            _deliver_pending(run)
    except (OSError, ValueError):
        return


def validate_trials(rows, spec, variant, workloads, round_id, attempt):
    """Structural checks supplement mandatory adapter-specific validation."""
    expected = {(w['id'], warm): count for w in workloads for warm, count in
                [(True, spec['protocol']['warmups']), (False, spec['protocol']['repetitions'])]}
    counts = {key: 0 for key in expected}
    seen = set()
    metrics = spec['metrics']
    inputs = {w['id']: w for w in workloads}
    for row in rows:
        trial = row['trial_id']
        if not isinstance(trial, str) or not trial:
            raise ValueError('A nonempty trial identifier is required')
        if type(row.get('captured_wall_time_ns')) is not int or row['captured_wall_time_ns'] <= 0:
            raise ValueError('Actual measurement wall-clock timestamp is required')
        if trial in seen:
            raise ValueError('Duplicate trial identifier')
        seen.add(trial)
        if type(row['warmup']) is not bool or row['valid'] is not True:
            raise ValueError('Invalid trial or warmup marker')
        key = (row['input'], row['warmup'])
        if key not in counts or row['input_sha256'] != inputs[row['input']]['sha256']:
            raise ValueError('Unknown or changed input')
        if row['variant'] != variant['id'] or row['round'] != round_id:
            raise ValueError('Trial session identity mismatch')
        if row['attempt'] != attempt:
            raise ValueError('Trial attempt identity mismatch')
        if set(row['metrics']) - set(metrics):
            raise ValueError('Undeclared measurement metric')
        for name, definition in metrics.items():
            value = row['metrics'].get(name)
            if value is None and not definition.get('required', False):
                continue
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise ValueError('Missing or nonfinite metric: ' + name)
            if definition.get('nonnegative', True) and value < 0:
                raise ValueError('Negative metric: ' + name)
        if not isinstance(row.get('raw'), dict) or not isinstance(row.get('calibration'), dict):
            raise ValueError('Raw evidence and calibration objects are required')
        counts[key] += 1
    if counts != expected:
        raise ValueError(f'Trial count mismatch: {counts} != {expected}')


def session_alive(path):
    ident = path / 'identity.json'
    return ident.exists() and alive(read(ident))
