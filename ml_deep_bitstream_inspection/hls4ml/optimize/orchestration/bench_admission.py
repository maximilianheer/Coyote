"""Explicit, evidence-bound admission decisions without rewriting measured runs."""

from datetime import datetime
from pathlib import Path

from bench_common import read, sha

DECISION_FILE = 'admission_decision.json'


def selected_sessions(run):
    """Bind decisions to the selected attempts, not mutable report/status fields."""
    selected = []
    sessions = read(run / 'state.json')['sessions']
    if not sessions:
        raise ValueError('Admission requires completed sessions')
    for session in sessions:
        if session.get('status') != 'passed' or not session.get('attempts'):
            raise ValueError('Admission requires every session to pass')
        attempt_name = session['attempts'][-1]
        attempt = (run / attempt_name).resolve()
        if not attempt.is_relative_to(run.resolve()):
            raise ValueError('Admission attempt must belong to this run')
        status = read(attempt / 'status.json')
        if (status.get('status') != 'passed' or not status.get('safe')
                or not status.get('eligible')):
            raise ValueError('Admission requires passed, safe and eligible sessions')
        if status.get('validation_status') == 'not_run':
            raise ValueError('Skipped validation cannot be admitted by this workflow')
        for stage in ['02_admit', '03_collect', '05_cleanup']:
            receipt = read(attempt / stage / 'output.json')
            if receipt.get('status') != 'passed':
                raise ValueError('Admission requires passed validation and collection receipts')
            if receipt.get('validation_status') == 'not_run' or receipt.get('qualification') == 'skipped_by_user':
                raise ValueError('Skipped validation cannot be admitted by this workflow')
            if stage == '05_cleanup' and receipt.get('safe') is not True:
                raise ValueError('Admission requires safe cleanup')
        selected.append(dict(id=session['id'], variant=session['variant'],
                             round=session['round'], attempt=attempt_name))
    return selected


def evidence_paths(run, sessions):
    paths = [run / 'definition.json', run / 'seal.json']
    for session in sessions:
        attempt = run / session['attempt']
        paths.extend(attempt / name for name in [
            'status.json', 'evidence.json', '02_admit/output.json',
            '03_collect/output.json', '03_collect/trials.jsonl', '05_cleanup/output.json',
        ])
    return paths


def create_decision(run, reason, authority='explicit user instruction'):
    """Prepare a decision only for a fully validated and integrity-checked run."""
    from bench_common import verify
    from benchctl import verify_session

    run = run.resolve()
    verify(run)
    sessions = selected_sessions(run)
    for session in sessions:
        verify_session(run / session['attempt'])
    if not reason.strip():
        raise ValueError('An explicit admission reason is required')
    return dict(schema=1, decision='admit', created_at=datetime.now().astimezone().isoformat(),
                run=str(run), authority=authority, reason=reason,
                scientific_admission='standard', eligible_for_primary_results=True,
                correctness='passed', ordering_attestation='not_claimed',
                sessions=sessions,
                evidence_sha256={str(path.relative_to(run)): sha(path)
                                 for path in evidence_paths(run, sessions)})


def resolve_admission(run):
    """Resolve current admission; historical sealed labels remain unchanged."""
    run = Path(run).resolve()
    path = run / DECISION_FILE
    if not path.exists():
        return None
    decision = read(path)
    if (decision.get('schema') != 1 or decision.get('decision') != 'admit'
            or decision.get('run') != str(run)
            or decision.get('scientific_admission') != 'standard'
            or decision.get('eligible_for_primary_results') is not True
            or decision.get('correctness') != 'passed'
            or not decision.get('reason') or not decision.get('authority')):
        raise ValueError('Invalid or mismatched admission decision')
    sessions = selected_sessions(run)
    if decision.get('sessions') != sessions:
        raise ValueError('Admission decision does not match selected sessions')
    expected = {str(p.relative_to(run)) for p in evidence_paths(run, sessions)}
    pins = decision.get('evidence_sha256', {})
    if set(pins) != expected:
        raise ValueError('Admission decision evidence set changed')
    for name, digest in pins.items():
        if sha(run / name) != digest:
            raise ValueError('Admission evidence changed: ' + name)
    return dict(scientific_admission='standard', eligible_for_primary_results=True,
                primary_eligible=True, correctness='passed', validation_status='passed',
                admission_decision=str(path), admission_decision_sha256=sha(path))
