#!/usr/bin/env python3
"""Prepare, repeat and supervise future experiments without replaying old campaigns."""

import argparse
from datetime import datetime
import difflib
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

import yaml
from execution_policy import policy

from bench_common import deliver, hashes, lock, notify, read, session_alive, sha, validation_labels, verify
from runner import identity, save

HERE = Path(__file__).resolve().parent
ENGINE = ['benchctl.py', 'bench_common.py', 'bench_session.py', 'bench_report.py', 'bench_admission.py', 'runner.py', 'execution_policy.py']
DEFAULTS = {'rounds': 2, 'reverse_alternate_rounds': True, 'warmups': 20,
            'repetitions': 200, 'timeout_seconds': 7200}
LIVE_GUARDIANS = {}


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_-]+', value):
        raise ValueError('Use nonempty letters, digits, underscore or hyphen for IDs')
    return value


def asset(path, expected=None):
    path = Path(path).resolve(strict=True)
    digest = sha(path)
    if expected and digest != expected:
        raise ValueError('Asset hash mismatch: ' + str(path))
    return {'path': str(path), 'sha256': digest, 'bytes': path.stat().st_size}


def resolve(path):
    raw = yaml.safe_load(path.read_text())
    allowed = {'schema', 'name', 'revision', 'purpose', 'adapter', 'environment',
               'variants', 'inputs', 'assets', 'protocol', 'metrics', 'report', 'notifications', 'execution_policy'}
    if not isinstance(raw, dict) or set(raw) - allowed or raw.get('schema') != 1:
        raise ValueError('Invalid specification keys or schema version')
    identifier(raw['name'])
    identifier(raw['revision'])
    if not raw.get('purpose'):
        raise ValueError('An experiment purpose is required')
    spec = json.loads(json.dumps(raw))
    spec['execution_policy'] = policy(raw.get('execution_policy', 'iterative'))
    protocol = dict(DEFAULTS, **raw.get('protocol', {}))
    if set(protocol) != set(DEFAULTS):
        raise ValueError('Unknown protocol option')
    for key in ['rounds', 'repetitions', 'timeout_seconds', 'warmups']:
        if type(protocol[key]) is not int or protocol[key] < (0 if key == 'warmups' else 1):
            raise ValueError('Invalid protocol count: ' + key)
    if type(protocol['reverse_alternate_rounds']) is not bool:
        raise ValueError('reverse_alternate_rounds must be boolean')
    spec['protocol'] = protocol
    base = path.parent
    source = (base / raw['adapter']['root']).resolve(strict=True)
    entry = Path(raw['adapter']['entry'])
    if entry.is_absolute() or '..' in entry.parts or not (source / entry).is_file():
        raise ValueError('Adapter entry must be a file inside its source root')
    if any(p.is_symlink() for p in source.rglob('*')):
        raise ValueError('Adapter source must not contain symlinks')
    spec['adapter'] = {'entry': str(entry)}
    environment = spec['environment']
    if set(environment) - {'require', 'packages', 'lease', 'device', 'affinity', 'simulation'}:
        raise ValueError('Unknown environment option')
    if not environment.get('device') or not environment.get('lease'):
        raise ValueError('Device identity requirements and shared lease are required')
    if not environment.get('require', {}).get('host'):
        raise ValueError('An explicit benchmark host is required')
    environment.setdefault('packages', {})
    environment.setdefault('simulation', False)
    environment['lease'] = str((base / environment['lease']).resolve())
    spec['notifications'] = raw.get('notifications', True)
    if type(spec['notifications']) is not bool:
        raise ValueError('notifications must be boolean')
    assets = [asset(base / item['path'], item.get('sha256')) for item in raw.get('assets', [])]
    if not spec['inputs'] or not spec['variants']:
        raise ValueError('At least one input and variant are required')
    for category in ['inputs', 'variants']:
        names = [identifier(item['id']) for item in spec[category]]
        if len(names) != len(set(names)):
            raise ValueError('Duplicate ' + category + ' IDs')
    for item in spec['inputs']:
        resolved = asset(base / item['path'], item.get('sha256'))
        item.update(resolved)
        item.setdefault('group', 'primary')
        assets.append(resolved)
    for variant in spec['variants']:
        variant.setdefault('label', variant['id'])
        variant.setdefault('settings', {})
        if 'image' not in variant:
            continue  # CPU/GPU-only adapters may have no programmable image.
        selection = variant['image']
        manifest = (base / selection['manifest']).resolve()
        accepted = read(manifest)[selection['job']]
        if accepted['verification']['status'] != 'passed':
            raise ValueError('Image build is not accepted')
        entry_name = selection.get('artifact', 'build/bitstreams/cyt_top.bit')
        record = accepted['files'][entry_name]
        image_path = Path(record['path'])
        if not image_path.is_absolute():
            image_path = manifest.parent / image_path
        image = asset(image_path, record['sha256'])
        variant['image'] = dict(image, build_manifest=str(manifest), build_job=selection['job'])
        assets.extend([asset(manifest), image])
    spec['assets'] = list({a['path']: a for a in assets}.values())
    metrics = spec['metrics']
    if not metrics:
        raise ValueError('At least one measured metric is required')
    for name, metric in metrics.items():
        identifier(name)
        if not all(metric.get(k) for k in ['unit', 'start', 'end', 'residency']):
            raise ValueError('Each metric needs unit, start, end and residency')
    report = spec.setdefault('report', {})
    admission = report.setdefault('scientific_admission', 'standard')
    if admission not in {'standard', 'provisional'}:
        raise ValueError('Unknown scientific admission policy')
    if admission == 'provisional' and not report.get('waiver_reason'):
        raise ValueError('Provisional collection requires an explicit waiver reason')
    primary = report.get('primary_metric')
    if primary not in metrics:
        raise ValueError('report.primary_metric must name a measured metric')
    metrics[primary]['required'] = True
    if report.get('baseline') and report['baseline'] not in [v['id'] for v in spec['variants']]:
        raise ValueError('Unknown comparison baseline')
    report.setdefault('recipes', [])
    return spec, source


def new_root(output, name):
    stamp = datetime.now().astimezone().strftime('%Y-%m-%d_%H%M%S')
    root = output / f'{stamp}_{name}_{uuid.uuid4().hex[:8]}'
    root.mkdir(parents=True)
    return root.resolve()


def finish_prepare(root, spec, lineage):
    save(root / 'definition.json', spec)
    save(root / 'lineage.json', lineage)
    save(root / 'seal.json', {'definition_sha256': sha(root / 'definition.json'),
                            'snapshot': hashes(root / 'snapshot')})
    schedule = []
    for round_id in range(1, spec['protocol']['rounds'] + 1):
        variants = list(spec['variants'])
        if spec['protocol']['reverse_alternate_rounds'] and round_id % 2 == 0:
            variants.reverse()
        for variant in variants:
            schedule.append({'id': f'round_{round_id:02d}_{variant["id"]}',
                             'round': round_id, 'variant': variant['id'], 'attempts': [],
                             'status': 'pending'})
    save(root / 'state.json', {'status': 'prepared', 'sessions': schedule,
                             'execution': 'pending', 'correctness': 'pending',
                             'repeatability': 'pending', 'report_review': 'pending'})
    (root / 'notifications').mkdir()
    return root


def prepare(path, output, parent=None):
    spec, source = resolve(path.resolve())
    root = new_root(output, spec['name'])
    snapshot = root / 'snapshot'
    snapshot.mkdir()
    shutil.copytree(source, snapshot / 'adapter', ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    (snapshot / 'engine').mkdir()
    for name in ENGINE:
        shutil.copy2(HERE / name, snapshot / 'engine' / name)
    shutil.copy2(path, root / 'source_spec.yaml')
    lineage = {'operation': 'prepare', 'created_at': datetime.now().astimezone().isoformat()}
    if parent:
        old = verify(parent)
        lineage.update(operation='derive', parent=str(parent),
                       parent_definition_sha256=sha(parent / 'definition.json'))
        difference = difflib.unified_diff(json.dumps(old, indent=2, sort_keys=True).splitlines(),
                                         json.dumps(spec, indent=2, sort_keys=True).splitlines(),
                                         fromfile='parent', tofile='derived', lineterm='')
        (root / 'definition.diff').write_text('\n'.join(difference) + '\n')
        if old == spec:
            raise ValueError('Unchanged definition: use repeat instead')
    return finish_prepare(root, spec, lineage)


def repeat(parent, output):
    spec = verify(parent)
    root = new_root(output, spec['name'])
    shutil.copytree(parent / 'snapshot', root / 'snapshot')
    return finish_prepare(root, spec, {'operation': 'repeat', 'parent': str(parent),
                                      'parent_definition_sha256': sha(parent / 'definition.json'),
                                      'created_at': datetime.now().astimezone().isoformat()})


def verify_session(path):
    state = read(path / 'status.json')
    if state.get('status') != 'passed' or not state.get('safe') or not state.get('eligible'):
        raise ValueError('Session is not eligible')
    for name, digest in read(path / 'evidence.json').items():
        if sha(path / name) != digest:
            raise ValueError('Completed session evidence changed: ' + str(path / name))


def launch(run, session, attempt, recover=False):
    command = [sys.executable, '-B', str(run / 'snapshot/engine/bench_session.py'),
               str(run), str(attempt), session['variant'], str(session['round'])]
    if recover:
        command.append('--recover')
    # Intent is durable before spawning. An interrupted launch is inspected,
    # never silently repeated by a second controller.
    save(attempt / 'launch_intent.json', {'command': command, 'at': time.time()})
    with (attempt / 'guardian.log').open('ab') as log:
        child = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log,
                                 stderr=subprocess.STDOUT, start_new_session=True)
    LIVE_GUARDIANS[child.pid] = child
    save(attempt / 'launch_identity.json', identity(child.pid))
    return child


def watch(run, attempt, child=None, recovery_requested=False):
    while True:
        deliver(run)
        status = read(attempt / 'status.json') if (attempt / 'status.json').exists() else {}
        if recovery_requested and (attempt / 'RECOVER').exists() and session_alive(attempt):
            time.sleep(0.2)
            continue
        recovery_requested = False
        if status.get('status') == 'unsafe':
            return status
        if child:
            live = child.poll() is None
        else:
            live = session_alive(attempt)
            if not live and (attempt / 'launch_identity.json').exists():
                from runner import alive
                live = alive(read(attempt / 'launch_identity.json'))
        if not live:
            if child:
                LIVE_GUARDIANS.pop(child.pid, None)
            for pid, guardian in list(LIVE_GUARDIANS.items()):
                if guardian.poll() is not None:
                    del LIVE_GUARDIANS[pid]
            return status or {'status': 'interrupted', 'safe': False}
        time.sleep(0.2)


def run_campaign(run, resume=False):
    with lock(run / 'controller.lock'):
        state = read(run / 'state.json')
        try:
            spec = verify(run, host=True)
        except BaseException as error:
            state.update(status='needs_attention', error=repr(error))
            save(run / 'state.json', state)
            notify(run, 'preflight:' + str(time.time_ns()),
                   f'Benchmark preflight stopped: {error}. {run}', action_required=True)
            deliver(run)
            raise
        if state['status'] == 'complete':
            deliver(run)
            return
        if state['status'] != 'prepared' and not resume:
            raise ValueError('Existing run requires explicit resume')
        state['status'] = 'running'
        save(run / 'state.json', state)
        notify(run, 'started', f'Benchmark run started: {run}')
        try:
            for session in state['sessions']:
                if session['status'] == 'passed':
                    verify_session(run / session['attempts'][-1])
                    continue
                if session['attempts']:
                    previous = run / session['attempts'][-1]
                    if (previous / 'launch_intent.json').exists() and not any(
                        (previous / name).exists() for name in ['launch_identity.json', 'identity.json', 'status.json']
                    ):
                        raise RuntimeError('Ambiguous launch: inspect processes before recovery')
                    current = read(previous / 'status.json') if (previous / 'status.json').exists() else {}
                    if current.get('status') == 'unsafe':
                        (previous / 'RECOVER').touch()
                    result = watch(run, previous, recovery_requested=current.get('status') == 'unsafe')
                    if result.get('status') == 'passed':
                        verify_session(previous)
                        session['status'] = 'passed'
                        save(run / 'state.json', state)
                        continue
                    if not result.get('safe'):
                        if session_alive(previous):
                            raise RuntimeError('Unsafe guardian retains lease; inspect recovery result')
                        child = launch(run, session, previous, recover=True)
                        result = watch(run, previous, child)
                        if not result.get('safe'):
                            raise RuntimeError('Recovery did not establish device safety')
                attempt = run / 'sessions' / session['id'] / f'attempt_{len(session["attempts"]) + 1:02d}'
                attempt.mkdir(parents=True)
                session['attempts'].append(str(attempt.relative_to(run)))
                session['status'] = 'running'
                save(run / 'state.json', state)
                notify(run, str(attempt) + ':start', f'Benchmark session started: {attempt}')
                child = launch(run, session, attempt)
                result = watch(run, attempt, child)
                if result.get('status') != 'passed':
                    session['status'] = 'failed'
                    raise RuntimeError(f'Session stopped: {session["id"]}: {result}')
                verify_session(attempt)
                session['status'] = 'passed'
                save(run / 'state.json', state)
            state.update(execution='passed', status='reporting', **validation_labels(run))
            save(run / 'state.json', state)
            output = render(run)
            state.update(status='complete', report=str(output), repeatability='reported',
                         report_review='automated_passed_visual_pending')
            save(run / 'state.json', state)
            notify(run, 'complete', f'Benchmark complete; automated checks passed, visual review pending: {output}')
        except BaseException as error:
            state.update(status='needs_attention', error=repr(error))
            if state['execution'] != 'passed':
                state.update(execution='stopped', correctness='incomplete')
            save(run / 'state.json', state)
            notify(run, 'failure:' + str(time.time_ns()),
                   f'Benchmark stopped: {error}. {run}', action_required=True)
            deliver(run)
            raise
        deliver(run)


def render(run, output=None, recipe=None, renderer=None):
    spec = verify(run)
    for session in read(run / 'state.json')['sessions']:
        if session['status'] != 'passed':
            raise ValueError('Report requires every scheduled session to pass')
        verify_session(run / session['attempts'][-1])
    if output is None:
        output = run / 'reports'
    destination = new_root(output, spec['name'] + '_report')
    # An explicit presentation revision may use a maintained renderer while the
    # measured engine and all trial evidence remain sealed and verified.
    if renderer is None:
        if (run / 'admission_decision.json').exists():
            # Frozen renderers predate explicit admission decisions.
            validation_labels(run)
            renderer = Path(__file__).resolve().parent / 'bench_report.py'
        else:
            renderer = run / 'snapshot/engine/bench_report.py'
    command = [sys.executable, '-B', str(renderer),
               str(run), str(destination)]
    if recipe:
        command.extend(['--recipe', str(recipe.resolve())])
    with (destination / 'generation.log').open('w') as log:
        subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, check=True)
    return destination


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    for name in ['prepare', 'derive']:
        p = sub.add_parser(name)
        if name == 'derive':
            p.add_argument('parent', type=Path)
            p.add_argument('--spec', type=Path, required=True)
        else:
            p.add_argument('spec', type=Path)
        p.add_argument('--output', type=Path, required=True)
    p = sub.add_parser('repeat')
    p.add_argument('run', type=Path)
    p.add_argument('--output', type=Path, required=True)
    for name in ['run', 'resume', 'status', 'report', 'notify']:
        p = sub.add_parser(name)
        p.add_argument('run', type=Path)
        if name == 'report':
            p.add_argument('--output', type=Path)
            p.add_argument('--recipe', type=Path)
    args = parser.parse_args()
    if args.command in ['run', 'resume', 'report', 'notify']:
        root = args.run.resolve()
        frozen = root / 'snapshot/engine/benchctl.py'
        if frozen.resolve() != Path(__file__).resolve():
            # A repeat must retain the execution implementation too, rather
            # than silently inherit later controller behavior changes.
            verify(root)
            os.execv(sys.executable, [sys.executable, '-B', str(frozen), *sys.argv[1:]])
    if args.command in ['prepare', 'derive']:
        parent = args.parent.resolve() if args.command == 'derive' else None
        print(prepare(args.spec, args.output.resolve(), parent))
    elif args.command == 'repeat':
        print(repeat(args.run.resolve(), args.output.resolve()))
    elif args.command == 'status':
        state = read(args.run / 'state.json')
        print(json.dumps(state, indent=2))
    elif args.command == 'notify':
        with lock(args.run / 'controller.lock'):
            deliver(args.run.resolve())
    elif args.command == 'report':
        with lock(args.run / 'controller.lock'):
            output = render(args.run.resolve(), args.output, args.recipe)
            state = read(args.run / 'state.json')
            state.update(status='complete', execution='passed',
                         repeatability='reported', report=str(output),
                         report_review='automated_passed_visual_pending', **validation_labels(args.run))
            state.pop('error', None)
            save(args.run / 'state.json', state)
            print(output)
    else:
        run_campaign(args.run.resolve(), args.command == 'resume')


if __name__ == '__main__':
    main()
