"""Independent board-session guardian; unsafe cleanup retains the device lease."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from bench_common import (deliver, environment, hashes, lock, notify, read,
                          validate_trials, verify)
from runner import alive, group_alive, identity, save
from execution_policy import smoke_inputs


def stage(run, attempt, spec, variant, round_id, name, sequence):
    directory = attempt / f'{sequence:02d}_{name}'
    directory.mkdir()
    workloads = list(spec['inputs'])
    if spec['protocol']['reverse_alternate_rounds'] and round_id % 2 == 0:
        workloads.reverse()
    execution_policy = spec.get('execution_policy', 'strict')
    if name == 'admit' and execution_policy == 'iterative':
        workloads = smoke_inputs(workloads)
    request = {
        'stage': name, 'run': str(run), 'attempt_dir': str(attempt),
        'attempt': attempt.name, 'round': round_id, 'variant': variant,
        'inputs': workloads, 'protocol': spec['protocol'],
        'metrics': spec['metrics'], 'environment': spec['environment'],
        'assets': spec['assets'],
        'execution_policy': execution_policy,
        'output': str(directory / 'output.json'),
    }
    save(directory / 'request.json', request)
    direct = (run / 'snapshot/adapter/direct_collection.json').is_file()
    if direct and name in {'admit', 'validate'}:
        output = dict(status='skipped_by_user', validation_status='not_run',
                      scientific_admission='provisional', eligible_for_primary_results=False)
        save(directory / 'output.json', output)
        return output
    save(attempt / 'status.json', {'status': 'running', 'stage': name,
                                 'heartbeat': time.time()})
    command = [sys.executable, str(run / 'snapshot/engine/runner.py'),
               str(directory), str(directory), str(spec['protocol']['timeout_seconds']),
               sys.executable, '-B', str(run / 'snapshot/adapter' / spec['adapter']['entry']),
               str(directory / 'request.json')]
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1')
    with (directory / 'supervisor.log').open('ab') as log:
        process = subprocess.Popen(command, env=env, stdout=log, stderr=subprocess.STDOUT,
                                   stdin=subprocess.DEVNULL, start_new_session=True)
        save(directory / 'launch.json', {'identity': identity(process.pid)})
        while process.poll() is None:
            save(attempt / 'status.json', {'status': 'running', 'stage': name,
                                         'heartbeat': time.time()})
            deliver(run)
            time.sleep(0.05 if spec['environment']['simulation'] else 2)
        if group_alive(process.pid):
            raise RuntimeError('Stage supervisor exited with live descendants')
    result = read(directory / 'exit.json')
    if result['returncode'] != 0:
        raise RuntimeError(f'{name} failed: {result.get("error", result["returncode"])}')
    output = read(directory / 'output.json')
    if output.get('status') != 'passed':
        raise ValueError(f'{name} did not pass: {output}')
    if name == 'preflight' and output.get('device_identity') != spec['environment']['device']:
        raise ValueError('Adapter did not verify the declared device identity')
    if name == 'admit' and not output.get('checks'):
        raise ValueError('Admission must record the checks actually performed')
    if name == 'collect':
        path = directory / 'trials.jsonl'
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        if not direct:
            validate_trials(rows, spec, variant, workloads, round_id, attempt.name)
    if name == 'cleanup' and output.get('safe') is not True:
        raise ValueError('Cleanup did not establish safe drain')
    return output


def active_descendants(attempt):
    for path in attempt.glob('*/launch.json'):
        record = read(path)['identity']
        if record and (alive(record) or group_alive(record['pid'])):
            return True
    return False


def execute(run, attempt, variant_id, round_id, recover=False):
    with lock(attempt / 'guardian.lock'):
        save(attempt / 'identity.json', identity(os.getpid()))
        spec = verify(run, host=True)
        if spec['environment'].get('affinity'):
            os.sched_setaffinity(0, set(spec['environment']['affinity']))
        variant = next(v for v in spec['variants'] if v['id'] == variant_id)
        lease_path = Path(spec['environment']['lease'])
        quarantine = Path(str(lease_path) + '.bench-unsafe.json')
        sequence = len(list(attempt.glob('*/request.json')))
        failure = 'Interrupted session; explicit recovery required' if recover else None
        with lock(lease_path):
            if quarantine.exists() and read(quarantine)['attempt'] != str(attempt):
                raise RuntimeError('Device quarantined by another session: ' + str(quarantine))
            if active_descendants(attempt):
                raise RuntimeError('Previous stage still alive; refusing duplicate device access')
            save(quarantine, {'run': str(run), 'attempt': str(attempt),
                              'reason': 'Session owns device until successful cleanup'})
            save(attempt / 'environment_before.json', environment(spec['environment']['packages']))
            try:
                if not recover:
                    for name in ['preflight', 'setup', 'admit', 'collect', 'validate']:
                        stage(run, attempt, spec, variant, round_id, name, sequence)
                        sequence += 1
            except BaseException as error:
                failure = repr(error)
                notify(run, str(attempt) + ':failure', f'Benchmark stopped: {variant_id}: {failure}. {run}')
                sequence = len(list(attempt.glob('*/request.json')))
            # Never release the hardware to another experiment before the
            # adapter explicitly confirms drain/reset safety.
            while True:
                try:
                    if active_descendants(attempt):
                        raise RuntimeError('A prior stage still owns live processes; cleanup deferred')
                    stage(run, attempt, spec, variant, round_id, 'cleanup', sequence)
                    quarantine.unlink()
                    break
                except BaseException as error:
                    failure = failure or repr(error)
                    save(attempt / 'status.json', {'status': 'unsafe', 'error': repr(error),
                                                 'lease_retained': True})
                    diagnostic_queued = False
                    task = os.environ.get('COYOTE_BENCH_TASK')
                    local = os.environ.get('COYOTE_BENCH_LOCAL')
                    if task and local:
                        try:
                            from campaign_recovery import enqueue_inspection
                            reservation = read(Path(local) / 'reservation.json')
                            enqueue_inspection(Path(reservation['queue']), Path(task))
                            diagnostic_queued = True
                        except (OSError, ValueError, KeyError, RuntimeError):
                            pass
                    message = f'Device lease retained; cleanup unproven. {attempt}'
                    if diagnostic_queued:
                        message += ' GPU-host diagnostics queued; no user action currently required.'
                    else:
                        message += ' No recovery dispatcher available; explicit reconciliation required.'
                    notify(run, str(attempt) + ':unsafe', message,
                           action_required=not diagnostic_queued)
                    while not (attempt / 'RECOVER').exists():
                        deliver(run)
                        time.sleep(1)
                    save(attempt / 'status.json', {'status': 'recovering', 'lease_retained': True})
                    (attempt / 'RECOVER').unlink()
                    sequence = len(list(attempt.glob('*/request.json')))
            save(attempt / 'environment_after.json', environment(spec['environment']['packages']))
            if failure:
                save(attempt / 'status.json', {'status': 'failed', 'error': failure,
                                             'safe': True, 'eligible': False})
            else:
                verify(run, host=True)
                evidence = hashes(attempt)
                evidence.pop('status.json', None)
                evidence.pop('guardian.lock', None)
                evidence.pop('identity.json', None)
                evidence.pop('guardian.log', None)
                save(attempt / 'evidence.json', evidence)
                save(attempt / 'status.json', {'status': 'passed', 'safe': True,
                                             'eligible': True,
                                             'scientific_admission': spec['report'].get('scientific_admission', 'standard'),
                                             'eligible_for_primary_results': spec['report'].get('scientific_admission') != 'provisional'})
                if (run / 'snapshot/adapter/direct_collection.json').is_file():
                    result = read(attempt / 'status.json')
                    result.update(validation_status='not_run', eligible_for_primary_results=False)
                    save(attempt / 'status.json', result)
            deliver(run)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('run', type=Path)
    parser.add_argument('attempt', type=Path)
    parser.add_argument('variant')
    parser.add_argument('round', type=int)
    parser.add_argument('--recover', action='store_true')
    args = parser.parse_args()
    try:
        execute(args.run, args.attempt, args.variant, args.round, args.recover)
    except BaseException as error:
        save(args.attempt / 'status.json', {'status': 'failed', 'error': repr(error),
                                          'safe': False, 'eligible': False})
        notify(args.run, str(args.attempt) + ':guardian_failure',
               f'Benchmark guardian stopped: {error}. Inspect {args.attempt}',
               action_required=True)
        deliver(args.run)
        raise
