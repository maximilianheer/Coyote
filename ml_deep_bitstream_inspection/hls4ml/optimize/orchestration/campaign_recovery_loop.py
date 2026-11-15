"""Build-side follow-up for failed, reservation-bound recovery commands.

This controller never accesses devices or releases quarantine. It prepares and
reviews corrections; campaign_recovery retains exclusive authority to execute
and accept them under the booked worker's leases and deadline.
"""
from pathlib import Path
import time

from campaign_common import (HERE, event, launch_alive, python_command, read,
                             save, sha, snapshot, spawn_record, tree)
from campaign_recovery import check_receipt, enqueue_recovery

MAX_FOLLOWUPS = 2


def launch_agent(directory, candidate, prompt, actions):
    directory.mkdir(parents=True, exist_ok=True)
    (directory / 'runner').mkdir(exist_ok=True)
    schema = dict(type='object', additionalProperties=False,
                  properties=dict(action=dict(type='string', enum=actions),
                                  explanation=dict(type='string')),
                  required=['action', 'explanation'])
    save(directory / 'schema.json', schema)
    (directory / 'prompt.txt').write_text(prompt + '\n')
    from campaign_agents import local_root
    import socket
    from campaign_common import BENCH_HOST
    runtime = local_root('gpu' if socket.gethostname() == BENCH_HOST else 'build')
    import json
    command = ['codex', 'exec', '--ephemeral', '--json', '--sandbox', 'workspace-write',
               '-c', 'sqlite_home=' + json.dumps(str(runtime / 'sqlite')),
               '-c', 'log_dir=' + json.dumps(str(runtime / 'logs')),
               '--output-schema', str(directory / 'schema.json'),
               '--output-last-message', str(directory / 'decision.json'), prompt]
    spawn_record(directory, python_command(HERE / 'runner.py', directory / 'runner',
                                          candidate, '1800', *command), candidate)


def validated_candidate(directory, original):
    candidate = directory / 'candidate'
    validation = read(directory / 'validation.json')
    if validation.get('status') != 'passed' or validation.get('source_hashes') != tree(candidate):
        raise ValueError('Recovery correction lacks matching source validation')
    evidence = validation.get('evidence_hashes', {})
    if not evidence:
        raise ValueError('Recovery correction lacks test evidence')
    for relative, expected in evidence.items():
        path = (directory / relative).resolve(strict=True)
        if not path.is_relative_to(directory.resolve()) or sha(path) != expected:
            raise ValueError('Recovery test evidence changed or escaped its work directory')
    # Qualifications bind the interpretation of old failures to exact sources.
    # A correction to the inspection mechanism cannot redefine those identities.
    for path in original.glob('*qualification*.json'):
        if sha(candidate / path.name) != sha(path):
            raise ValueError('Recovery correction changed source qualification')
    if tree(candidate) == tree(original):
        raise ValueError('Unchanged recovery source cannot be blindly retried')
    return candidate


def require_user(queue, root, state, loop, message):
    loop.update(status='needs_attention', error=message)
    state['recovery_followup'] = loop
    from campaign_agents import gpu_owned, submit_message
    if gpu_owned(root):
        submit_message(queue, 'gpu',
                       'Recovery follow-up needs local diagnosis: ' + message +
                       '. Check available user-only approaches. Do not ask the user merely because cleanup failed. '
                       'If a budget is exhausted, diagnose read-only and identify the concrete authorization needed.',
                       campaign=root, request_id=str(root) + ':recovery:' + str(loop['used']), sender='coordinator')
        return
    event(queue, str(root) + ':recovery-action:' + str(loop['used']),
          'Recovery remains quarantined: ' + message +
          '. Evidence: ' + str(root / 'recovery_followups'),
          agent='build', action_required=True)


def advance(queue, root, state):
    """Called under queue.lock. Returns without blocking the scheduler."""
    if not state.get('recovery_required') or not state.get('recovery_action'):
        return
    failed = Path(state['recovery_action'])
    task_state = read(failed / 'state.json', {})
    status = task_state.get('status')
    if status == 'passed':
        result = read(failed / 'result.json')
        check_receipt(result, read(failed / 'plan.json'))
        # An earlier successful recovery cannot release a later failed attempt.
        # This matters when a campaign retains its history across revisions.
        evidence = Path(state.get('evidence', '/nonexistent'))
        claim = read(evidence / 'claim.json', {})
        if claim.get('attempt') != result.get('attempt'):
            state['recovery_receipt_mismatch'] = str(failed / 'result.json')
            return
        state['recovery_required'] = False
        state['recovery_receipt'] = str(failed / 'result.json')
        state['recovery_followup'] = dict(state.get('recovery_followup', {}), status='recovered')
        return
    if status != 'failed':
        return
    if state.get('correction_budget', {}).get('policy') == 'shared_campaign':
        # The local GPU owner prepares and charges unique corrections through
        # campaign_budget. The old independent two-correction loop is superseded.
        from campaign_agents import submit_message
        from campaign_budget import remaining
        submit_message(queue, 'gpu',
                       'Diagnose failed recovery ' + str(failed) + '. Shared campaign '
                       f'allowance remaining: {remaining(state)}. Use campaign_budget.queue_correction '
                       'for validated source corrections; diagnosis is uncharged.',
                       campaign=root, request_id='shared-recovery:' + str(failed), sender='coordinator')
        return
    loop = state.setdefault('recovery_followup', dict(used=0, maximum=MAX_FOLLOWUPS, status='pending'))
    if loop.get('status') in {'needs_attention', 'superseded_user_only'}:
        return
    if loop.get('maximum') != MAX_FOLLOWUPS or not 0 <= loop['used'] <= MAX_FOLLOWUPS:
        raise ValueError('Invalid recovery follow-up budget')
    plan = read(failed / 'plan.json')
    if sha(failed / 'plan.json') != task_state['plan_sha256']:
        raise ValueError('Failed recovery plan identity changed')
    if tree(failed / 'source') != plan['source_hashes']:
        raise ValueError('Failed recovery source identity changed')
    if loop.get('failed_task') != str(failed) or loop['status'] == 'pending':
        if loop['used'] >= MAX_FOLLOWUPS:
            require_user(queue, root, state, loop,
                         'The two authorized recovery corrections are exhausted; review the evidence and authorize another correction')
            return
        loop['used'] += 1
        directory = root / 'recovery_followups' / f"{loop['used']:03d}"
        loop.update(status='preparing', failed_task=str(failed), directory=str(directory))
        save(root / 'state.json', state)  # Charge before any agent launch.
        directory.mkdir(parents=True)
        snapshot(failed / 'source', directory / 'candidate')
        save(directory / 'context.json', dict(failed_task=str(failed), plan=plan,
             campaign=str(root), prior_followups=str(root / 'recovery_followups'),
             reservations=str(queue / 'reservations'), at=time.time()))
        prompt = (
            f'Repair ONE failed recovery mechanism. Read {directory / "context.json"} and '
            f'{failed / "runner/command.log"}. Work only inside {directory}. '
            'Run concrete source checks and preserve diagnostic stderr. A missing test is work to do. '
            'Modify candidate only; preserve qualification JSON, original attempt identities, '
            'quiescence/ownership checks, clock/model/numerical requirements and read-only scope. '
            'No devices, reset, reboot, unmapping, process killing, quarantine changes, builds, '
            'queue changes, booking extension or fabricated receipts. Privileged read-only '
            'inspection may be prepared for the existing GPU worker, never claimed tested here. '
            'Do not skip inaccessible processes or infer quiescence from missing evidence. '
            'Preserve entrypoint and argument contract. Add meaningful regression tests and run them. '
            f'Write {directory / "validation.json"} with status passed, source_hashes mapping '
            'all candidate files to SHA256 excluding __pycache__, and evidence_hashes mapping '
            'test logs relative to this work directory to SHA256. Return retry only for a tested '
            'correction; otherwise blocked with the precise external action needed. '
            'Read prior follow-up evidence to avoid repeating failed approaches.')
        launch_agent(directory / 'agent', directory, prompt, ['retry', 'blocked'])
        event(queue, str(directory) + ':start',
              f'Automatically investigating failed GPU recovery ({loop["used"]}/{MAX_FOLLOWUPS}): {failed}', agent='build')
        return
    directory = Path(loop['directory'])
    if loop['status'] == 'preparing':
        if launch_alive(directory / 'agent'):
            return
        decision = read(directory / 'agent/decision.json', {})
        if decision.get('action') != 'retry':
            # Agent interruption gets another bounded investigation, not silence.
            if not decision and loop['used'] < MAX_FOLLOWUPS:
                loop['status'] = 'pending'
                return
            require_user(queue, root, state, loop, decision.get('explanation', 'Recovery agent exited without a decision; inspect its log'))
            return
        try:
            candidate = validated_candidate(directory, failed / 'source')
        except (OSError, ValueError) as error:
            loop['status'] = 'pending'
            loop['last_error'] = str(error)
            return
        if (directory / 'review/intent.json').exists():
            # The coordinator may have stopped after starting review but before
            # saving its phase. Adopt the recorded review, never launch twice.
            loop['status'] = 'reviewing'
            return
        if state.get('execution_policy') == 'iterative' and not (directory / 'prerequisite.json').exists():
            task = enqueue_recovery(queue, Path(plan['context']['task']), candidate,
                                    plan['argv'], plan['timeout'])
            save(directory / 'handoff.json', dict(task=str(task), parent=str(failed),
                 validation_sha256=sha(directory / 'validation.json'),
                 review='deferred_iterative_policy', at=time.time()))
            state['recovery_action'] = str(task)
            loop.update(status='queued', successor=str(task))
            event(queue, str(directory) + ':queued',
                  f'Tested recovery correction queued: {task}', agent='benchmark')
            return
        save(directory / 'review_pins.json', tree(candidate))
        prompt = (
            f'Read-only review of recovery correction {candidate}. Original: {failed}. '
            f'Read {directory / "context.json"}, validation.json and test logs. '
            'Inspect the actual source diff. Verify ownership, quiescence, source identities, '
            'pristine-state checks, unchanged entrypoint contract and no device mutations beyond '
            'the original qualified scope. No weakened gates, hidden permission bypass, invented '
            'receipts or treating source tests as board proof. Run independent device-free tests '
            'where useful, writing only reviewer evidence outside candidate. Do not change sources '
            'or queue state. Return accept only if the correction is justified and tests cover '
            'the failure; otherwise blocked with the exact missing check or required correction.')
        launch_agent(directory / 'review', directory, prompt, ['accept', 'blocked'])
        loop['status'] = 'reviewing'
    elif loop['status'] in ['reviewing', 'awaiting_prerequisite']:
        if launch_alive(directory / 'review'):
            return
        decision = read(directory / 'review/decision.json', {})
        if decision.get('action') != 'accept':
            loop.update(status='pending', last_error=decision.get('explanation', 'Reviewer interrupted'))
            return
        candidate = validated_candidate(directory, failed / 'source')
        if tree(candidate) != read(directory / 'review_pins.json'):
            raise ValueError('Recovery source changed during independent review')
        prerequisite = read(directory / 'prerequisite.json', {})
        if prerequisite:
            if read(queue / 'config.json', {}).get('recovery_installation_policy') == 'user_only':
                loop['status'] = 'superseded_user_only'
                loop['error'] = 'System-wide helper proposal withdrawn; prepare user-only recovery'
                return
            from campaign_common import BENCH_HOST
            if prerequisite.get('kind') != 'process_inspector':
                raise ValueError('Unknown recovery prerequisite')
            readiness = read(queue / 'host_readiness' / BENCH_HOST / 'process_inspector.json', {})
            if readiness.get('host') != BENCH_HOST or readiness.get('sha256') != prerequisite['sha256']:
                loop['status'] = 'awaiting_prerequisite'
                event(queue, str(directory) + ':install-inspector',
                      'An administrator must run bench install-inspector on the GPU host. '
                      'The tested recovery will queue automatically after installation; '
                      'the existing booking deadline is unchanged.', agent='build', action_required=True)
                return
        task = enqueue_recovery(queue, Path(plan['context']['task']), candidate,
                                plan['argv'], plan['timeout'])
        save(directory / 'handoff.json', dict(task=str(task), parent=str(failed),
              validation_sha256=sha(directory / 'validation.json'),
              review_sha256=sha(directory / 'review/decision.json'), at=time.time()))
        state['recovery_action'] = str(task)
        loop.update(status='queued', successor=str(task))
        event(queue, str(directory) + ':queued',
              f'Reviewed recovery correction queued to the booked GPU worker: {task}. '
              'Hardware recovery remains unproven until its scoped receipt passes.', agent='build')
