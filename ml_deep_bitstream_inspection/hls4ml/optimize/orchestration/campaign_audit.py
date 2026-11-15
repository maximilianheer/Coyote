"""Sealed, booking-owned follow-up checks without rewriting completed attempts.

This is an active device operation, unlike a passive recovery inspection. All
affected leases must be free and unquarantined. Failure retains audit-owned
quarantine; an audit receipt can never retire an earlier attempt's ownership.
"""
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time

from campaign_common import lock, python_command, read, save, sha, snapshot, tree
from runner import group_alive


def enqueue(queue, task, source, argv, authorization, timeout=600):
    from campaign_recovery import context

    queue = Path(queue).resolve(strict=True)
    source = Path(source).resolve(strict=True)
    authorization = Path(authorization).resolve(strict=True)
    if not authorization.is_relative_to(queue):
        raise ValueError('Audit authorization must be a recorded queue order')
    order = read(authorization)
    details = context(queue, task)
    if order.get('sender') != 'user' or order.get('campaign') != str(Path(task).resolve().parents[1]):
        raise ValueError('Audit requires a matching explicit user order')
    previous = read(Path(details['attempt']) / 'status.json')
    if previous.get('safe') is not True or previous.get('status') != 'passed':
        raise ValueError('Audit requires a completed, safely cleaned predecessor')
    validation = read(source / 'source_validation.json')
    if validation.get('status') != 'passed' or not validation.get('evidence_hashes'):
        raise ValueError('Audit requires source validation')
    for relative, expected in validation['evidence_hashes'].items():
        path = (source / relative).resolve(strict=True)
        if not path.is_relative_to(source) or sha(path) != expected:
            raise ValueError('Audit validation evidence changed')
    if not argv or not 1 <= timeout <= 600:
        raise ValueError('Audit requires a bounded Python entrypoint')
    entry = (source / argv[0]).resolve(strict=True)
    if not entry.is_relative_to(source) or entry.suffix != '.py':
        raise ValueError('Audit entrypoint escaped source')
    pins = tree(source)
    plan = dict(schema=1, kind='audit', context=details, timeout=timeout,
                argv=argv, source_hashes=pins, authorization=str(authorization),
                authorization_sha256=sha(authorization))
    identifier = hashlib.sha256(json.dumps(plan, sort_keys=True).encode()).hexdigest()[:20]
    root = queue / 'recovery_tasks' / ('audit_' + identifier)
    if (root / 'state.json').exists():
        return root
    root.mkdir(parents=True)
    if snapshot(source, root / 'source') != pins:
        raise ValueError('Audit source changed during sealing')
    save(root / 'plan.json', plan)
    save(root / 'state.json', dict(status='queued_audit', plan_sha256=sha(root / 'plan.json')))
    return root


def execute(queue, root, reservation, local, allow_device=True):
    from campaign_agents import reservation_for

    root = Path(root)
    with lock(root / 'task.lock'):
        state = read(root / 'state.json')
        if state['status'] != 'queued_audit' or not allow_device:
            return False
        plan = read(root / 'plan.json')
        if plan.get('kind') != 'audit' or sha(root / 'plan.json') != state['plan_sha256']:
            raise ValueError('Audit plan changed')
        current = reservation_for(Path(queue), local)
        if (current['id'] != reservation['id'] or
                os.environ.get('COYOTE_BENCH_OWNER') != current['token']):
            raise RuntimeError('Audit must inherit the live booked worker owner')
        remaining = min(current['deadline'] - time.time(),
                        current['monotonic_deadline'] - time.monotonic())
        if remaining <= current['cleanup_seconds'] + plan['timeout']:
            return False
        if plan['context']['reservation']['host'] != current['host']:
            raise RuntimeError('Audit host differs from predecessor')
        if (sha(Path(plan['authorization'])) != plan['authorization_sha256'] or
                tree(root / 'source') != plan['source_hashes']):
            raise ValueError('Audit authorization or source changed')
        with ExitStack() as leases:
            markers = []
            try:
                for lease in plan['context']['leases']:
                    leases.enter_context(lock(Path(lease)))
                    marker = Path(lease + '.bench-unsafe.json')
                    if marker.exists():
                        return False
                    markers.append(marker)
            except BlockingIOError:
                return False
            # No marker is created until every lease and quarantine check passes.
            for marker in markers:
                save(marker, dict(attempt=str(root), reservation=current['id'],
                                  reason='Audit owns resource until matching safe receipt'))
            state.update(status='running', reservation=current['id'], started_at=time.time())
            save(root / 'state.json', state)
            request = dict(plan['context'], audit=str(root), output=str(root / 'receipt.json'),
                           reservation_deadline=current['deadline'])
            save(root / 'request.json', request)
            try:
                output = root / 'runner'
                output.mkdir()
                command = python_command(Path(__file__).parent / 'runner.py', output, root / 'source',
                                         plan['timeout'], *python_command(root / 'source' / plan['argv'][0],
                                                                        *plan['argv'][1:], root / 'request.json'))
                env = dict(os.environ, COYOTE_BENCH_LOCAL=str(local),
                           COYOTE_BENCH_STOP=str(Path(local) / 'STOP'),
                           COYOTE_BENCH_DEADLINE=str(current['deadline']))
                with (root / 'supervisor.log').open('ab') as log:
                    child = subprocess.Popen(command, env=env, stdout=log, stderr=subprocess.STDOUT,
                                             stdin=subprocess.DEVNULL, start_new_session=True)
                    code = child.wait()
                receipt = read(root / 'receipt.json')
                if (code != 0 or group_alive(child.pid) or receipt.get('audit') != str(root) or
                        receipt.get('safe') is not True or receipt.get('contexts_closed') is not True or
                        not receipt.get('evidence')):
                    raise RuntimeError('Audit has no matching safe cleanup receipt')
                if any(read(marker).get('attempt') != str(root) for marker in markers):
                    raise RuntimeError('Audit ownership changed; preserve quarantine')
                for marker in markers:
                    marker.unlink()
                save(root / 'result.json', dict(receipt, receipt_sha256=sha(root / 'receipt.json')))
                state.update(status=receipt['status'], finished_at=time.time())
            except BaseException as error:
                state.update(status='failed', safe=False, error=repr(error), finished_at=time.time())
            save(root / 'state.json', state)
    return True
