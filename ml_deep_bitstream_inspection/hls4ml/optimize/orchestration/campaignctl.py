#!/usr/bin/env python3
"""Shared experiment queue: deterministic scheduling around buildctl/benchctl."""

import argparse
import copy
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import socket
import subprocess
import sys
import time
import uuid

import yaml

import benchctl
from bench_admission import resolve_admission
from execution_policy import policy
from campaign_common import (BENCH_HOST, BUILD_HOST, DEFAULT_QUEUE, HERE, REPO,
                             deliver, engine_snapshot, event, launch_alive, lock,
                             python_command, read, save, sha, snapshot, spawn_record,
                             tree, utc_stamp)
from runner import alive

TERMINAL = {'complete', 'complete_provisional', 'needs_attention', 'cancelled'}
BUILD_TERMINAL = {'passed', 'needs_attention', 'blocked', 'cancelled', 'deferred'}


def initialize(queue, simulation=False):
    queue.mkdir(parents=True, exist_ok=True)
    with lock(queue / 'queue.lock', wait=True):
        path = queue / 'config.json'
        if path.exists():
            return read(path)
        config = dict(schema=1, build_host=socket.gethostname() if simulation else BUILD_HOST,
                      benchmark_host=socket.gethostname() if simulation else BENCH_HOST,
                      simulation=simulation, notifications=not simulation,
                      permits=str(REPO / 'hls4ml/optimize/runs/hbm_network_20261107/permits'),
                      max_builds=6)
        save(path, config)
        for name in ['experiments', 'reservations', 'notifications', 'preparations']:
            (queue / name).mkdir(exist_ok=True)
        return config


def checked_relative(root, value):
    path = (root / value).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError('Bundle paths must remain inside the source bundle: ' + value)
    return path


def contract(bundle, spec):
    """Freeze scientific choices and acceptance gates across automatic repairs."""
    benchmark = {}
    if spec.get('benchmark'):
        benchmark = yaml.safe_load(checked_relative(bundle, spec['benchmark']['spec']).read_text())
    # Adapter source may change; metrics, workloads, settings and protocol may not.
    benchmark.pop('revision', None)
    benchmark.pop('adapter', None)
    for variant in benchmark.get('variants', []):
        variant.pop('image', None)
    gates = {}
    for build in spec.get('builds', []):
        if 'source' not in build:
            continue
        source = checked_relative(bundle, build['source'])
        names = set(build.get('invariants', []))
        for stage in ['validate', 'verify']:
            for argument in build[stage]:
                if not argument.startswith('/') and (source / argument).is_file():
                    names.add(argument)
        gates[build['id']] = {name: sha(checked_relative(source, name)) for name in names}
    return dict(benchmark=benchmark, gates=gates, builds=spec.get('builds', []),
                bindings=spec.get('bindings', {}), benchmark_policy=spec.get('benchmark'))


def validate_spec(bundle, spec):
    allowed = {'schema', 'name', 'priority', 'benchmark', 'builds', 'bindings',
               'repair', 'notifications', 'purpose', 'execution_policy'}
    if set(spec) - allowed or spec.get('schema') != 1:
        raise ValueError('Invalid campaign schema/keys')
    if not re.fullmatch(r'[A-Za-z0-9_-]+', spec['name']):
        raise ValueError('Invalid experiment name')
    spec['execution_policy'] = policy(spec.get('execution_policy', 'iterative'))
    benchmark = spec.get('benchmark')
    if benchmark:
        if not 1 <= benchmark['max_session_seconds'] <= 17100:
            raise ValueError('Session bound must fit within the five-hour reservation')
        checked_relative(bundle, benchmark['spec']).resolve(strict=True)
    budget = spec.setdefault('repair', {})
    budget.setdefault('max_revisions', 3)
    budget.setdefault('used_revisions', 0)
    if not 0 <= budget['used_revisions'] <= budget['max_revisions'] <= 100:
        raise ValueError('Invalid imported repair budget')
    ids = set()
    for build in spec.get('builds', []):
        if build['id'] in ids:
            raise ValueError('Duplicate build ID')
        ids.add(build['id'])
        if ('source' in build) == ('accepted' in build):
            raise ValueError('Build needs exactly one source or accepted selection list')
        if 'source' in build:
            checked_relative(bundle, build['source']).resolve(strict=True)
            for stage in ['validate', 'build', 'verify']:
                if not isinstance(build[stage], list) or not build[stage]:
                    raise ValueError('Build commands are nonempty argv lists')
    if set(spec.get('bindings', {}).values()) - ids:
        raise ValueError('Image binding references an unknown build')


def submit(queue, definition):
    config = initialize(queue)
    source = definition.resolve().parent
    spec = yaml.safe_load(definition.read_text())
    validate_spec(source, spec)
    with lock(queue / 'queue.lock', wait=True):
        for existing in (queue / 'experiments').glob('*/state.json'):
            previous = read(existing)
            if previous['name'] == spec['name'] and previous['phase'] not in TERMINAL:
                raise ValueError('An active experiment already has this name: ' + spec['name'])
        identifier = utc_stamp() + '_' + spec['name'] + '_' + uuid.uuid4().hex[:6]
        root = queue / 'experiments' / identifier
        root.mkdir()
        revision = root / 'revisions/000'
        revision.mkdir(parents=True)
        snapshot(source, revision / 'bundle')
        save(revision / 'spec.json', spec)
        engine = engine_snapshot(root / 'engine')
        baseline = contract(revision / 'bundle', spec)
        save(root / 'contract.json', baseline)
        benchmark_path = source / 'unused.yaml'
        benchmark_raw = {'inputs': []}
        if spec.get('benchmark'):
            benchmark_path = checked_relative(source, spec['benchmark']['spec'])
            benchmark_raw = yaml.safe_load(benchmark_path.read_text())
        asset_pins = {}
        for item in benchmark_raw.get('assets', []) + benchmark_raw['inputs']:
            asset_path = (benchmark_path.parent / item['path']).resolve()
            actual_hash = sha(asset_path)
            if item.get('sha256') and item['sha256'] != actual_hash:
                raise ValueError('Input or dependency hash mismatch: ' + str(asset_path))
            asset_pins[str(asset_path)] = actual_hash
        save(root / 'asset_pins.json', asset_pins)
        save(root / 'seal.json', dict(engine=engine, contract=sha(root / 'contract.json')))
        save(revision / 'source_hashes.json', tree(revision / 'bundle'))
        state = dict(id=identifier, name=spec['name'], submitted_at=time.time(),
                     priority=spec.get('priority', 0), phase='building', revision=0,
                     used_revisions=spec['repair']['used_revisions'],
                     max_revisions=spec['repair']['max_revisions'], repairs_by_candidate={}, builds={}, sessions={},
                     simulation=config['simulation'])
        save(root / 'state.json', state)
        if config.get('host_agents_enabled', False) and spec.get('benchmark'):
            save(root / 'agent_policy.json', dict(runtime_owner='gpu', schema=1,
                                                  at=time.time(), reason='Two-host agent workflow'))
        event(queue, identifier + ':submitted', 'Experiment queued: ' + identifier)
    return root


def verified(root):
    seal = read(root / 'seal.json')
    if tree(root / 'engine') != seal['engine'] or sha(root / 'contract.json') != seal['contract']:
        raise ValueError('Campaign engine or scientific contract changed')
    state = read(root / 'state.json')
    revision = root / 'revisions' / f'{state["revision"]:03d}'
    policy_root = read(revision / 'policy_reference.json', {}).get('revision')
    if policy_root:
        selected = checked_relative(root, policy_root)
        recorded = read(selected / 'policy_seal.json')
        if (tree(selected / 'engine') != recorded['engine'] or
                sha(selected / 'contract.json') != recorded['contract']):
            raise ValueError('Recorded execution-policy revision changed')
    if tree(revision / 'bundle') != read(revision / 'source_hashes.json'):
        raise ValueError('Sealed source revision changed')
    return state, revision, read(revision / 'spec.json')


def policy_root(root, revision=None):
    if revision is None:
        revision = root / 'revisions' / f'{read(root / "state.json")["revision"]:03d}'
    reference = read(revision / 'policy_reference.json', {}).get('revision')
    return checked_relative(root, reference) if reference else root


def campaign_contract(root, revision=None):
    return read(policy_root(root, revision) / 'contract.json')


def accepted_selection(selections):
    """Read completed external campaigns; never adopt their execution or state."""
    for selection in selections:
        owner = selection.get('owner')
        if owner:
            owner_state = read(Path(owner) / 'monitor_state.json', {})
            if not owner_state or any(j['phase'] not in BUILD_TERMINAL
                                      for j in owner_state.get('jobs', {}).values()):
                return None
        manifest = Path(selection['manifest'])
        if not manifest.exists():
            continue
        item = read(manifest).get(selection['job'])
        if not item or item.get('verification', {}).get('status') != 'passed':
            continue
        frozen = copy.deepcopy(item)
        for record in frozen['files'].values():
            path = Path(record['path'])
            if not path.is_absolute():
                path = manifest.parent / path
            if sha(path) != record['sha256']:
                raise ValueError('Accepted artifact changed: ' + str(path))
            record['path'] = str(path)
        return frozen
    return None


def run_cli(root, *arguments):
    subprocess.run(python_command(policy_root(root) / 'engine/buildctl.py', *arguments), check=True,
                   stdout=subprocess.DEVNULL)


def build_tick(queue, root, state, revision, spec):
    accepted = read(revision / 'accepted.json', {})
    for build in spec.get('builds', []):
        name = build['id']
        if name in accepted:
            continue
        if 'accepted' in build:
            item = accepted_selection(build['accepted'])
            if item:
                accepted[name] = item
                state['builds'][name] = 'accepted'
            else:
                state['builds'][name] = 'waiting_external_owner_or_image'
            continue
        campaign = revision / 'builds' / name
        launch = revision / 'launches' / name
        if not campaign.exists():
            plan = revision / (name + '_PLAN.md')
            plan.write_text('Build this registered source with unchanged acceptance gates.\n'
                            'Repair decisions belong to the parent experiment coordinator.\n')
            run_cli(root, 'init', campaign, '--plan', plan, '--jobs', '1',
                    '--execution-policy', spec.get('execution_policy', 'strict'))
            source = checked_relative(revision / 'bundle', build['source'])
            command = ['add', str(campaign), '--id', name, '--template', str(source),
                       '--max-repairs', '0', '--timeout', str(build.get('timeout', 86400))]
            for phase in ['validate', 'build', 'verify']:
                command += ['--' + phase, shlex.join(build[phase])]
            for artifact in build['artifacts']:
                command += ['--artifact', artifact]
            for invariant in build.get('invariants', []):
                command += ['--invariant', invariant]
            run_cli(root, *command)
        monitor = read(campaign / 'monitor_state.json')
        job = monitor['jobs'][name]
        if job['phase'] == 'passed':
            item = accepted_selection([dict(manifest=str(campaign / 'artifact_manifest.json'), job=name)])
            if item:
                accepted[name] = item
        elif job['phase'] in BUILD_TERMINAL or monitor.get('status') == 'monitor_error':
            state.update(phase='repair_pending', error='Build failed: ' + name,
                         failed_candidate=name, evidence=str(campaign))
            break
        elif not (launch / 'intent.json').exists():
            config = read(queue / 'config.json')
            env = dict(os.environ, HLS4ML_IMPLEMENTATION_PERMITS=config['permits'])
            source = checked_relative(revision / 'bundle', build['source'])
            native = build.get('permit_mode') == 'native'
            portfolio = read(source / 'portfolio.json', {})
            if (source / 'implementation_permits.py').exists() and portfolio.get('permits'):
                if Path(portfolio['permits']).resolve() != Path(config['permits']).resolve():
                    raise ValueError('Native adapter points at a different capacity pool')
                native = True
            script = 'buildctl.py' if native else 'campaign_build.py'
            arguments = ['run', campaign] if native else [campaign, config['permits']]
            spawn_record(launch, python_command(policy_root(root) / 'engine' / script, *arguments), root, env)
        elif not launch_alive(launch) and job['phase'] not in BUILD_TERMINAL:
            state.update(phase='needs_attention', error='Build controller lost; reconcile ownership',
                         evidence=str(launch))
            break
        state['builds'][name] = job['phase']
    save(revision / 'accepted.json', accepted)
    if state['phase'] == 'building' and len(accepted) == len(spec.get('builds', [])):
        state['phase'] = 'preparing_benchmark' if spec.get('benchmark') else 'built_pending_benchmark'


def prepare_benchmark(root, state, revision, spec):
    for path, expected in read(root / 'asset_pins.json').items():
        if sha(path) != expected:
            raise ValueError('Submitted input or dependency changed: ' + path)
    source = checked_relative(revision / 'bundle', spec['benchmark']['spec'])
    benchmark = yaml.safe_load(source.read_text())
    benchmark['execution_policy'] = spec.get('execution_policy', 'strict')
    # Resolve relative paths before writing a separate generated definition.
    benchmark['adapter']['root'] = str((source.parent / benchmark['adapter']['root']).resolve())
    for item in benchmark.get('assets', []) + benchmark['inputs']:
        item['path'] = str((source.parent / item['path']).resolve())
    benchmark['environment']['lease'] = str((source.parent / benchmark['environment']['lease']).resolve())
    for variant in benchmark['variants']:
        binding = spec.get('bindings', {}).get(variant['id'])
        if binding:
            variant['image'] = dict(manifest=str(revision / 'accepted.json'), job=binding)
        elif 'image' in variant:
            variant['image']['manifest'] = str((source.parent / variant['image']['manifest']).resolve())
    benchmark['revision'] = f'campaign_{state["revision"]:03d}'
    generated = revision / 'benchmark.yaml'
    generated.write_text(yaml.safe_dump(benchmark, sort_keys=False))
    # Use the frozen engine, including its frozen report implementation.
    subprocess.run(python_command(policy_root(root, revision) / 'engine/benchctl.py', 'prepare', generated,
                                  '--output', revision / 'measurements'), check=True,
                   stdout=subprocess.DEVNULL)
    runs = list((revision / 'measurements').iterdir())
    if len(runs) != 1:
        raise RuntimeError('Ambiguous preparation; inspect measurement directories')
    state.update(phase='ready', benchmark_run=str(runs[0]), sessions={})


def session_tick(queue, root, state):
    run = Path(state['benchmark_run'])
    schedule = read(run / 'state.json')['sessions']
    for session in schedule:
        task = root / 'tasks' / f'{state["revision"]:03d}_{session["id"]}'
        result_path = task / 'result.json'
        if not result_path.exists():
            claim = read(task / 'claim.json', {})
            if claim:
                reservation = read(queue / 'reservations' / claim['reservation'] / 'reservation.json', {})
                if reservation and time.time() >= reservation['deadline']:
                    state.update(phase='needs_attention', error='Worker deadline passed without safe completion; reconcile device quarantine', evidence=str(task))
                    event(queue, str(task) + ':expired',
                          f'Benchmark deadline reached: {task}; device recovery may be required',
                          action_required=True)
                    return
            continue
        result = read(result_path)
        if state['sessions'].get(session['id']) == 'passed':
            continue
        if result['status'] == 'passed':
            benchctl.verify_session(Path(result['attempt']))
            state['sessions'][session['id']] = 'passed'
        elif result['status'] == 'interrupted' and result.get('safe'):
            # A new reservation repeats only this interrupted programming session.
            state['sessions'][session['id']] = 'pending'
            task.rename(task.with_name(task.name + '_interrupted_' + uuid.uuid4().hex[:6]))
        else:
            if not result.get('safe'):
                from campaign_recovery import enqueue_inspection
                diagnostic = enqueue_inspection(queue, task)
                if state.get('recovery_episode') != str(task):
                    history = {key: state[key] for key in
                               ['recovery_action', 'recovery_receipt', 'recovery_followup'] if key in state}
                    if history:
                        save(root / 'recovery_episodes' / task.name / 'predecessor.json', history)
                    for key in history:
                        state.pop(key, None)
                    state['recovery_episode'] = str(task)
                state['recovery_task'] = str(diagnostic)
                state['recovery_required'] = True
            # Source diagnosis is useful even when a device remains quarantined.
            # New benchmark dispatch still requires leases to be released by a
            # separate qualified recovery, never by the source repair agent.
            state.update(phase='repair_pending',
                         error=result.get('error', 'Board admission or measurement failed'),
                         failed_candidate=session['variant'], evidence=str(task))
            event(queue, state['id'] + ':' + task.name + ':failed',
                  f'Benchmark stopped: {state["id"]}: {state["error"]}',
                  action_required=False)
            return
    if all(state['sessions'].get(s['id']) == 'passed' for s in schedule):
        # Publish the complete benchctl schedule only after independently verifying
        # each immutable attempt. The GPU worker never owns this state file.
        manifest = read(run / 'state.json')
        for session in manifest['sessions']:
            task = root / 'tasks' / f'{state["revision"]:03d}_{session["id"]}'
            attempt = Path(read(task / 'result.json')['attempt'])
            session.update(status='passed', attempts=[str(attempt.relative_to(run))])
        admission = resolve_admission(run) or read(run / 'definition.json')['report']
        provisional = admission.get('scientific_admission') == 'provisional'
        manifest.update(status='reporting', execution='passed',
                        correctness='pending_review' if provisional else 'passed',
                        scientific_admission='provisional' if provisional else 'standard',
                        eligible_for_primary_results=not provisional)
        save(run / 'state.json', manifest)
        manifest.update(benchctl.validation_labels(run))
        save(run / 'state.json', manifest)
        state['phase'] = 'reporting'


def revise_existing_report(queue, root):
    """Re-render completed observations, retaining the prior report and state."""
    queue = queue.resolve()
    root = root.resolve()
    if root.parent != queue / 'experiments':
        raise ValueError('Unregistered campaign owner')
    if socket.gethostname() != read(queue / 'config.json')['build_host']:
        raise RuntimeError('Report reconciliation must run on the build host')
    with lock(queue / 'queue.lock', wait=True):
        state, revision, spec = verified(root)
        if state['phase'] not in {'complete', 'complete_provisional'}:
            raise ValueError('Only an existing completed report can be revised')
        if state.get('recovery_required'):
            raise ValueError('Recovery evidence must be reconciled first')
        previous = Path(state['report'])
        if not (previous / 'manifest.json').is_file():
            raise ValueError('Previous report manifest is missing')
        run = Path(state['benchmark_run'])
        with benchctl.lock(run / 'controller.lock'):
            before = read(run / 'state.json')
            report = benchctl.render(run, previous.parent, renderer=HERE / 'bench_report.py')
            labels = benchctl.validation_labels(run)
            receipt = root / 'report_revisions' / (report.name + '.json')
            save(receipt, dict(previous_report=str(previous), report=str(report),
                               previous_manifest_sha256=sha(previous / 'manifest.json'),
                               report_manifest_sha256=sha(report / 'manifest.json'),
                               campaign_before=state, run_before=before,
                               labels=labels, at=time.time()))
            before.update(report=str(report), **labels)
            save(run / 'state.json', before)
            state.update(report=str(report), report_reconciliation=str(receipt),
                         phase='complete_provisional' if labels['scientific_admission'] == 'provisional' else 'complete',
                         **labels)
            save(root / 'state.json', state)
            return report


def agent_tick(queue, root, state, revision, spec, review=False):
    purpose = 'review' if review else 'repair'
    directory = revision / purpose
    result = directory / 'decision.json'
    if result.exists() and not launch_alive(directory):
        decision = read(result)
        if review:
            if decision.get('action') == 'accept':
                run = Path(state['benchmark_run'])
                provisional = benchctl.validation_labels(run)['scientific_admission'] == 'provisional'
                state.update(phase='complete_provisional' if provisional else 'complete',
                             report_review='passed', eligible_for_primary_results=not provisional)
                message = f'Experiment complete: {state["report"]}'
                if provisional:
                    message = f'Provisional measurements complete; NOT admitted to primary results: {state["report"]}'
                event(queue, state['id'] + ':complete', message, agent='benchmark')
            else:
                state.update(phase='needs_attention', error=decision.get('explanation', 'Report review failed'))
            return
        if decision.get('action') != 'retry':
            state.update(phase='needs_attention', error=decision.get('explanation', 'No in-scope correction'))
            return
        candidate = directory / 'candidate'
        if contract(candidate, spec) != campaign_contract(root, revision):
            state.update(phase='needs_attention', error='Repair changed scientific requirements or acceptance gates')
            return
        if tree(candidate) == tree(revision / 'bundle'):
            state.update(phase='needs_attention', error='Repair proposed an unchanged source; explicit transient review needed')
            return
        recovery_plan = candidate / 'recovery/plan.json'
        if state.get('recovery_required') and recovery_plan.exists():
            from campaign_recovery import enqueue_recovery
            recipe = read(recovery_plan)
            validation = read(candidate / 'recovery/source_validation.json')
            if validation.get('status') != 'passed' or not validation.get('evidence_hashes'):
                raise ValueError('Recovery recipe requires source validation evidence')
            for relative, expected in validation['evidence_hashes'].items():
                if sha(checked_relative(candidate / 'recovery', relative)) != expected:
                    raise ValueError('Recovery validation evidence changed')
            task = enqueue_recovery(queue, Path(state['evidence']), candidate / 'recovery',
                                    recipe['argv'], recipe.get('timeout', 180))
            state['recovery_action'] = str(task)
        new_number = state['revision'] + 1
        next_revision = root / 'revisions' / f'{new_number:03d}'
        next_revision.mkdir()
        snapshot(candidate, next_revision / 'bundle')
        save(next_revision / 'spec.json', spec)
        reference = read(revision / 'policy_reference.json', {})
        if reference:
            save(next_revision / 'policy_reference.json', reference)
        direct = candidate / 'adapter/direct_collection.json'
        if direct.is_file():
            # Explicit user direction is pinned in the fresh adapter revision.
            # Preserve old engines; this revision selects the direct-stage engine.
            authority = read(direct)
            order = read(Path(authority['authorization']))
            if (sha(Path(authority['authorization'])) != authority['authorization_sha256']
                    or order.get('sender') != 'user' or order.get('campaign') != str(root)):
                raise ValueError('Direct collection requires a matching explicit user order')
            save(next_revision / 'contract.json', campaign_contract(root, revision))
            engine = engine_snapshot(next_revision / 'engine')
            save(next_revision / 'policy_seal.json', dict(
                engine=engine, contract=sha(next_revision / 'contract.json')))
            save(next_revision / 'policy_reference.json', dict(revision=str(next_revision.relative_to(root))))
        save(next_revision / 'source_hashes.json', tree(next_revision / 'bundle'))
        save(next_revision / 'ancestry.json', dict(parent=str(revision), decision=decision))
        inherited = {}
        previous_images = read(revision / 'accepted.json', {})
        for build in spec.get('builds', []):
            same_source = 'source' not in build or (
                tree(checked_relative(candidate, build['source'])) ==
                tree(checked_relative(revision / 'bundle', build['source'])))
            if same_source and build['id'] in previous_images:
                inherited[build['id']] = previous_images[build['id']]
        save(next_revision / 'accepted.json', inherited)
        state.update(revision=new_number, phase='building', builds={}, sessions={})
        state.pop('benchmark_run', None)
        event(queue, state['id'] + f':repair:{new_number}',
              f'Repair ready: {state["id"]}: {decision.get("explanation")}; fresh admission required')
        return
    from campaign_agents import gpu_owned, submit_message
    if not review and gpu_owned(root):
        submit_message(queue, 'gpu',
                       f'Own runtime diagnosis and repair for {root}. Evidence: {state.get("evidence")}. '
                       'Use repair-begin and repair-publish for a validated fresh candidate. '
                       'Cleanup failure requires automatic investigation, not a request to the user. '
                       'Escalate to build only if the FPGA image must change.',
                       campaign=root, request_id=f'repair:{root.name}:{state["revision"]}',
                       sender='coordinator')
        return
    if (directory / 'intent.json').exists():
        if not launch_alive(directory):
            state.update(phase='needs_attention', error=purpose + ' agent exited without a usable decision')
        return
    candidate_id = spec.get('bindings', {}).get(state.get('failed_candidate'), state.get('failed_candidate', 'runtime'))
    used = state.setdefault('repairs_by_candidate', {}).get(candidate_id, spec['repair']['used_revisions'])
    from campaign_budget import remaining
    if not review and remaining(state, used) <= 0:
        state.update(phase='needs_attention', error='Corrective revision budget exhausted')
        return
    directory.mkdir(parents=True, exist_ok=True)
    if not review:
        snapshot(revision / 'bundle', directory / 'candidate')
        state['used_revisions'] += 1
        state['repairs_by_candidate'][candidate_id] = used + 1
        save(root / 'state.json', state)  # Charge before launching, including crashes.
    schema = dict(type='object', additionalProperties=False,
                  properties=dict(action=dict(type='string', enum=['retry', 'blocked', 'accept']),
                                  explanation=dict(type='string'), evidence=dict(type='array', items=dict(type='string'))),
                  required=['action', 'explanation', 'evidence'])
    save(directory / 'schema.json', schema)
    if review:
        task = (f'Read-only report review. Report: {state["report"]}. Reconcile numeric data and '
                'render and inspect every PDF page. Return accept only after actual visual and '
                'numerical review. Preserve evidence of the review. Do not run hardware or alter data.')
        cwd = directory
    else:
        task = (f'Diagnose and implement ONE correction inside {directory / "candidate"}. '
                f'Failure evidence: {state.get("evidence")}. Error: {state.get("error")}. '
                f'Prior revisions: {root / "revisions"}. Scientific contract: {root / "contract.json"}. '
                'Preserve all acceptance scripts, model, clocks, workloads, metrics and tolerances. '
                'Run missing source validation and investigate recoverable tool/environment failures yourself; '
                'do not return blocked merely because a test has not been written or run. '
                'Prepare concrete device diagnostics for the booked worker when physical evidence is needed. '
                'If the session is quarantined, inspect its recovery_task evidence and prepare a narrowly '
                'qualified recovery command in the candidate; do not clear leases or fabricate cleanup. '
                'The GPU control queue remains independent of benchmark eligibility. '
                'A recovery recipe may be supplied as candidate/recovery/plan.json containing argv '
                '(first item a relative Python entrypoint) and timeout<=600, plus source_validation.json '
                'with status passed and evidence_hashes mapping relative files to SHA256. '
                'The coordinator seals this source and queues it on the GPU host. The script receives '
                'a request.json path as its last argument; it must write request.output with status passed, '
                'safe true, matching attempt, device_quiescent true, original_ownership_retired true, '
                'and nonempty evidence only after actual checks. It must not clear quarantine itself. '
                'Add and run meaningful regression checks. Do not launch builds, access devices, '
                'change queue state or modify any other campaign. Return retry only with a tested patch; '
                'otherwise blocked with the exact missing evidence or external requirement. '
                'A build-only host cannot establish board behavior. No custom protocol guessing.')
        cwd = directory / 'candidate'
    (directory / 'prompt.txt').write_text(task + '\n')
    command = ['codex', 'exec', '--json', '--sandbox', 'workspace-write',
               '--output-schema', str(directory / 'schema.json'),
               '--output-last-message', str(result), task]
    spawn_record(directory, python_command(root / 'engine/runner.py', directory / 'runner',
                                           cwd, '3600', *command), cwd)
    # runner requires an existing output directory.


def enqueue_preparation(queue, plan, identifier=None):
    initialize(queue)
    root = queue / 'preparations' / (identifier or (utc_stamp() + '_' + uuid.uuid4().hex[:8]))
    root.mkdir(parents=True)
    shutil.copy2(plan, root / 'PLAN.md')
    (root / 'work').mkdir()
    engine_snapshot(root / 'engine')
    save(root / 'state.json', dict(phase='queued', plan_sha256=sha(root / 'PLAN.md'),
                                   created_at=time.time()))
    save(root / 'request.json', {'autonomous_followups_remaining': 2})
    return root


def preparation_followup(queue, root, state):
    """Continue a stopped preparation without altering its evidence or scope."""
    request = read(root / 'request.json', {})
    remaining = request.get('autonomous_followups_remaining', 0)
    if not isinstance(remaining, int) or not 0 < remaining <= 2:
        return False
    if launch_alive(root / 'agent'):
        return False
    if sha(root / 'PLAN.md') != state['plan_sha256']:
        return False  # An integrity failure is not permission to reinterpret scope.
    existing = read(root / 'followup.json', {})
    if existing:
        if not (Path(existing['root']) / 'request.json').exists():
            raise RuntimeError('Follow-up launch was interrupted; reconcile ' + existing['root'])
        state.update(phase='followup_queued', superseded_by=existing['root'])
        return True

    # Persist a concrete handoff, including results from independent work. The
    # successor reads the actual evidence; a stopped predecessor is not success.
    context = {
        'predecessor': str(root), 'error': state.get('error'),
        'decision': read(root / 'agent/decision.json', {}),
        'experiments': [dict(root=str(path.parent), **read(path))
                        for path in (queue / 'experiments').glob('*/state.json')],
        'reservations': [dict(root=str(path.parent), **read(path))
                         for path in (queue / 'reservations').glob('*/status.json')],
    }
    save(root / 'followup_context.json', context)
    plan = root / 'FOLLOWUP_PLAN.md'
    plan.write_text(
        '# Autonomous continuation of the same approved preparation\n\n'
        f'Read {root / "followup_context.json"}, the predecessor work/evidence, '
        'and its decision before acting. Preserve all previous attempts.\n\n'
        'Resolve the specific unfinished prerequisite using a concrete alternative '
        'diagnostic or validation approach; do not blindly repeat failed searches. '
        'Reuse independently passed tests when identities match. Read newly available '
        'benchmark results from the shared queue and incorporate that evidence. '
        'Run permitted build-host checks yourself and prepare missing device checks '
        'for the booked worker. Do not claim physical validation on this host.\n\n'
        'All original scope, scientific gates, repair budgets, device quarantine, '
        'image identities and no-build restrictions below remain binding. This '
        'follow-up grants no additional FPGA build or device-access authority. '
        'If still blocked, identify the exact external action needed and evidence; '
        'a missing test alone is work to implement, not an external dependency.\n\n'
        '## Original approved plan\n\n' + (root / 'PLAN.md').read_text())
    identifier = utc_stamp() + '_' + uuid.uuid4().hex[:8]
    child = queue / 'preparations' / identifier
    save(root / 'followup.json', {'root': str(child), 'remaining': remaining - 1,
                                'status': 'launch_intent'})
    enqueue_preparation(queue, plan, identifier=identifier)
    inherited = dict(request, autonomous_followups_remaining=remaining - 1,
                     predecessor=str(root))
    inherited.pop('supersedes', None)
    save(child / 'request.json', inherited)
    save(root / 'followup.json', {'root': str(child), 'remaining': remaining - 1,
                                'status': 'queued'})
    state.update(phase='followup_queued', superseded_by=str(child))
    event(queue, str(root) + ':followup',
          f'Build agent queued additional investigation: {child}. '
          'Previous evidence is preserved; no user action is currently needed.', agent='build')
    return True


def advance_preparation(queue, root):
    state = read(root / 'state.json')
    if state['phase'] in ['submitted', 'needs_attention', 'followup_queued']:
        return
    if sha(root / 'PLAN.md') != state['plan_sha256']:
        state.update(phase='needs_attention', error='Preparation plan changed')
    elif state['phase'] == 'queued':
        command_dir = root / 'agent'
        command_dir.mkdir()
        (command_dir / 'runner').mkdir()
        schema = dict(type='object', additionalProperties=False,
                      properties=dict(status=dict(type='string', enum=['prepared', 'blocked']),
                                      explanation=dict(type='string')),
                      required=['status', 'explanation'])
        save(command_dir / 'schema.json', schema)
        prompt = (f'Read and implement the authorized source preparation plan {root / "PLAN.md"}. '
                  f'Write only inside {root / "work"}. Preserve all existing campaigns. '
                  'Do NOT launch FPGA builds or program devices. Prepare a self-contained bundle '
                  'at work/bundle with campaign.yaml and all source templates. The coordinator '
                  'will submit it after checking completion. Every FPGA job must have real '
                  'basic validation and artifact/timing verification commands. For iterative policy, '
                  'short correctness smoke precedes measurement; exhaustive audits and independent '
                  'success reviews are optional and must not become prerequisites. '
                  'Run the required RTL/source regression gates before returning prepared. '
                  'Save preparation_validation.json with status passed, source hashes and '
                  'evidence paths inside work. Implement and run missing source/RTL validation yourself. '
                  'Investigate relevant recoverable tool/environment failures within this authorized scope. '
                  'If a gate needs hardware, prepare a concrete diagnostic for the booked worker; '
                  'keep independent GPU-only validation separate from blocked integrated admission. '
                  'Return blocked only with exact evidence after concrete diagnostic attempts, identifying '
                  'the external dependency or scope change actually required. Preserve numerical '
                  'correctness, artifact identity, booking and ownership requirements. '
                  'The campaign spec supports schema,name,purpose,priority,benchmark '
                  '(spec,max_session_seconds; omit benchmark for build-only queue entries),builds (id,source,validate/build/verify argv lists, '
                  'artifacts,invariants),bindings (benchmark variant to build id),repair '
                  '(used_revisions,max_revisions). See the pinned campaignctl.py for full behavior. '
                  'No silent clock/model/parity changes. Use four tool threads per build. '
                  'Two physical builds must share identical functional sources and qualified gates.')
        (command_dir / 'prompt.txt').write_text(prompt)
        command = ['codex', 'exec', '--json', '--sandbox', 'workspace-write',
                   '--output-schema', str(command_dir / 'schema.json'),
                   '--output-last-message', str(command_dir / 'decision.json'), prompt]
        spawn_record(command_dir, python_command(root / 'engine/runner.py', command_dir / 'runner',
                                                  root / 'work', '7200', *command), root / 'work')
        state['phase'] = 'preparing'
        event(queue, str(root) + ':start', 'Source preparation started: ' + str(root))
    elif not launch_alive(root / 'agent'):
        result = read(root / 'agent/decision.json', {})
        validation = read(root / 'work/preparation_validation.json', {})
        if result.get('status') != 'prepared' or validation.get('status') != 'passed':
            state.update(phase='needs_attention', error=result.get('explanation', 'Preparation failed'))
            preparation_followup(queue, root, state)
        else:
            bundle = root / 'work/bundle'
            if tree(bundle) != validation.get('source_hashes'):
                state.update(phase='needs_attention', error='Prepared source identity mismatch')
            else:
                # Source-side gates execute again under buildctl before any
                # expensive synthesis. A preparation assertion alone is insufficient.
                prepared_spec = yaml.safe_load((bundle / 'campaign.yaml').read_text())
                request = read(root / 'request.json', {})
                expected = request.get('requested_jobs')
                if expected and set(expected) != {b['id'] for b in prepared_spec.get('builds', [])}:
                    raise ValueError('Preparation did not produce the requested build jobs')
                experiment = submit(queue, bundle / 'campaign.yaml')
                state.update(phase='submitted', experiment=str(experiment))
        event(queue, str(root) + ':result', 'Preparation outcome: ' + json.dumps(state),
              action_required=state['phase'] == 'needs_attention')
    save(root / 'state.json', state)
    if state['phase'] == 'needs_attention':
        event(queue, str(root) + ':action_required',
              f'Source preparation blocked: {root}: {state.get("error", "Inspect preparation evidence")}',
              action_required=True)



def preparation_tick(queue):
    for root in sorted((queue / 'preparations').glob('*')):
        try:
            advance_preparation(queue, root)
        except Exception as error:
            state = read(root / 'state.json', {})
            state.update(phase='needs_attention', error=repr(error))
            save(root / 'state.json', state)
            event(queue, str(root) + ':error', f'Source preparation needs attention: {root}: {error}',
                  action_required=True)


def tick(queue):
    config = read(queue / 'config.json')
    if socket.gethostname() != config['build_host']:
        raise RuntimeError('Coordinator must run on the configured build host')
    roots = sorted((queue / 'experiments').iterdir())
    for root in roots:
        if not (root / 'state.json').exists():
            continue
        state = read(root / 'state.json')
        if state['phase'] in TERMINAL or (root / 'PAUSED').exists():
            continue
        try:
            from campaign_agents import gpu_owned
            if state.get('recovery_required') and not gpu_owned(root):
                from campaign_recovery_loop import advance
                advance(queue, root, state)
                save(root / 'state.json', state)
            state, revision, spec = verified(root)
            phase = state['phase']
            if phase == 'building':
                build_tick(queue, root, state, revision, spec)
            if state['phase'] == 'preparing_benchmark':
                prepare_benchmark(root, state, revision, spec)
                event(queue, state['id'] + f':ready:{state["revision"]}',
                      f'Experiment ready for bench start: {state["id"]}')
            if state['phase'] == 'ready':
                session_tick(queue, root, state)
            if state['phase'] == 'reporting':
                run = Path(state['benchmark_run'])
                report_output = root / 'reports' if config['simulation'] else REPO / 'hls4ml/optimize/reports/optimizations'
                command = python_command(policy_root(root, revision) / 'engine/benchctl.py', 'report', run,
                                         '--output', report_output)
                completed = subprocess.run(command, capture_output=True, text=True, check=True)
                report = Path(completed.stdout.strip().splitlines()[-1])
                state.update(phase='reviewing', report=str(report))
                if spec.get('execution_policy', 'strict') == 'iterative':
                    provisional = benchctl.validation_labels(run)['scientific_admission'] == 'provisional'
                    state.update(phase='complete_provisional' if provisional else 'complete',
                                 report_review='optional_not_blocking',
                                 eligible_for_primary_results=not provisional)
                    event(queue, state['id'] + ':complete',
                          f'Measurements and automatic report checks complete: {report}', agent='benchmark')
            if state['phase'] in ['repair_pending', 'reviewing']:
                (revision / ('review' if state['phase'] == 'reviewing' else 'repair') / 'runner').mkdir(parents=True, exist_ok=True)
                agent_tick(queue, root, state, revision, spec, review=state['phase'] == 'reviewing')
        except Exception as error:
            state.update(phase='needs_attention', error=repr(error))
            from campaign_agents import gpu_owned
            event(queue, state['id'] + ':blocked:' + str(state['revision']),
                  f'Experiment needs investigation: {state["id"]}: {error}',
                  action_required=not gpu_owned(root))
        if state['phase'] == 'needs_attention':
            from campaign_agents import gpu_owned, submit_message
            if gpu_owned(root):
                submit_message(queue, 'gpu',
                               f'Automatically investigate {root}: {state.get("error")}. '
                               'Resolve internal validation/runtime/cleanup dependencies yourself. '
                               'Only escalate a specific external dependency to the user.',
                               campaign=root, request_id=f'attention:{root.name}:{state["revision"]}',
                               sender='coordinator')
            event(queue, state['id'] + ':action_required:' + str(state['revision']),
                  f'Experiment investigation pending: {state["id"]}: {state.get("error", "Inspect campaign evidence")}',
                  action_required=not gpu_owned(root))
        save(root / 'state.json', state)
    deliver(queue)


def coordinator(queue):
    with lock(queue / 'coordinator.lock'):
        from campaign_agents import enabled, observe, start
        if enabled(queue, 'build'):
            start(queue, 'build')
        while True:
            observe(queue)
            if not (queue / 'PAUSED').exists():
                preparation_tick(queue)
                with lock(queue / 'queue.lock', wait=True):
                    tick(queue)
            time.sleep(10)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--queue', type=Path, default=DEFAULT_QUEUE)
    sub = parser.add_subparsers(dest='action', required=True)
    sub.add_parser('init').add_argument('--simulation', action='store_true')
    sub.add_parser('submit').add_argument('definition', type=Path)
    sub.add_parser('prepare-builds').add_argument('plan', type=Path)
    sub.add_parser('revise-report').add_argument('campaign', type=Path)
    for action in ['start', 'run', 'status', 'pause', 'resume', 'tick', 'notify']:
        sub.add_parser(action)
    args = parser.parse_args()
    queue = args.queue.resolve()
    if args.action == 'init':
        print(json.dumps(initialize(queue, args.simulation), indent=2))
    elif args.action == 'submit':
        print(submit(queue, args.definition))
    elif args.action == 'prepare-builds':
        print(enqueue_preparation(queue, args.plan))
    elif args.action == 'revise-report':
        print(revise_existing_report(queue, args.campaign))
    elif args.action == 'start':
        initialize(queue)
        with lock(queue / 'coordinator.lock'):
            directory = queue / ('coordinator_' + uuid.uuid4().hex[:8])
            spawn_record(directory, python_command(HERE / 'campaignctl.py', '--queue', queue, 'run'), REPO)
            print('Coordinator started:', directory)
    elif args.action == 'run':
        coordinator(queue)
    elif args.action == 'tick':
        with lock(queue / 'coordinator.lock'), lock(queue / 'queue.lock', wait=True):
            tick(queue)
    elif args.action == 'status':
        for path in sorted((queue / 'experiments').glob('*/state.json')):
            state = read(path)
            print(state['id'], state['phase'], state.get('error', ''), state.get('report', ''))
    elif args.action == 'pause':
        (queue / 'PAUSED').touch()
    elif args.action == 'resume':
        (queue / 'PAUSED').unlink(missing_ok=True)
    elif args.action == 'notify':
        deliver(queue)


if __name__ == '__main__':
    main()
