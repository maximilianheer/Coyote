"""Reservation-bound diagnostic and qualified recovery work, separate from benchmarks.

Inspection never opens a device or changes ownership. Recovery commands are sealed
source artifacts, run only after previous owned processes have gone and all affected
leases can be acquired. Their receipts supplement, never rewrite, failed attempts.
"""
from contextlib import ExitStack
import json
import hashlib
import os
from pathlib import Path
import socket
import subprocess
import time

from campaign_common import event, lock, python_command, read, save, sha, snapshot, tree
from campaign_watchdog import owned
from runner import alive


def original_task_processes(plan):
    """Do not mistake a live control worker for a live failed device task.

Legacy receipts without task identity retain the stricter reservation-wide rule.
Recorded PID/start identities catch descendants that replaced their environment;
an inaccessible owned environment is ambiguous and therefore blocks recovery.
The subsequent device leases and qualified quiescence receipt remain mandatory.
"""
    context = plan['context']
    if context.get('failed_audit'):
        # Audit runners have their own process group; the booking controller
        # must remain available while this group is recovered.
        from runner import group_alive
        audit = Path(context['failed_audit'])
        record = read(audit / 'runner/identity.json')
        if alive(record) or group_alive(record['pid']):
            return {record['pid']: record}
        return {}
    old = context['reservation']
    processes = owned(old['token'], {})
    task = Path(context['task'])
    claim = read(task / 'claim.json', {})
    if claim.get('attempt') != context['attempt']:
        return processes
    marker = ('COYOTE_BENCH_TASK=' + str(task)).encode()
    matched = {}
    for pid, record in processes.items():
        try:
            environment = (Path('/proc') / str(pid) / 'environ').read_bytes().split(b'\0')
            command = (Path('/proc') / str(pid) / 'cmdline').read_bytes().split(b'\0')
        except OSError:
            matched[pid] = record
            continue
        if marker in environment:
            matched[pid] = record
            continue
        arguments = [part.decode(errors='replace') for part in command if part]
        # Only the declared control-plane entrypoints may survive. An unknown
        # descendant, including an active agent tool, is not cleanup evidence.
        scripts = [Path(arg).name for arg in arguments if arg.endswith('.py')]
        control = (scripts == ['campaign_worker.py'] and '_run' in arguments
                   and old.get('local') in arguments)
        control = control or (scripts == ['campaign_agents.py'] and 'run' in arguments
                              and '--local' in arguments and old.get('local') in arguments)
        if not control:
            matched[pid] = record
    paths = [task / 'launch/launch.json']
    attempt = Path(context['attempt'])
    paths.extend(attempt.glob('**/identity.json'))
    for path in paths:
        record = read(path, {})
        if record and alive(record):
            matched[record['pid']] = record
    return matched


def context(queue, task):
    task = Path(task).resolve(strict=True)
    if task.parent == (queue / 'recovery_tasks').resolve():
        plan = read(task / 'plan.json')
        state = read(task / 'state.json')
        if (plan.get('kind') != 'audit' or state.get('status') != 'failed'
                or sha(task / 'plan.json') != state.get('plan_sha256')):
            raise ValueError('Recovery requires a sealed failed audit')
        details = dict(plan['context'])
        reservation = read(queue / 'reservations' / state['reservation'] / 'reservation.json')
        details.update(task=str(task), attempt=str(task), failed_audit=str(task),
                       predecessor_task=plan['context']['task'], reservation=reservation)
        return details
    if not task.is_relative_to((queue / 'experiments').resolve()):
        raise ValueError('Recovery task must belong to this queue')
    claim = read(task / 'claim.json')
    definition = read(Path(claim['run']) / 'definition.json')
    variant = next(v for v in definition['variants'] if v['id'] == claim['session']['variant'])
    reservation = read(queue / 'reservations' / claim['reservation'] / 'reservation.json')
    leases = [definition['environment']['lease'], *variant['settings'].get('resource_leases', [])]
    return dict(task=str(task), attempt=claim['attempt'], run=claim['run'],
                reservation=reservation, variant=variant,
                environment=definition['environment'], leases=sorted(set(leases)))


def enqueue_inspection(queue, task):
    task = Path(task).resolve()
    identifier = 'inspect_' + hashlib.sha256(str(task).encode()).hexdigest()[:20]
    root = queue / 'recovery_tasks' / identifier
    if (root / 'plan.json').exists():
        return root
    root.mkdir(parents=True, exist_ok=True)
    plan = dict(schema=1, kind='inspect', context=context(queue, task), timeout=60,
                created_at=time.time())
    save(root / 'plan.json', plan)
    save(root / 'state.json', dict(status='queued', plan_sha256=sha(root / 'plan.json')))
    event(queue, identifier, f'Queued GPU-host diagnostics for {task.name}; benchmarks remain blocked pending cleanup.',
          agent='benchmark')
    return root


def enqueue_recovery(queue, task, source, argv, timeout=180, expected_sources=None):
    if not 1 <= timeout <= 600 or not argv:
        raise ValueError('Recovery requires a command and a bounded timeout')
    source = Path(source).resolve(strict=True)
    pins = tree(source)
    if expected_sources is not None and pins != expected_sources:
        raise ValueError('Recovery source changed after validation')
    identity = json.dumps(dict(task=str(Path(task).resolve()), sources=pins, argv=argv, timeout=timeout), sort_keys=True)
    root = queue / 'recovery_tasks' / ('recover_' + hashlib.sha256(identity.encode()).hexdigest()[:20])
    if (root / 'plan.json').exists() and (root / 'state.json').exists():
        return root
    if root.exists():
        raise RuntimeError('Interrupted recovery submission; reconcile ' + str(root))
    root.mkdir(parents=True)
    copied = snapshot(source, root / 'source')
    if copied != pins:
        raise ValueError('Recovery source changed during sealing')
    # The executable is the reservation's Python; the first argv entry is a
    # relative, pinned Python entrypoint. Shell strings are never evaluated.
    entry = (root / 'source' / argv[0]).resolve(strict=True)
    if not entry.is_relative_to((root / 'source').resolve()) or entry.suffix != '.py':
        raise ValueError('Recovery entrypoint must be a pinned Python source')
    plan = dict(schema=1, kind='recover', context=context(queue, task), timeout=timeout,
                argv=argv, source_hashes=pins, created_at=time.time())
    save(root / 'plan.json', plan)
    save(root / 'state.json', dict(status='queued', plan_sha256=sha(root / 'plan.json')))
    event(queue, root.name, 'Queued qualified GPU-host recovery: ' + str(root), agent='benchmark')
    return root


def enqueue_diagnostic(queue, task, source, argv, timeout=120, predecessor=None):
    """Seal a source-tested passive command without granting cleanup authority.

    The distinct queued state keeps immutable legacy workers from consuming this
    as an ordinary OS inspection. Only the maintained poller understands it.
    Callers must review the source for passive scope before submitting it.
    """
    source = Path(source).resolve(strict=True)
    validation = read(source / 'source_validation.json')
    if validation.get('status') != 'passed' or not validation.get('evidence_hashes'):
        raise ValueError('Diagnostic requires source validation evidence')
    for relative, expected in validation['evidence_hashes'].items():
        path = (source / relative).resolve(strict=True)
        if not path.is_relative_to(source) or sha(path) != expected:
            raise ValueError('Diagnostic validation evidence changed or escaped source')
    if not argv or not 1 <= timeout <= 600:
        raise ValueError('Diagnostic requires a bounded Python command')
    entry = (source / argv[0]).resolve(strict=True)
    if not entry.is_relative_to(source) or entry.suffix != '.py':
        raise ValueError('Diagnostic entrypoint must be pinned Python source')
    pins = tree(source)
    details = dict(task=str(Path(task).resolve()), sources=pins, argv=argv, timeout=timeout)
    if predecessor is not None:
        predecessor = Path(predecessor).resolve(strict=True)
        if predecessor.parent != (queue / 'recovery_tasks').resolve():
            raise ValueError('Diagnostic predecessor belongs to another queue')
        previous = read(predecessor / 'plan.json')
        if (previous.get('passive_command') is not True
                or previous['context']['task'] != details['task']
                or read(predecessor / 'state.json')['status'] not in {'passed', 'failed'}):
            raise ValueError('Diagnostic predecessor is not a completed matching diagnostic')
        details['predecessor'] = dict(path=str(predecessor), result_sha256=sha(predecessor / 'result.json'))
    identifier = hashlib.sha256(json.dumps(details, sort_keys=True).encode()).hexdigest()[:20]
    root = queue / 'recovery_tasks' / ('diagnose_' + identifier)
    if (root / 'state.json').exists():
        return root
    root.mkdir(parents=True)
    if snapshot(source, root / 'source') != pins:
        raise ValueError('Diagnostic source changed during sealing')
    plan = dict(schema=1, kind='inspect', passive_command=True,
                context=context(queue, task), timeout=timeout, argv=argv,
                source_hashes=pins, created_at=time.time())
    if predecessor is not None:
        plan['predecessor'] = details['predecessor']
    save(root / 'plan.json', plan)
    save(root / 'state.json', dict(status='queued_diagnostic', plan_sha256=sha(root / 'plan.json')))
    event(queue, root.name, 'Queued passive GPU diagnostics; quarantine remains held: ' + str(root),
          agent='benchmark')
    return root


def passive_diagnostic(root, plan, reservation, local):
    """Execute under the booking while a failed guardian retains its leases.

    No receipt from this branch can retire ownership or remove quarantine,
    regardless of the command's exit status or assertions in its output.
    """
    from campaign_agents import reservation_for
    current = reservation_for(Path(reservation['queue']), local)
    if current['id'] != reservation['id'] or os.environ.get('COYOTE_BENCH_OWNER') != current['token']:
        raise RuntimeError('Diagnostic must inherit the booked watchdog ownership')
    if tree(root / 'source') != plan['source_hashes']:
        raise ValueError('Diagnostic source changed')
    context = plan['context']
    task_result = read(Path(context['task']) / 'result.json', {})
    if task_result.get('attempt') != context['attempt'] or task_result.get('safe') is not False:
        raise RuntimeError('Passive command requires the matching failed unsafe task')
    for lease in context['leases']:
        marker = read(Path(lease + '.bench-unsafe.json'), {})
        if marker.get('attempt') != context['attempt']:
            raise RuntimeError('Passive command requires matching retained quarantine')
    output = root / 'diagnostic_output.json'
    request = dict(context, output=str(output), reservation_deadline=current['deadline'])
    save(root / 'request.json', request)
    runner = root / 'runner'
    runner.mkdir()
    command = python_command(Path(__file__).parent / 'runner.py', runner, root / 'source',
                             plan['timeout'], *python_command(root / 'source' / plan['argv'][0],
                                                            *plan['argv'][1:], root / 'request.json'))
    # Agent runners inherit the watchdog token, but an attached agent may lack
    # the worker's convenience variables. Reconstruct them only from the live,
    # verified reservation; never invent a new deadline or ownership token.
    environment = dict(os.environ, COYOTE_BENCH_LOCAL=str(local),
                       COYOTE_BENCH_STOP=str(Path(local) / 'STOP'),
                       COYOTE_BENCH_DEADLINE=str(current['deadline']))
    with (root / 'supervisor.log').open('ab') as log:
        child = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT,
                                 stdin=subprocess.DEVNULL, start_new_session=True, env=environment)
        code = child.wait()
    return dict(status='passed' if output.exists() else 'failed', safe=False,
                device_quiescent=False, original_ownership_retired=False,
                attempt=context['attempt'], scope='passive diagnostic; never cleanup proof',
                returncode=code, diagnostic_output=str(output),
                output_sha256=sha(output) if output.exists() else None)


def inspect(plan):
    old = plan['context']['reservation']
    processes = owned(old['token'], {})
    records = []
    for pid, identity in processes.items():
        path = Path('/proc') / str(pid)
        record = dict(identity=identity, fds={}, errors=[])
        try:
            record['command'] = (path / 'cmdline').read_bytes().replace(b'\0', b' ').decode(errors='replace')
            for descriptor in (path / 'fd').iterdir():
                try:
                    record['fds'][descriptor.name] = os.readlink(descriptor)
                except FileNotFoundError:
                    pass
            record['maps'] = (path / 'maps').read_text()
        except OSError as error:
            record['errors'].append(str(error))
        records.append(record)
    devices = []
    for path in Path('/dev').glob('coyote*'):
        stat = path.stat()
        devices.append(dict(path=str(path), mode=oct(stat.st_mode), uid=stat.st_uid,
                            gid=stat.st_gid, major=os.major(stat.st_rdev), minor=os.minor(stat.st_rdev)))
    return dict(status='passed', scope='read_only_inspection; not cleanup proof',
                host=socket.gethostname(), at=time.time(), processes=records, devices=devices,
                attempt_status=read(Path(plan['context']['attempt']) / 'status.json'),
                quarantines={lease: read(Path(lease + '.bench-unsafe.json'), {})
                             for lease in plan['context']['leases']})


def runnable(root, reservation):
    state = read(root / 'state.json')
    if state['status'] not in {'queued', 'queued_diagnostic'}:
        return False
    if sha(root / 'plan.json') != state['plan_sha256']:
        raise ValueError('Recovery plan changed after queueing')
    plan = read(root / 'plan.json')
    if state['status'] == 'queued_diagnostic' and not (
            plan.get('kind') == 'inspect' and plan.get('passive_command') is True):
        raise ValueError('Invalid passive diagnostic plan')
    if plan['context']['reservation']['host'] != socket.gethostname():
        return False
    remaining = min(reservation['deadline'] - time.time(),
                    reservation['monotonic_deadline'] - time.monotonic())
    return remaining > reservation['cleanup_seconds'] + plan['timeout']


def check_receipt(receipt, plan):
    if (receipt.get('status') != 'passed' or receipt.get('safe') is not True
            or receipt.get('attempt') != plan['context']['attempt']
            or receipt.get('device_quiescent') is not True
            or receipt.get('original_ownership_retired') is not True
            or not receipt.get('evidence')):
        raise ValueError('Recovery did not establish scoped quiescence and ownership retirement')


def execute(queue, root, reservation, local, allow_recovery=True):
    if read(root / 'state.json').get('status') == 'queued_audit':
        from campaign_audit import execute as execute_audit
        return execute_audit(queue, root, reservation, local, allow_recovery)
    if not runnable(root, reservation):
        return False
    plan = read(root / 'plan.json')
    if plan['kind'] == 'recover' and not allow_recovery:
        return False  # Active benchmark polling may only run inspections.
    with lock(root / 'task.lock'):
        if not runnable(root, reservation):
            return False
        with ExitStack() as locks:
            if plan['kind'] == 'recover':
                if original_task_processes(plan):
                    return False
                try:
                    for lease in plan['context']['leases']:
                        locks.enter_context(lock(Path(lease)))
                except BlockingIOError:
                    return False
                for lease in plan['context']['leases']:
                    marker = read(Path(lease + '.bench-unsafe.json'), {})
                    if marker and marker.get('attempt') != plan['context']['attempt']:
                        raise ValueError('Recovery would touch another attempt ownership')
                if tree(root / 'source') != plan['source_hashes']:
                    raise ValueError('Recovery source changed')
            state = read(root / 'state.json')
            state.update(status='running', reservation=reservation['id'], started_at=time.time())
            save(root / 'state.json', state)
            try:
                if plan['kind'] == 'inspect':
                    if plan.get('passive_command'):
                        result = passive_diagnostic(root, plan, reservation, local)
                    else:
                        result = inspect(plan)
                    save(root / 'result.json', result)
                else:
                    request = dict(plan['context'], output=str(root / 'receipt.json'),
                                   reservation_deadline=reservation['deadline'])
                    save(root / 'request.json', request)
                    output = root / 'runner'
                    output.mkdir()
                    command = python_command(Path(__file__).parent / 'runner.py', output, root / 'source',
                                             plan['timeout'], *python_command(root / 'source' / plan['argv'][0],
                                                                            *plan['argv'][1:], root / 'request.json'))
                    # All descendants retain the reservation watchdog token.
                    with (root / 'supervisor.log').open('ab') as log:
                        child = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT,
                                                 stdin=subprocess.DEVNULL, start_new_session=True)
                        code = child.wait()
                    if code != 0:
                        raise RuntimeError('Recovery command failed; ownership remains quarantined')
                    receipt = read(root / 'receipt.json')
                    check_receipt(receipt, plan)
                    if original_task_processes(plan):
                        raise RuntimeError('Original reservation processes reappeared')
                    # Preserve the failed status and original cleanup evidence.
                    proof = dict(receipt, recovery_task=str(root), receipt_sha256=sha(root / 'receipt.json'))
                    save(Path(plan['context']['attempt']) / 'recovery_receipt.json', proof)
                    for lease in plan['context']['leases']:
                        marker = Path(lease + '.bench-unsafe.json')
                        if marker.exists():
                            if read(marker).get('attempt') != plan['context']['attempt']:
                                raise RuntimeError('Ownership changed during recovery')
                            marker.unlink()
                    save(root / 'result.json', proof)
                state.update(status='passed', finished_at=time.time())
                event(queue, root.name + ':passed', f'GPU-host {plan["kind"]} completed: {root}', agent='benchmark')
            except Exception as error:
                state.update(status='failed', error=repr(error), finished_at=time.time())
                event(queue, root.name + ':failed', f'GPU-host {plan["kind"]} failed: {error}. {root}',
                      agent='benchmark')
            save(root / 'state.json', state)
    return True


def poll(queue, reservation, local, allow_recovery=True):
    for root in sorted((queue / 'recovery_tasks').glob('*')):
        if not (root / 'state.json').exists():
            continue
        try:
            state = read(root / 'state.json')
            if state['status'] == 'running' and state.get('reservation') != reservation['id']:
                recovery_problem(queue, root, 'interrupted',
                                 'Recovery execution interrupted; reconcile its receipt before retrying')
                continue
            if execute(queue, root, reservation, local, allow_recovery):
                return True
        except (OSError, ValueError, RuntimeError) as error:
            recovery_problem(queue, root, 'rejected', 'Recovery task rejected: ' + str(error))
    return False


def recovery_problem(queue, root, kind, message):
    """Internal cleanup failures go to the local agent, not straight to the user."""
    from campaign_agents import gpu_owned, submit_message
    plan = read(root / 'plan.json', {})
    task = Path(plan.get('context', {}).get('task', '/nonexistent'))
    campaign = task.parent.parent
    delegated = campaign.is_relative_to(Path(queue) / 'experiments') and gpu_owned(campaign)
    if delegated:
        submit_message(queue, 'gpu', message + ': ' + str(root) +
                       '. Diagnose and qualify recovery locally. Do not clear quarantine or replay an '
                       'interrupted operation without reconciling its effects.', campaign=campaign,
                       request_id=str(root) + ':' + kind, sender='coordinator')
    event(queue, str(root) + ':' + kind, message + ': ' + str(root),
          agent='benchmark', action_required=not delegated)
