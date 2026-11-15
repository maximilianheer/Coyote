"""Shared queue persistence. Scheduling has one writer; workers publish results."""

from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time
import uuid

from runner import alive, identity

HERE = Path(__file__).resolve().parent


def repository_root(directory):
    # Frozen engines live deeper under runs/. Their agents must still operate
    # from the real repository, with its instructions and writable workspace.
    for parent in directory.parents:
        if (parent / 'hls4ml/optimize/orchestration/campaign_common.py').is_file():
            return parent
    return directory.parents[2]


REPO = repository_root(HERE)
DEFAULT_QUEUE = REPO / 'hls4ml/optimize/runs/experiment_queue'
BUILD_HOST = 'hacc-build-03.inf.ethz.ch'
BENCH_HOST = 'hacc-gpu-u55c-01.inf.ethz.ch'
TOPIC = 'https://ntfy.sh/coyote-build-sdeheredia'


def read(path, default=None):
    path = Path(path)
    if not path.exists() and default is not None:
        return default
    return json.loads(path.read_text())


def save(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    with temporary.open('x') as output:
        json.dump(value, output, indent=2)
        output.write('\n')
        output.flush()
        os.fsync(output.fileno())
    os.replace(temporary, path)


@contextmanager
def lock(path, wait=False):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a') as handle:
        fcntl.flock(handle, fcntl.LOCK_EX if wait else fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield handle


def sha(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as source:
        for block in iter(lambda: source.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def tree(root):
    return {str(p.relative_to(root)): sha(p) for p in sorted(root.rglob('*'))
            if p.is_file() and '__pycache__' not in p.parts}


def snapshot(source, destination):
    if any(p.is_symlink() for p in source.rglob('*')):
        raise ValueError('Source snapshots must not contain symlinks')
    shutil.copytree(source, destination, ignore=shutil.ignore_patterns('__pycache__'))
    return tree(destination)


def engine_snapshot(destination):
    destination.mkdir(parents=True)
    for path in HERE.glob('*.py'):
        if not path.name.startswith('test_'):
            shutil.copy2(path, destination / path.name)
    return tree(destination)


def notification_message(key, message, action_required=False, agent=None):
    if message.startswith(('[BUILD AGENT]', '[BENCHMARK AGENT]')):
        return message
    if agent is None:
        if '/preparations/' in str(key) or message.startswith('Source preparation'):
            agent = 'build'
        elif any(word in (str(key) + ' ' + message).lower()
                 for word in ('benchmark', 'bench start', 'gpu_only', 'gpu-only', '/tasks/', 'report')):
            agent = 'benchmark'
        else:
            agent = 'build'
    if agent not in {'build', 'benchmark'}:
        raise ValueError('Unknown notification agent: ' + str(agent))
    if action_required and not message.startswith('ACTION REQUIRED'):
        message = 'ACTION REQUIRED: ' + message
    return '[' + agent.upper() + ' AGENT] ' + message


def event(queue, key, message, action_required=False, agent=None):
    message = notification_message(key, message, action_required, agent)
    path = queue / 'notifications' / (hashlib.sha256(key.encode()).hexdigest() + '.json')
    if not path.exists():
        save(path, dict(key=key, message=message, action_required=action_required,
                        occurred_at=time.time(), tries=0,
                        next_try=0, delivered=False))


def routine_diagnostic_notice(item):
    """Only known passive-progress templates; never hide failures or user actions."""
    message = item['message']
    if item.get('action_required') or 'ACTION REQUIRED' in message:
        return False
    prefix = '[BENCHMARK AGENT] '
    if message.startswith(prefix):
        message = message[len(prefix):]
    return message.startswith((
        'Queued passive GPU diagnostics; quarantine remains held:',
        'GPU-host inspect completed:',
    ))


def deliver_pending(queue):
    """Deliver in occurrence order. Caller must hold the shared notify.lock."""
    from notification_policy import (attention_identity, delivery_message,
                                     recovery_failure_identity, suppression_reason)
    config = read(queue / 'config.json')
    records = [(path, read(path)) for path in (queue / 'notifications').glob('*.json')]
    sent_actions = {}
    sent_failures = {}
    for path, item in records:
        # Legacy senders used delivered=True without a delivery_outcome field.
        if (item.get('delivered') and not item.get('suppressed')
                and suppression_reason(queue, item) != 'superseded_agent_instruction'):
            identity = item.get('attention_identity') or attention_identity(queue, item)
            if identity:
                sent_actions.setdefault(identity, item['key'])
                if not item.get('attention_identity'):
                    item['attention_identity'] = identity
                    save(path, item)
            failure = item.get('failure_identity') or recovery_failure_identity(queue, item)
            if failure:
                sent_failures.setdefault(failure, item['key'])
                if not item.get('failure_identity'):
                    item['failure_identity'] = failure
                    save(path, item)
    for path, item in sorted(records, key=lambda pair: pair[1]['occurred_at']):
        if item['delivered'] or item['next_try'] > time.time():
            continue
        item['message'] = notification_message(
            item['key'], item['message'], item.get('action_required', False))
        quiet_diagnostics = not config.get('notification_policy', {}).get('routine_diagnostics', False)
        reason = suppression_reason(queue, item)
        identity = item.get('attention_identity') or attention_identity(queue, item)
        failure = item.get('failure_identity') or recovery_failure_identity(queue, item)
        if failure:
            item['failure_identity'] = failure
        if identity:
            item['attention_identity'] = identity
        if not config['notifications']:
            reason = 'notifications_disabled'
        elif quiet_diagnostics and routine_diagnostic_notice(item):
            reason = 'routine_diagnostic_progress'
        elif not reason and identity in sent_actions:
            reason = 'duplicate_action_for_episode'
            item['duplicate_of'] = sent_actions[identity]
        elif not reason and failure in sent_failures:
            reason = 'duplicate_recovery_failure_for_episode'
            item['duplicate_of'] = sent_failures[failure]
        if reason:
            # delivered is the legacy terminal flag, not a claim of HTTP delivery.
            # Keep the original message and event identity for the dashboard/audit.
            item.update(delivered=True, suppressed=True, delivery_outcome='activity_log_only',
                        suppression_reason=reason)
        else:
            outgoing = delivery_message(queue, item)
            if outgoing != item['message']:
                item.setdefault('original_message', item['message'])
                item['message'] = outgoing
            try:
                result = subprocess.run(['curl', '-fsS', '--max-time', '5',
                                         '--data-binary', item['message'], TOPIC],
                                        capture_output=True, timeout=7)
                item['delivered'] = result.returncode == 0
                if item['delivered']:
                    item['delivery_outcome'] = 'sent'
                    item['delivered_at'] = time.time()
                    if identity:
                        sent_actions[identity] = item['key']
                    if failure:
                        sent_failures[failure] = item['key']
            except (OSError, subprocess.TimeoutExpired):
                pass
            item['tries'] += 1
        item['next_try'] = time.time() + min(900, 10 * 2 ** min(item['tries'], 6))
        save(path, item)


def deliver(queue):
    try:
        with lock(queue / 'notify.lock'):
            deliver_pending(queue)
    except (OSError, ValueError):
        return


def spawn_record(directory, command, cwd, env=None):
    """A durable launch intent prevents blind replay of an interrupted spawn."""
    directory.mkdir(parents=True, exist_ok=True)
    intent = directory / 'intent.json'
    if intent.exists():
        raise RuntimeError('Launch already recorded; reconcile it instead: ' + str(directory))
    save(intent, dict(argv=command, cwd=str(cwd), host=socket.gethostname(), at=time.time()))
    with (directory / 'supervisor.log').open('ab') as log:
        child = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                 stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    save(directory / 'launch.json', identity(child.pid))
    return child


def launch_alive(directory):
    record = read(directory / 'launch.json', {})
    return bool(record and alive(record))


def utc_stamp():
    return datetime.now(timezone.utc).strftime('%Y-%m-%d_%H%M%S')


def python_command(script, *arguments):
    return [sys.executable, '-B', str(script), *map(str, arguments)]
