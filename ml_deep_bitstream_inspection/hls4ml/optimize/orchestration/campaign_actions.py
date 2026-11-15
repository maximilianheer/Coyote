"""Audited operator actions shared by the dashboard and future CLI clients.

No action kills a process, resets a device, changes a sealed source, or clears
quarantine. Retry authorizes the existing coordinator to do its normal checks.
"""
import hashlib
import json
import os
from pathlib import Path
import socket
import time
import uuid

from campaign_common import event, lock, read, save


class ActionError(ValueError):
    pass


def version(root, filename='state.json'):
    data = read(root / filename)
    payload = json.dumps([data, (root / 'PAUSED').exists()], sort_keys=True).encode()
    return hashlib.sha256(payload).hexdigest()


def retry_problem(root, state):
    if state.get('phase') != 'needs_attention':
        return 'Retry is available only for a stopped campaign needing attention.'
    if state.get('recovery_required'):
        return 'Qualified device recovery is required first.'
    evidence = Path(state.get('evidence', '/nonexistent'))
    if not evidence.resolve().is_relative_to((root / 'tasks').resolve()):
        return 'This failure needs a scoped investigation rather than a session retry.'
    result = read(evidence / 'result.json', {})
    if result.get('status') != 'failed' or result.get('safe') is not True:
        return 'A safely terminated failed session is required.'
    revision = root / 'revisions' / f"{state['revision']:03d}"
    spec = read(revision / 'spec.json')
    candidate = spec.get('bindings', {}).get(state.get('failed_candidate'), state.get('failed_candidate', 'runtime'))
    used = state.get('repairs_by_candidate', {}).get(candidate, spec.get('repair', {}).get('used_revisions', 0))
    from campaign_budget import remaining
    if remaining(state, used) <= 0:
        return 'Increase the total retry limit before authorizing another attempt.'
    repair = revision / 'repair'
    if (repair / 'intent.json').exists():
        from campaign_common import launch_alive
        decision = read(repair / 'decision.json', {})
        if launch_alive(repair) or decision.get('action') != 'retry':
            return 'The existing repair must finish with a tested retry decision first.'
    return ''


def apply_action(queue, root, kind, payload):
    """Serialize against the coordinator and reject stale or repeated writes."""
    action = payload.get('action')
    request_id = payload.get('request_id', '')
    try:
        uuid.UUID(request_id)
    except (ValueError, TypeError, AttributeError):
        raise ActionError('A UUID request_id is required')
    reason = payload.get('reason', '')
    if not isinstance(reason, str) or not 3 <= len(reason.strip()) <= 1000:
        raise ActionError('Provide a short reason for the audit history')
    if action not in {'pause', 'resume', 'retry', 'limit'}:
        raise ActionError('Unsupported control')
    queue = queue.resolve()
    root = root.resolve()
    if read(queue / 'config.json')['build_host'] != socket.gethostname():
        raise ActionError('Controls must run on the configured build host')
    if kind == 'campaign':
        if root.parent != queue / 'experiments':
            raise ActionError('Unregistered campaign owner')
        filename = 'state.json'
    elif kind == 'build':
        monitor = read(root / 'monitor_state.json')
        if not monitor.get('plan_sha256') or not (root / 'PLAN.md').is_file():
            raise ActionError('Historical build controllers are read-only')
        if action not in {'pause', 'resume'}:
            raise ActionError('Standalone build retry settings remain owned by its controller')
        filename = 'monitor_state.json'
    else:
        raise ActionError('Archive entries are read-only')
    audit = queue / 'ui_actions' / (request_id + '.json')
    with lock(queue / 'queue.lock', wait=True):
        if audit.exists():
            previous = read(audit)
            signature = [str(root), action, payload.get('value'), reason, payload.get('version')]
            if previous['signature'] != signature:
                raise ActionError('Request ID reused for a different action')
            if previous['status'] == 'completed':
                return previous['result']
            raise ActionError('Previous request did not complete; inspect its audit record')
        if version(root, filename) != payload.get('version'):
            raise ActionError('Campaign changed. Refresh and review the action again.')
        state = read(root / filename)
        if kind == 'build' and state.get('status') == 'complete':
            raise ActionError('Completed build controllers are read-only')
        if kind == 'campaign' and (state.get('superseded_by') or state['phase'] in {'complete', 'complete_provisional', 'cancelled'}):
            raise ActionError('Completed, superseded or cancelled campaigns are read-only')
        if action == 'retry':
            problem = retry_problem(root, state)
            if problem:
                raise ActionError(problem)
        if action == 'limit':
            limit = payload.get('value')
            if type(limit) is not int or not state['max_revisions'] < limit <= 100:
                raise ActionError('New total limit must exceed the current limit and be at most 100')
        entry = dict(status='intent', at=time.time(), uid=os.getuid(), host=socket.gethostname(),
                     signature=[str(root), action, payload.get('value'), reason, payload.get('version')],
                     before=dict(phase=state.get('phase'), used=state.get('used_revisions'),
                                 limit=state.get('max_revisions'), paused=(root / 'PAUSED').exists()))
        save(audit, entry)
        if action == 'pause':
            (root / 'PAUSED').touch()
        elif action == 'resume':
            (root / 'PAUSED').unlink(missing_ok=True)
        elif action == 'limit':
            state['max_revisions'] = payload['value']
            state['retry_limit_authorization'] = str(audit)
            save(root / filename, state)
        else:
            failure = read(Path(state['evidence']) / 'result.json')
            state.update(phase='repair_pending', error=failure.get('error', 'Operator authorized diagnosis and retry'))
            state['retry_authorization'] = str(audit)
            save(root / filename, state)
        result = dict(status='completed', action=action, version=version(root, filename), audit=str(audit))
        save(audit, dict(entry, status='completed', finished_at=time.time(), result=result))
        event(queue, str(audit), f'Dashboard operator action: {action} on {root.name}. {reason}', agent='build')
        return result
