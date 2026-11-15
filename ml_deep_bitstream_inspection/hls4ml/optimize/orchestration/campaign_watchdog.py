"""Local-disk deadline supervisor; intentionally independent of NFS and imports.

All benchmark children inherit a random ownership token. Discovery includes
children that create new sessions or outlive their parent. We also retain PID
start identities, so clearing an environment does not lose an observed child.
Only the current user's processes are eligible for signals.
"""

import fcntl
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time


def identity(pid):
    try:
        path = Path('/proc') / str(pid)
        if path.stat().st_uid != os.getuid():
            return None
        fields = (path / 'stat').read_text().rsplit(')', 1)[1].split()
        if fields[0] == 'Z':
            return None
        return dict(pid=pid, start=fields[19], parent=int(fields[1]))
    except (OSError, IndexError, ValueError):
        return None


def owned(token, known):
    marker = ('COYOTE_BENCH_OWNER=' + token).encode()
    result = {}
    candidates = {}
    for path in Path('/proc').glob('[0-9]*'):
        pid = int(path.name)
        current = identity(pid)
        if not current or pid == os.getpid():
            continue
        candidates[pid] = current
        previous = known.get(pid)
        if previous and previous['start'] == current['start']:
            result[pid] = current
            continue
        try:
            if marker in (path / 'environ').read_bytes().split(b'\0'):
                result[pid] = current
        except OSError:
            pass
    # Follow descendants even when exec deliberately replaced the environment.
    while True:
        children = {pid: record for pid, record in candidates.items()
                    if record['parent'] in result and pid not in result}
        if not children:
            break
        result.update(children)
    return result


def send(records, signum):
    for pid, record in records.items():
        current = identity(pid)
        if current and current['start'] == record['start']:
            try:
                os.kill(pid, signum)
            except ProcessLookupError:
                pass


def save(path, value):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(value, indent=2) + '\n')
    temporary.replace(path)


def supervise(root):
    spec = json.loads((root / 'reservation.json').read_text())
    with (root.parent / 'host.lock').open('a') as lease:
        fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
        # Deadlines were recorded before launch; retries cannot buy extra time.
        remaining = min(spec['deadline'] - time.time(),
                        spec['monotonic_deadline'] - time.monotonic())
        if remaining <= 0:
            raise RuntimeError('Reservation already expired')
        env = dict(os.environ, COYOTE_BENCH_OWNER=spec['token'],
                   COYOTE_BENCH_LOCAL=str(root),
                   COYOTE_BENCH_DEADLINE=str(spec['deadline']),
                   COYOTE_BENCH_STOP=str(root / 'STOP'))
        with (root / 'worker.log').open('ab') as log:
            child = subprocess.Popen(spec['command'], env=env, stdin=subprocess.DEVNULL,
                                     stdout=log, stderr=subprocess.STDOUT,
                                     start_new_session=True)
        known = {child.pid: identity(child.pid)}
        known = {pid: record for pid, record in known.items() if record}
        terminated = False
        stopping_at = None
        restarts = spec.get('control_restarts_used', 0)
        next_restart = 0
        while True:
            remaining = min(spec['deadline'] - time.time(),
                            spec['monotonic_deadline'] - time.monotonic())
            known = owned(spec['token'], known)
            if remaining <= spec['cleanup_seconds']:
                (root / 'STOP').touch(exist_ok=True)
            if (root / 'STOP').exists() and stopping_at is None:
                stopping_at = time.monotonic()
            manual_remaining = float('inf')
            if stopping_at is not None:
                manual_remaining = spec['cleanup_seconds'] - (time.monotonic() - stopping_at)
            limit = min(remaining, manual_remaining)
            if limit <= min(10, spec['cleanup_seconds'] / 4) and not terminated:
                send(known, signal.SIGTERM)
                terminated = True
            if limit <= 0:
                # Freeze the observed tree before killing to prevent ordinary
                # child launches racing the final sweep. No unrelated PIDs enter it.
                send(known, signal.SIGSTOP)
                known = owned(spec['token'], known)
                send(known, signal.SIGKILL)
                save(root / 'terminal.json', dict(status='deadline', forced=bool(known),
                                                 at=time.time(), pids=sorted(known)))
                return
            exited = child.poll() is not None
            restartable = (spec.get('restart_control', False) and stopping_at is None
                           and remaining > spec['cleanup_seconds'] + 30)
            if exited and restartable:
                # A control-process crash is not a booking cancellation. Keep
                # the GPU diagnostic agent and old guardians supervised. The
                # replacement worker starts with device dispatch fenced off.
                save(root / 'CONTROL_ONLY.json', dict(reason='Control worker exited',
                     returncode=child.returncode, at=time.time(), restarts=restarts))
                if restarts < spec.get('max_control_restarts', 3) and time.monotonic() >= next_restart:
                    restarts += 1
                    next_restart = time.monotonic() + 5
                    with (root / 'worker.log').open('ab') as log:
                        child = subprocess.Popen(spec['command'], env=env, stdin=subprocess.DEVNULL,
                                                 stdout=log, stderr=subprocess.STDOUT,
                                                 start_new_session=True)
                    record = identity(child.pid)
                    if record:
                        known[child.pid] = record
                    save(root / 'control_restart.json', dict(at=time.time(), count=restarts,
                         pid=child.pid, deadline=spec['deadline'], scope='control_only'))
                save(root / 'heartbeat.json', dict(at=time.time(), remaining_seconds=max(0, limit),
                     pids=sorted(known), stopping=False, control_restarts=restarts,
                     control_restart_exhausted=restarts >= spec.get('max_control_restarts', 3)
                     and child.poll() is not None))
                time.sleep(0.5)
                continue
            if exited and not known:
                save(root / 'terminal.json', dict(status='exited', returncode=child.returncode,
                                                 forced=terminated, at=time.time()))
                return
            if exited and stopping_at is None:
                (root / 'STOP').touch(exist_ok=True)
                stopping_at = time.monotonic()
            save(root / 'heartbeat.json', dict(at=time.time(), remaining_seconds=max(0, limit),
                                              pids=sorted(known), stopping=stopping_at is not None))
            time.sleep(min(0.5, max(0.01, limit)))


if __name__ == '__main__':
    supervise(Path(sys.argv[1]))
