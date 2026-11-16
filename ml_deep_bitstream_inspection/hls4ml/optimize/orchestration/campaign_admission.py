#!/usr/bin/env python3
"""Record explicit user admission for completed validated benchmark observations."""

import argparse
from pathlib import Path
import socket

from bench_admission import DECISION_FILE, create_decision, resolve_admission
from bench_common import lock as run_lock
from campaign_common import DEFAULT_QUEUE, lock, read, save, sha


def admit(queue, root, reason):
    queue = queue.resolve()
    root = root.resolve()
    if root.parent != queue / 'experiments':
        raise ValueError('Unregistered campaign owner')
    if socket.gethostname() != read(queue / 'config.json')['build_host']:
        raise RuntimeError('Admission must be recorded on the coordinator host')
    with lock(queue / 'queue.lock', wait=True):
        state = read(root / 'state.json')
        if state['phase'] not in {'complete', 'complete_provisional'}:
            raise ValueError('Admission requires a completed campaign')
        if state.get('recovery_required'):
            raise ValueError('Admission cannot resolve device recovery')
        run = Path(state['benchmark_run']).resolve()
        revision = root / 'revisions' / f"{state['revision']:03d}"
        if not run.is_relative_to(revision / 'measurements'):
            raise ValueError('Benchmark run does not belong to the selected revision')
        with run_lock(run / 'controller.lock'):
            path = run / DECISION_FILE
            before = read(run / 'state.json')
            if not path.exists():
                decision = create_decision(run, reason)
                save(root / 'admissions' / f"revision_{state['revision']:03d}_before.json",
                     dict(campaign_state=state, run_state=before))
                save(path, decision)
            elif read(path)['reason'] != reason:
                raise ValueError('A different admission decision already exists')
            labels = resolve_admission(run)
            save(root / 'admissions' / f"revision_{state['revision']:03d}.json",
                 dict(run=str(run), revision=state['revision'], decision=str(path),
                      decision_sha256=sha(path), labels=labels))
            before.update(status='complete', **labels)
            save(run / 'state.json', before)
            state.update(phase='complete', **labels)
            save(root / 'state.json', state)
            return path


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('campaign', type=Path)
    parser.add_argument('--queue', type=Path, default=DEFAULT_QUEUE)
    parser.add_argument('--reason', required=True)
    arguments = parser.parse_args()
    print(admit(arguments.queue, arguments.campaign, arguments.reason))
