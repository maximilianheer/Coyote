#!/usr/bin/env python3
"""Phone-friendly, host-wide benchmark worker with a local hard deadline."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import time
import uuid

from campaign_common import (DEFAULT_QUEUE, HERE, REPO, engine_snapshot, event,
                             lock, python_command, read, save, sha, spawn_record, utc_stamp)
from runner import alive, identity
from campaign_watchdog import owned
import campaign_recovery


def duration(text):
    match = re.fullmatch(r'(\d+(?:\.\d+)?)([hm])', text)
    if not match:
        raise ValueError('Use a duration such as 5h, 3h or 90m')
    seconds = float(match[1]) * (3600 if match[2] == 'h' else 60)
    if not 0 < seconds <= 18000:
        raise ValueError('Reservations must be positive and at most five hours')
    return seconds


def local_base():
    return Path('/tmp') / f'coyote-bench-{os.getuid()}'


def finish_previous_booking(queue, previous, booking_end):
    """Request ordinary cleanup; never kill processes or clear quarantine here."""
    spec = read(previous / 'reservation.json')
    supervisor = read(previous / 'supervisor.json', {})
    if supervisor and alive(supervisor):
        (previous / 'STOP').touch(exist_ok=True)
        print('Renewal requested. Waiting for the previous worker to clean up.', flush=True)
        # The existing watchdog retains its original deadline and kill policy.
        wait_end = min(booking_end, time.monotonic() + spec['cleanup_seconds'] + 10)
        next_update = time.monotonic() + 30
        while alive(supervisor):
            if time.monotonic() >= wait_end:
                raise RuntimeError('Previous worker has not finished cleanup; renewal did not start')
            if time.monotonic() >= next_update:
                print('Still waiting for cleanup; the old deadline remains enforced.', flush=True)
                next_update = time.monotonic() + 30
            time.sleep(0.5)

    terminal = read(previous / 'terminal.json', {})
    if (terminal.get('status') not in {'exited', 'deadline'}
            or terminal.get('forced') is not False
            or terminal.get('returncode', 0) != 0):
        raise RuntimeError('Previous worker lacks clean termination evidence; reconcile before renewing')
    if owned(spec['token'], {}):
        raise RuntimeError('Previous booking still has owned processes; reconcile before renewing')

    for claim_path in (queue / 'experiments').glob('*/tasks/*/claim.json'):
        claim = read(claim_path)
        if claim.get('reservation') != spec['id']:
            continue
        result = read(claim_path.parent / 'result.json', {})
        if result.get('safe') is not True:
            raise RuntimeError('Previous reservation has an unresolved device task: ' + str(claim_path.parent))
        definition = read(Path(claim['run']) / 'definition.json')
        leases = [definition['environment']['lease']]
        for variant in definition['variants']:
            leases.extend(variant.get('settings', {}).get('resource_leases', []))
        for lease in leases:
            marker = Path(str(lease) + '.bench-unsafe.json')
            if marker.exists():
                raise RuntimeError('Resource remains quarantined: ' + str(marker))


def renew(queue, seconds):
    try:
        return start(queue, seconds, new_booking=True)
    except (RuntimeError, OSError) as error:
        event(queue, 'renewal:' + uuid.uuid4().hex,
              'Benchmark renewal did not start: ' + str(error), action_required=True)
        raise


def recovery_booking(previous, authorization):
    path = Path(authorization).resolve(strict=True)
    if path.parent != (previous / 'recovery_bookings').resolve():
        raise ValueError('Recovery booking authorization belongs to a different worker')
    booking = read(path)
    if (booking['previous'] != str(previous) or booking['host'] != socket.gethostname()
            or not 0 < booking['duration'] <= 18000
            or abs(booking['deadline'] - booking['declared_at'] - booking['duration']) > .01
            or abs(booking['monotonic_deadline'] - booking['declared_monotonic'] - booking['duration']) > .01):
        raise ValueError('Invalid explicitly declared recovery booking')
    return booking


def recover(queue, seconds=None, *, authorization=None):
    """Bootstrap updated control handling within an already declared booking."""
    config = read(queue / 'config.json')
    if socket.gethostname() != config['benchmark_host']:
        raise RuntimeError('bench recover must run on the booked GPU host')
    current = read(local_base() / 'current.json', {})
    if not current:
        raise RuntimeError('No existing booking; book the host and use bench start')
    previous = Path(current['local'])
    reservation = read(previous / 'reservation.json')
    if seconds is not None:
        if not 0 < seconds <= 18000:
            raise ValueError('Booked duration must be positive and at most five hours')
        now, monotonic_now = time.time(), time.monotonic()
        authorization = previous / 'recovery_bookings' / (uuid.uuid4().hex + '.json')
        save(authorization, dict(previous=str(previous), host=socket.gethostname(), duration=seconds,
             declared_at=now, declared_monotonic=monotonic_now,
             deadline=now + seconds, monotonic_deadline=monotonic_now + seconds))
    booking = recovery_booking(previous, authorization) if authorization else None
    if alive(read(previous / 'supervisor.json', {})):
        if not (previous / 'STOP').exists():
            if booking:
                raise RuntimeError('Worker is still active; use bench renew for a new booking')
            from campaign_agents import start as start_agent
            start_agent(queue, 'gpu', previous, resume=True)
            print('Control worker is live; GPU agent attached within the existing deadline.')
            return previous
        from campaign_resume import schedule
        if authorization:
            return schedule(queue, previous, authorization=authorization)
        return schedule(queue, previous)
    if not (previous / 'terminal.json').exists():
        raise RuntimeError('Missing previous watchdog termination evidence')
    limit = booking or reservation
    remaining = min(limit['deadline'] - time.time(), limit['monotonic_deadline'] - time.monotonic())
    if remaining <= reservation['cleanup_seconds'] + 60:
        raise RuntimeError('Existing booking has insufficient time; declare a new booking explicitly')
    # Ordinary resume retains the previous absolute and monotonic deadlines.
    # It does not remove quarantines or accept a failed benchmark as safe.
    if authorization:
        return start(queue, remaining, recovery_authorization=authorization)
    return start(queue, remaining)


def start(queue, seconds, *, new_booking=False, recovery_authorization=None):
    if not 0 < seconds <= 18000:
        raise ValueError('Reservations must be positive and at most five hours')
    # A new booking starts when requested, not after potentially slow cleanup.
    booking_deadline = time.time() + seconds
    booking_monotonic_deadline = time.monotonic() + seconds
    config = read(queue / 'config.json')
    if socket.gethostname() != config['benchmark_host']:
        raise RuntimeError('bench start/renew requires the booked benchmark host: ' + config['benchmark_host'])
    base = local_base()
    base.mkdir(mode=0o700, exist_ok=True)
    if base.stat().st_uid != os.getuid() or base.is_symlink():
        raise RuntimeError('Unsafe local worker directory')
    with lock(base / 'start.lock'):
        current = read(base / 'current.json', {})
        previous_reservation = None
        if recovery_authorization and not current:
            raise RuntimeError('Recovery authorization requires its original worker record')
        if current:
            previous = Path(current['local'])
            supervisor = read(previous / 'supervisor.json', {})
            if recovery_authorization:
                booking = recovery_booking(previous, recovery_authorization)
                if alive(supervisor) or not (previous / 'terminal.json').exists():
                    raise RuntimeError('Recovery replacement requires old watchdog termination evidence')
                new_booking = True
                booking_deadline = booking['deadline']
                booking_monotonic_deadline = booking['monotonic_deadline']
            elif new_booking:
                finish_previous_booking(queue, previous, booking_monotonic_deadline)
            elif supervisor and alive(supervisor):
                print_status(queue)
                return previous
            if not (previous / 'terminal.json').exists():
                raise RuntimeError('Previous worker/watchdog disappeared; reconcile its devices and processes first')
            previous_reservation = read(previous / 'reservation.json')
            if not new_booking and previous_reservation['deadline'] > time.time():
                for claim_path in (queue / 'experiments').glob('*/tasks/*/claim.json'):
                    claim = read(claim_path)
                    if claim.get('reservation') == previous_reservation['id'] and not (claim_path.parent / 'result.json').exists():
                        raise RuntimeError('Previous reservation has an unresolved device task; reconcile before restarting')
                seconds = min(seconds, previous_reservation['deadline'] - time.time(),
                              previous_reservation['monotonic_deadline'] - time.monotonic())
                if seconds <= 0:
                    raise RuntimeError('Previous reservation deadline reached')
        with lock(queue / 'benchmark_host.lock'):
            if new_booking and min(booking_deadline - time.time(),
                                   booking_monotonic_deadline - time.monotonic()) <= min(900, seconds):
                raise RuntimeError('New booking has insufficient time left before cleanup; no worker started')
            # Stale NFS claims are reconciled separately, never silently adopted.
            key = utc_stamp() + '_' + uuid.uuid4().hex[:8]
            local = base / key
            local.mkdir(mode=0o700)
            reservation = queue / 'reservations' / key
            reservation.mkdir(parents=True)
            engine_snapshot(reservation / 'engine')
            shutil.copy2(HERE / 'campaign_watchdog.py', local / 'watchdog.py')
            now = time.time()
            spec = dict(id=key, host=socket.gethostname(), token=uuid.uuid4().hex,
                        started_at=now, deadline=now + seconds,
                        monotonic_deadline=time.monotonic() + seconds,
                        cleanup_seconds=min(900, seconds), queue=str(queue),
                        shared=str(reservation), local=str(local),
                        restart_control=True, max_control_restarts=3,
                        command=python_command(reservation / 'engine/campaign_worker.py',
                                               '--queue', queue, '_run', '--local', local))
            if new_booking:
                spec['deadline'] = booking_deadline
                spec['monotonic_deadline'] = booking_monotonic_deadline
                spec['booking_declared_at'] = booking['declared_at'] if recovery_authorization else booking_deadline - seconds
                if previous_reservation:
                    spec['renews_reservation'] = previous_reservation['id']
                if recovery_authorization:
                    spec['booking_authorization'] = str(recovery_authorization)
            elif previous_reservation and previous_reservation['deadline'] > now:
                spec['resumes_reservation'] = previous_reservation['id']
                spec['deadline'] = min(spec['deadline'], previous_reservation['deadline'])
                spec['monotonic_deadline'] = min(spec['monotonic_deadline'], previous_reservation['monotonic_deadline'])
                spec['control_restarts_used'] = read(previous / 'control_restart.json', {}).get(
                    'count', previous_reservation.get('control_restarts_used', 0))
            if previous_reservation and (recovery_authorization or not new_booking):
                spec['recovery_predecessors'] = list(dict.fromkeys([
                    previous_reservation['id'], *previous_reservation.get('recovery_predecessors', [])]))
                save(local / 'CONTROL_ONLY.json', dict(reason='Recovery handoff; prior safety must be reconciled',
                     at=time.time(), predecessors=spec['recovery_predecessors']))
            save(local / 'reservation.json', spec)
            save(reservation / 'reservation.json', spec)
            save(base / 'current.json', dict(local=str(local), shared=str(reservation)))
            # A replacement watchdog must not inherit an earlier booking's
            # ownership token. It independently enforces the new recorded scope.
            watchdog_env = {key: value for key, value in os.environ.items()
                            if not key.startswith('COYOTE_BENCH_')}
            with (local / 'watchdog.log').open('ab') as log:
                child = subprocess.Popen(python_command(local / 'watchdog.py', local),
                                         stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                         start_new_session=True, env=watchdog_env)
            save(local / 'supervisor.json', identity(child.pid))
            save(reservation / 'supervisor.json', identity(child.pid))
            event(queue, key + ':start', f'Benchmark worker started; hard deadline {time.ctime(spec["deadline"])}. {reservation}')
            print('Worker detached. Deadline:', time.ctime(spec['deadline']))
            print('Local logs:', local)
            print('Use bench status or bench stop. Repeating start does not extend this deadline.')
            return local


def next_task(queue, reservation):
    remaining = reservation['deadline'] - time.time() - reservation['cleanup_seconds']
    candidates = []
    for path in (queue / 'experiments').glob('*/state.json'):
        state = read(path)
        if (state['phase'] == 'ready' and not state.get('recovery_required')
                and not (path.parent / 'PAUSED').exists()):
            candidates.append((state.get('priority', 0), state['submitted_at'], path.parent, state))
    for _, _, root, state in sorted(candidates, key=lambda row: (-row[0], row[1])):
        revision = root / 'revisions' / f'{state["revision"]:03d}'
        spec = read(revision / 'spec.json')
        if spec['benchmark']['max_session_seconds'] > remaining:
            continue
        run = Path(state['benchmark_run'])
        definition = read(run / 'definition.json')
        lease = Path(definition['environment']['lease'])
        if Path(str(lease) + '.bench-unsafe.json').exists():
            continue
        if definition['environment']['simulation'] != read(queue / 'config.json')['simulation']:
            raise RuntimeError('Simulation and hardware queues cannot mix')
        for session in read(run / 'state.json')['sessions']:
            if state['sessions'].get(session['id']) == 'passed':
                continue
            task = root / 'tasks' / f'{state["revision"]:03d}_{session["id"]}'
            if task.exists():
                # Existing claims, including uncertain ones, are never replayed.
                break
            task.mkdir(parents=True)
            attempt = run / 'sessions' / session['id'] / ('attempt_' + uuid.uuid4().hex[:8])
            attempt.mkdir(parents=True)
            save(task / 'claim.json', dict(reservation=reservation['id'], host=socket.gethostname(),
                                          at=time.time(), attempt=str(attempt), run=str(run),
                                          session=session, max_seconds=spec['benchmark']['max_session_seconds']))
            return task
    return None


def execute_task(task, local):
    claim = read(task / 'claim.json')
    run = Path(claim['run'])
    attempt = Path(claim['attempt'])
    session = claim['session']
    # The guardian and all its children inherit the watchdog token, including
    # runners that detach into their own sessions. Stage timeout remains bounded.
    command = python_command(task.parents[1] / 'engine/campaign_session.py', run, attempt,
                             session['variant'], session['round'])
    child = spawn_record(task / 'launch', command, run,
                         dict(os.environ, COYOTE_BENCH_TASK=str(task)))
    started = time.monotonic()
    last_inspection = 0
    while child.poll() is None:
        status = read(attempt / 'status.json', {})
        if status.get('status') == 'unsafe':
            save(task / 'result.json', dict(status='failed', safe=False, attempt=str(attempt),
                                            error=status.get('error', 'Unsafe device cleanup')))
            return False
        if time.monotonic() - started > claim['max_seconds']:
            # Do not unmap a stalled DMA transfer by terminating its process here.
            # Request cooperative cleanup; the reservation watchdog is the hard cap.
            (task / 'STOP').touch(exist_ok=True)
            save(task / 'timeout.json', dict(at=time.time(), scope='task_only',
                 reason='Task bound exceeded; guardian retained for safe cleanup'))
            save(task / 'result.json', dict(status='failed', safe=False, attempt=str(attempt),
                 error='Task timed out; cleanup remains unproven', guardian_retained=True))
            return False
        if time.monotonic() - last_inspection >= 5 and not (local / 'STOP').exists():
            reservation = read(local / 'reservation.json', {})
            if reservation:
                campaign_recovery.poll(Path(reservation['queue']), reservation, local,
                                       allow_recovery=False)
            last_inspection = time.monotonic()
        save(task / 'heartbeat.json', dict(at=time.time(), stage=status.get('stage')))
        time.sleep(1)
    status = read(attempt / 'status.json', {})
    if status.get('status') == 'passed':
        result = dict(status='passed', safe=True, attempt=str(attempt))
    elif (local / 'STOP').exists() and status.get('safe'):
        result = dict(status='interrupted', safe=True, attempt=str(attempt))
    else:
        result = dict(status='failed', safe=status.get('safe', False), attempt=str(attempt),
                      error=status.get('error', 'Guardian exited without completion evidence'))
    save(task / 'result.json', result)
    return result.get('safe', False)


def control_reconciled(queue, reservation):
    """A restarted controller may diagnose, but cannot replay unproven work."""
    for path in (queue / 'experiments').glob('*/tasks/*/claim.json'):
        claim = read(path)
        if claim.get('reservation') not in {reservation['id'], *reservation.get('recovery_predecessors', [])}:
            continue
        result = read(path.parent / 'result.json', {})
        if result.get('safe') is True:
            continue
        if not claim.get('attempt'):
            return False
        receipt = read(Path(claim['attempt']) / 'recovery_receipt.json', {})
        if (receipt.get('safe') is not True or receipt.get('status') != 'passed'
                or receipt.get('attempt') != claim['attempt']
                or receipt.get('device_quiescent') is not True
                or receipt.get('original_ownership_retired') is not True
                or not receipt.get('evidence')):
            return False
    return True


def ensure_gpu_agent(queue, local, reservation):
    from campaign_agents import enabled, start as start_agent
    if enabled(queue, 'gpu'):
        try:
            start_agent(queue, 'gpu', local)
        except Exception as error:
            event(queue, reservation['id'] + ':agent_start',
                  'GPU reasoning agent failed to start: ' + str(error), agent='benchmark')


def run(queue, local):
    reservation = read(local / 'reservation.json')
    shared = Path(reservation['shared'])
    ensure_gpu_agent(queue, local, reservation)
    with lock(queue / 'benchmark_host.lock'):
        while not (local / 'STOP').exists():
            ensure_gpu_agent(queue, local, reservation)
            # Quarantine pauses device experiments, not the control channel.
            # Read-only diagnostics remain possible while a guardian owns leases.
            if campaign_recovery.poll(queue, reservation, local):
                continue
            control_only = local / 'CONTROL_ONLY.json'
            if control_only.exists() and control_reconciled(queue, reservation):
                control_only.rename(local / ('control_reconciled_' + uuid.uuid4().hex + '.json'))
            if not (queue / 'PAUSED').exists() and not control_only.exists():
                with lock(queue / 'queue.lock', wait=True):
                    task = next_task(queue, reservation)
                if task:
                    save(shared / 'status.json', dict(status='running', task=str(task), at=time.time()))
                    event(queue, str(task) + ':start', 'Benchmark session started: ' + str(task))
                    if not execute_task(task, local):
                        campaign_recovery.enqueue_inspection(queue, task)
                        save(shared / 'status.json', dict(status='recovery_wait', task=str(task), at=time.time()))
                        event(queue, str(task) + ':diagnostic_wait',
                              'Benchmark paused for cleanup diagnostics; the booked worker remains available: ' + str(task),
                              agent='benchmark')
                    continue
            save(shared / 'status.json', dict(status='recovery_wait' if control_only.exists() else 'waiting',
                 at=time.time(), deadline=reservation['deadline']))
            time.sleep(2)
        save(shared / 'status.json', dict(status='stopped', at=time.time(), deadline=reservation['deadline']))
        pending = any(read(path)['phase'] not in {'complete', 'complete_provisional', 'cancelled', 'built_pending_benchmark'}
                      and not read(path).get('superseded_by')
                      for path in (queue / 'experiments').glob('*/state.json'))
        booking_ending = time.time() >= reservation['deadline'] - reservation['cleanup_seconds']
        if pending and booking_ending:
            event(queue, reservation['id'] + ':stop',
                  'Benchmark reservation ending with unfinished experiments. Book another slot and run bench start to continue.',
                  action_required=True)
        else:
            event(queue, reservation['id'] + ':stop', 'Benchmark worker stopping; unfinished work remains queued.')


def print_status(queue):
    config = read(queue / 'config.json')
    from campaign_agents import conversations
    for role in ('build', 'gpu'):
        status = conversations(queue, role)['status']
        print(role.title() + ' agent:', status.get('status'), status.get('host', ''),
              status.get('reason', status.get('error', '')),
              '(stale)' if status.get('stale') else '')
        if status.get('turn'):
            print('Agent turn:', status['turn'])
    current = read(local_base() / 'current.json', {})
    if current:
        local = Path(current['local'])
        reservation = read(local / 'reservation.json')
        print('Reservation ends:', time.ctime(reservation['deadline']))
        terminal = read(local / 'terminal.json', {})
        if terminal:
            print('Worker:', terminal)
        else:
            status = read(Path(reservation['shared']) / 'status.json', {})
            print('Worker:', status.get('status', 'starting'))
            if status.get('task'):
                print('Active session:', Path(status['task']).name)
                from campaign_progress import task_progress
                for line in task_progress(Path(status['task'])):
                    print(line)
            print('Watchdog:', read(local / 'heartbeat.json', {}))
    else:
        print('No local worker. Expected benchmark host:', config['benchmark_host'])
    for path in sorted((queue / 'experiments').glob('*/state.json')):
        state = read(path)
        if state.get('superseded_by'):
            print(state['name'], 'superseded by', Path(state['superseded_by']).name)
            continue
        print(state['name'], state['phase'])
        if state.get('error') and state['phase'] in {'needs_attention', 'repair_pending'}:
            print('Current blocker:', state['error'])


    for path in sorted((queue / 'preparations').glob('*/state.json')):
        state = read(path)
        request = read(path.parent / 'request.json', {})
        name = ','.join(request.get('requested_jobs', [path.parent.name]))
        if state.get('superseded_by'):
            print('Source preparation:', name, 'superseded by',
                  Path(state['superseded_by']).name)
            continue
        print('Source preparation:', name, state['phase'], state.get('error', ''))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--queue', type=Path, default=DEFAULT_QUEUE)
    sub = parser.add_subparsers(dest='action', required=True)
    sub.add_parser('start').add_argument('--for', dest='duration', default='5h')
    sub.add_parser('renew', help='Declare a new booking and replace the worker after safe cleanup').add_argument(
        '--for', dest='duration', default='5h')
    sub.add_parser('status')
    agents = sub.add_parser('agents', help='Attach a reasoning agent without restarting device work')
    agents.add_argument('operation', choices=['start'])
    agents.add_argument('--role', choices=['gpu', 'build'], default='gpu')
    logs = sub.add_parser('logs', help='Read the public agent conversation')
    logs.add_argument('--agent', choices=['gpu', 'build'], required=True)
    logs.add_argument('--follow', action='store_true')
    tell = sub.add_parser('tell', help='Queue an instruction for an agent')
    tell.add_argument('--agent', choices=['gpu', 'build'], default='gpu')
    tell.add_argument('--campaign')
    tell.add_argument('text')
    ui = sub.add_parser('ui', help='Open the user-only build and benchmark dashboard')
    ui.add_argument('--port', type=int, default=8765)
    ui.add_argument('--read-only', action='store_true')
    ui.add_argument('--stop', action='store_true')
    recovery = sub.add_parser('recover', help='Automatically resume control after legacy shutdown; preserve quarantine')
    recovery.add_argument('--for', dest='duration', help='Explicitly declare a new booked duration, e.g. 2h')
    sub.add_parser('stop')
    sub.add_parser('_run').add_argument('--local', type=Path, required=True)
    args = parser.parse_args()
    queue = args.queue.resolve()
    if args.action == 'start':
        start(queue, duration(args.duration))
    elif args.action == 'renew':
        renew(queue, duration(args.duration))
    elif args.action == 'status':
        print_status(queue)
    elif args.action == 'agents':
        from campaign_agents import start as start_agent
        local = None
        if args.role == 'gpu':
            local = Path(read(local_base() / 'current.json')['local'])
        print('Agent controller:', start_agent(queue, args.role, local, resume=True))
    elif args.action == 'tell':
        from campaign_agents import submit_message
        print(submit_message(queue, args.agent, args.text, args.campaign))
    elif args.action == 'logs':
        from campaign_agents import conversations
        cursor = 0
        while True:
            page = conversations(queue, args.agent, cursor)
            for item in page['events']:
                print(time.strftime('%H:%M:%S', time.localtime(item['at'])),
                      item['sender'], item['type'], item['text'], flush=True)
            previous = cursor
            cursor = page['cursor']
            if cursor != previous:
                continue
            if not args.follow:
                break
            time.sleep(2)
    elif args.action == 'ui':
        from dashboard import launch
        launch(queue, args.port, args.read_only, args.stop)
    elif args.action == 'recover':
        recover(queue, duration(args.duration) if args.duration else None)
    elif args.action == 'stop':
        current = read(local_base() / 'current.json')
        (Path(current['local']) / 'STOP').touch(exist_ok=True)
        print('Cleanup requested; the original hard deadline remains in effect.')
    else:
        run(queue, args.local)


if __name__ == '__main__':
    main()
