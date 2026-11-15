"""Bounded local handoff from a retiring legacy watchdog to maintained control.

The waiting supervisor touches no devices and never clears STOP or quarantine.
Its deadline comes from the existing booking or an explicit user declaration.
The replacement gets that same deadline with its own normal watchdog; waiting
does not extend the declared booking.
"""

import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time


def remaining(spec):
    return min(spec['deadline'] - time.time(), spec['monotonic_deadline'] - time.monotonic())


def schedule(queue, previous, authorization=None):
    from campaign_common import HERE, lock, read, save, spawn_record
    from runner import alive
    spec = read(previous / 'reservation.json')
    if authorization:
        from campaign_worker import recovery_booking
        limit = recovery_booking(previous, authorization)
    else:
        limit = spec
    if remaining(limit) <= spec['cleanup_seconds'] + 60:
        raise RuntimeError('Not enough existing booking time for automatic handoff')
    root = previous.parent / 'resume_handoffs' / previous.name
    with lock(root / 'schedule.lock', wait=True):
        launch = read(root / 'launch.json', {})
        if launch and alive(launch):
            if authorization and read(root / 'request.json').get('booking_authorization') != str(authorization):
                raise RuntimeError('A recovery handoff is already pending; its deadline cannot be replaced silently')
            print('Automatic recovery handoff already waiting; deadline unchanged.')
            return root
        if (root / 'intent.json').exists():
            raise RuntimeError('Prior handoff stopped; reconcile its result before another launch: ' + str(root))
        import shutil
        shutil.copy2(HERE / 'campaign_resume.py', root / 'resume.py')
        save(root / 'request.json', dict(queue=str(queue), previous=str(previous),
             orchestration=str(HERE), deadline=limit['deadline'],
             monotonic_deadline=limit['monotonic_deadline'], cleanup_seconds=spec['cleanup_seconds'],
             booking_authorization=str(authorization) if authorization else None))
        # This user-requested, device-free waiter must survive the old shutdown.
        # It has a separate bounded supervisor, not an extended device lifetime.
        env = {key: value for key, value in os.environ.items() if not key.startswith('COYOTE_BENCH_')}
        spawn_record(root, [sys.executable, '-B', str(root / 'resume.py'), 'supervise', str(root)],
                     root, env)
    print('Recovery handoff detached. It will resume automatically after the old watchdog exits.')
    print('Declared booking deadline:', time.ctime(limit['deadline']))
    return root


def save_local(path, value):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(value, indent=2) + '\n')
    temporary.replace(path)


def supervise(root):
    spec = json.loads((root / 'request.json').read_text())
    duration = remaining(spec)
    if duration <= 0:
        save_local(root / 'result.json', dict(status='expired'))
        return
    with (root / 'handoff.log').open('ab') as output:
        child = subprocess.Popen([sys.executable, '-B', str(root / 'resume.py'), 'wait', str(root)],
                                 stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
                                 start_new_session=True)
        try:
            code = child.wait(timeout=duration)
            if not (root / 'result.json').exists():
                save_local(root / 'result.json', dict(status='failed', returncode=code,
                           reason='Handoff exited without a completion receipt'))
        except subprocess.TimeoutExpired:
            # Only this waiter/process group. Device watchdogs have their own
            # sessions and unchanged hard deadlines; no device owner is adopted.
            os.killpg(child.pid, signal.SIGKILL)
            child.wait()
            save_local(root / 'result.json', dict(status='expired', at=time.time()))


def wait_and_resume(root):
    spec = json.loads((root / 'request.json').read_text())
    sys.path.insert(0, spec['orchestration'])
    from campaign_common import read
    from runner import alive
    previous = Path(spec['previous'])
    while remaining(spec) > spec['cleanup_seconds'] + 60:
        if not alive(read(previous / 'supervisor.json', {})):
            if not (previous / 'terminal.json').exists():
                raise RuntimeError('Old watchdog exited without terminal evidence; preserve quarantine')
            from campaign_worker import local_base, recover
            current = read(local_base() / 'current.json', {})
            if current.get('local') != str(previous):
                save_local(root / 'result.json', dict(status='superseded', current=current.get('local')))
                return
            if spec.get('booking_authorization'):
                replacement = recover(Path(spec['queue']), authorization=spec['booking_authorization'])
            else:
                replacement = recover(Path(spec['queue']))
            updated = read(replacement / 'reservation.json')
            if updated['deadline'] > spec['deadline'] or updated['monotonic_deadline'] > spec['monotonic_deadline']:
                raise RuntimeError('Recovery unexpectedly extended the booking')
            save_local(root / 'result.json', dict(status='resumed', local=str(replacement),
                       at=time.time(), deadline=updated['deadline'], quarantine_preserved=True))
            return
        time.sleep(1)
    save_local(root / 'result.json', dict(status='insufficient_time', at=time.time()))


if __name__ == '__main__':
    mode, path = sys.argv[1:]
    if mode == 'supervise':
        supervise(Path(path))
    elif mode == 'wait':
        wait_and_resume(Path(path))
    else:
        raise SystemExit('Unsupported handoff operation')
