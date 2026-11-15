"""Single delivery owner for notifications from maintained and frozen engines.

Holding notify.lock makes old workers skip their delivery pass; their events
continue to enter the shared outbox. No running benchmark or engine is modified.
"""

import argparse
import os
from pathlib import Path
import socket
import subprocess
import sys
import time

from campaign_common import DEFAULT_QUEUE, deliver_pending, lock, read, save
from runner import identity


def serve(queue):
    if socket.gethostname() != read(queue / 'config.json')['build_host']:
        raise RuntimeError('Notification dispatcher belongs on the build host')
    state = queue / 'notification_dispatcher'
    with lock(queue / 'notify.lock', wait=True):
        save(state / 'owner.json', dict(identity(os.getpid()), host=socket.gethostname()))
        while True:
            try:
                deliver_pending(queue)
                save(state / 'status.json', dict(status='running', at=time.time(), pid=os.getpid(),
                                                policy_version=3))
            except (OSError, ValueError) as error:
                save(state / 'status.json', dict(status='retrying', at=time.time(), error=str(error)))
            time.sleep(2)


def supervise(queue):
    state = queue / 'notification_dispatcher'
    with lock(state / 'supervisor.lock'):
        save(state / 'supervisor.json', dict(identity(os.getpid()), host=socket.gethostname()))
        while True:
            child = subprocess.Popen(
                [sys.executable, '-B', str(Path(__file__).resolve()), '--queue', str(queue), 'serve'],
                stdin=subprocess.DEVNULL,
            )
            code = child.wait()
            save(state / 'last_restart.json', dict(at=time.time(), returncode=code))
            time.sleep(5)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--queue', type=Path, default=DEFAULT_QUEUE)
    parser.add_argument('mode', choices=['serve', 'supervise'])
    args = parser.parse_args()
    if args.mode == 'serve':
        serve(args.queue.resolve())
    else:
        supervise(args.queue.resolve())
