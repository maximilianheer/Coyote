"""Opt-in shared accounting for campaign and recovery source corrections.

All writes use queue.lock. Historical source identities, rather than mailbox
turns or retries of an API call, identify a charged recovery correction.
"""

import hashlib
import json
from pathlib import Path
import time

from campaign_common import lock, read, save, sha, tree


def correction_key(attempt, sources):
    payload = json.dumps([str(attempt), sources], sort_keys=True).encode()
    return hashlib.sha256(payload).hexdigest()


def remaining(state, candidate_used=0):
    if state.get('correction_budget', {}).get('policy') == 'shared_campaign':
        return state['max_revisions'] - state['used_revisions']
    return state['max_revisions'] - candidate_used


def checked_root(queue, root):
    root = Path(root).resolve()
    if root.parent != Path(queue).resolve() / 'experiments':
        raise ValueError('Campaign must belong to this queue')
    return root


def adopt_shared(queue, root, authorization, historical_tasks):
    """Import separately charged corrections once, retaining campaign usage."""
    queue = Path(queue).resolve()
    root = checked_root(queue, root)
    authorization = Path(authorization).resolve(strict=True)
    order = read(authorization)
    if order.get('sender') != 'user' or order.get('campaign') != str(root):
        raise ValueError('A matching explicit user policy order is required')
    imported = {}
    for task in historical_tasks:
        task = Path(task).resolve(strict=True)
        if task.parent != queue / 'recovery_tasks':
            raise ValueError('Historical correction belongs to another queue')
        plan = read(task / 'plan.json')
        if not Path(plan['context']['task']).is_relative_to(root / 'tasks'):
            raise ValueError('Historical correction belongs to another campaign')
        if tree(task / 'source') != plan['source_hashes']:
            raise ValueError('Historical correction sources changed')
        key = correction_key(plan['context']['attempt'], plan['source_hashes'])
        imported[key] = dict(task=str(task), kind='imported_recovery',
                             plan_sha256=sha(task / 'plan.json'))
    with lock(queue / 'queue.lock', wait=True):
        state = read(root / 'state.json')
        budget = state.get('correction_budget')
        if budget is None:
            budget = dict(policy='shared_campaign', authorization=str(authorization),
                          authorization_sha256=sha(authorization),
                          prior_campaign_used=state['used_revisions'],
                          recovery_corrections={}, adopted_at=time.time())
        if (budget.get('policy') != 'shared_campaign'
                or budget['authorization_sha256'] != sha(authorization)):
            raise ValueError('Shared accounting authorization changed')
        unseen = {key: value for key, value in imported.items()
                  if key not in budget['recovery_corrections']}
        if state['used_revisions'] + len(unseen) > state['max_revisions']:
            raise RuntimeError('Historical usage exceeds the authorized total')
        budget['recovery_corrections'].update(unseen)
        state['used_revisions'] += len(unseen)
        state['correction_budget'] = budget
        save(root / 'state.json', state)
        return state


def queue_correction(queue, root, local, candidate, validation, argv, timeout=180):
    """Validate, charge once and seal a correction for the existing worker."""
    return _queue_recovery(queue, root, local, candidate, validation, argv, timeout)


def queue_audit_correction(queue, root, local, audit, candidate, validation, argv, timeout=600):
    """Recover only a failed follow-up audit, preserving completed measurements."""
    from campaign_agents import gpu_owned, reservation_for
    from campaign_recovery import context, enqueue_recovery

    queue = Path(queue).resolve()
    root = checked_root(queue, root)
    current = reservation_for(queue, local)
    details = context(queue, audit)
    if (not details.get('failed_audit') or not gpu_owned(root)
            or not Path(details['predecessor_task']).is_relative_to(root / 'tasks')
            or current['id'] != details['reservation']['id']):
        raise ValueError('Audit recovery campaign or booking mismatch')
    candidate = Path(candidate).resolve(strict=True)
    validation = Path(validation).resolve(strict=True)
    checks = read(validation)
    pins = tree(candidate)
    if (checks.get('status') != 'passed' or checks.get('source_hashes') != pins
            or not checks.get('evidence_hashes')):
        raise ValueError('Audit recovery requires matching source validation')
    for relative, expected in checks['evidence_hashes'].items():
        evidence = (validation.parent / relative).resolve(strict=True)
        if not evidence.is_relative_to(validation.parent) or sha(evidence) != expected:
            raise ValueError('Audit recovery validation changed')
    with lock(queue / 'queue.lock', wait=True):
        state = read(root / 'state.json')
        budget = state.get('correction_budget', {})
        if (budget.get('policy') != 'shared_campaign'
                or sha(budget['authorization']) != budget['authorization_sha256']):
            raise ValueError('Shared correction authorization unavailable')
        key = correction_key(details['attempt'], pins)
        entries = budget['recovery_corrections']
        if key not in entries:
            if remaining(state) <= 0:
                raise RuntimeError('Shared campaign correction budget exhausted')
            entries[key] = dict(kind='audit_recovery_correction', charged_at=time.time(),
                                validation=str(validation), validation_sha256=sha(validation))
            state['used_revisions'] += 1
            save(root / 'state.json', state)
        recovery = enqueue_recovery(queue, audit, candidate, argv, timeout, expected_sources=pins)
        entries[key]['task'] = str(recovery)
        save(root / 'state.json', state)
        return recovery


def queue_receipt_stage(queue, root, local, candidate, validation, argv, predecessor, timeout=180):
    """Complete an already-charged lifecycle with a supplemental evidence receipt.

This does not authorize a source correction or retry of a failed device operation.
The pinned predecessor must have completed its entire driver lifecycle already.
"""
    predecessor = Path(predecessor).resolve(strict=True)
    return _queue_recovery(queue, root, local, candidate, validation, argv, timeout, predecessor)


def _queue_recovery(queue, root, local, candidate, validation, argv, timeout, predecessor=None):
    from campaign_agents import gpu_owned, reservation_for
    from campaign_recovery import enqueue_recovery

    queue = Path(queue).resolve()
    root = checked_root(queue, root)
    reservation_for(queue, local)
    if not gpu_owned(root):
        raise ValueError('Recovery is not GPU-owned')
    candidate = Path(candidate).resolve(strict=True)
    validation = Path(validation).resolve(strict=True)
    checks = read(validation)
    pins = tree(candidate)
    if checks.get('status') != 'passed' or checks.get('source_hashes') != pins:
        raise ValueError('Recovery correction lacks matching source validation')
    if not checks.get('evidence_hashes'):
        raise ValueError('Recovery correction lacks test evidence')
    for relative, expected in checks['evidence_hashes'].items():
        evidence = (validation.parent / relative).resolve(strict=True)
        if not evidence.is_relative_to(validation.parent) or sha(evidence) != expected:
            raise ValueError('Recovery test evidence changed or escaped validation directory')
    with lock(queue / 'queue.lock', wait=True):
        state = read(root / 'state.json')
        budget = state.get('correction_budget', {})
        if budget.get('policy') != 'shared_campaign':
            raise ValueError('Shared correction accounting is not authorized')
        if sha(budget['authorization']) != budget['authorization_sha256']:
            raise ValueError('Shared accounting authorization changed')
        if not state.get('recovery_required'):
            raise ValueError('Campaign does not require recovery')
        task = Path(state['evidence']).resolve(strict=True)
        if not task.is_relative_to(root / 'tasks'):
            raise ValueError('Failed task belongs to another campaign')
        claim = read(task / 'claim.json')
        key = correction_key(claim['attempt'], pins)
        entries = budget['recovery_corrections']
        if predecessor is not None:
            active = state.get('recovery_action')
            recorded = budget.get('receipt_stages', {}).get(active, {})
            if recorded.get('predecessor') == str(predecessor):
                plan = read(Path(active) / 'plan.json')
                if plan['source_hashes'] == pins and plan['argv'] == argv and plan['timeout'] == timeout:
                    return Path(active)
            if (predecessor.parent != queue / 'recovery_tasks'
                    or str(predecessor) != state.get('recovery_action')
                    or not any(entry.get('task') == str(predecessor) for entry in entries.values())):
                raise ValueError('Receipt predecessor is not the current charged recovery')
            lifecycle = read(predecessor / 'lifecycle_evidence.json')
            if (lifecycle.get('attempt') != claim['attempt']
                    or lifecycle.get('stage') != 'lifecycle_complete_pending_receipt'
                    or lifecycle.get('error')):
                raise ValueError('Lifecycle must complete before its receipt stage')
            if read(predecessor / 'state.json')['status'] not in {'passed', 'failed'}:
                raise ValueError('Wait for lifecycle execution to finish')
            recovery = enqueue_recovery(queue, task, candidate, argv, timeout, expected_sources=pins)
            budget.setdefault('receipt_stages', {})[str(recovery)] = dict(
                predecessor=str(predecessor), validation_sha256=sha(validation),
                lifecycle_sha256=sha(predecessor / 'lifecycle_evidence.json'),
                charged=False, at=time.time())
            state['recovery_action'] = str(recovery)
            save(root / 'state.json', state)
            return recovery
        if key not in entries:
            if remaining(state) <= 0:
                raise RuntimeError('Shared campaign correction budget exhausted')
            entries[key] = dict(kind='recovery_correction', charged_at=time.time(),
                                candidate=str(candidate), validation=str(validation),
                                validation_sha256=sha(validation))
            state['used_revisions'] += 1
            # Charge before sealing; interruptions can resume without double billing.
            save(root / 'state.json', state)
        recovery = enqueue_recovery(queue, task, candidate, argv, timeout, expected_sources=pins)
        entries[key]['task'] = str(recovery)
        state['recovery_action'] = str(recovery)
        save(root / 'state.json', state)
        return recovery
