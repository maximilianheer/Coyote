"""Publish an explicitly authorized repeat without replacing completed evidence."""

import argparse
from pathlib import Path
import time

import campaignctl
from campaign_common import DEFAULT_QUEUE, engine_snapshot, lock, read, save, sha, snapshot, tree


def publish(queue, root, candidate, validation, authorization):
    queue = queue.resolve()
    root = root.resolve()
    candidate = candidate.resolve()
    if root.parent != queue / 'experiments':
        raise ValueError('Campaign must belong to this queue')
    order = read(authorization)
    if order.get('sender') != 'user' or order.get('campaign') != str(root):
        raise ValueError('Matching explicit user repeat authorization required')
    evidence = read(validation)
    if evidence.get('status') != 'passed' or evidence.get('source_hashes') != tree(candidate):
        raise ValueError('Candidate source validation missing or changed')
    if not evidence.get('evidence_hashes'):
        raise ValueError('Validation evidence required')
    for name, digest in evidence['evidence_hashes'].items():
        path = (validation.parent / name).resolve()
        if not path.is_relative_to(validation.parent.resolve()) or sha(path) != digest:
            raise ValueError('Validation evidence changed')
    with lock(queue / 'queue.lock', wait=True):
        state, previous, spec = campaignctl.verified(root)
        if state['phase'] not in {'complete', 'complete_provisional'} or state.get('recovery_required'):
            raise ValueError('Repeat requires completed, safely retired predecessor')
        if evidence.get('parent') != str(previous):
            raise ValueError('Validated predecessor changed')
        for task in (root / 'tasks').glob('*'):
            if (task / 'claim.json').exists() and not (task / 'result.json').exists():
                raise ValueError('A predecessor task remains in flight')
        baseline = campaignctl.campaign_contract(root, previous)
        if campaignctl.contract(candidate, spec) != baseline:
            raise ValueError('Repeat changed scientific contract')
        number = state['revision'] + 1
        revision = root / 'revisions' / f'{number:03d}'
        revision.mkdir()
        save(revision / 'repeat_intent.json', dict(
            at=time.time(), parent=str(previous), before=state,
            authorization=str(authorization.resolve()), authorization_sha256=sha(authorization),
            validation=str(validation.resolve()), validation_sha256=sha(validation),
            charged_repair=False, reason='Explicit user repeat; existing correction history retained'))
        snapshot(candidate, revision / 'bundle')
        save(revision / 'spec.json', spec)
        save(revision / 'contract.json', baseline)
        engine = engine_snapshot(revision / 'engine')
        save(revision / 'policy_seal.json', dict(engine=engine, contract=sha(revision / 'contract.json')))
        save(revision / 'policy_reference.json', dict(revision=str(revision.relative_to(root))))
        save(revision / 'source_hashes.json', tree(revision / 'bundle'))
        save(revision / 'accepted.json', read(previous / 'accepted.json'))
        save(revision / 'ancestry.json', dict(parent=str(previous), kind='user_authorized_repeat',
                                             authorization=str(authorization.resolve())))
        # Record completed report/run pointers above before selecting the new run.
        for key in ('benchmark_run', 'report', 'report_review', 'report_reconciliation', 'error',
                    'correctness', 'validation_status', 'qualification'):
            state.pop(key, None)
        state.update(revision=number, phase='building', builds={}, sessions={})
        save(root / 'state.json', state)
        return revision


def pending_labels(queue, root, revision):
    """Drop inherited completion labels only before a repeat has task results."""
    with lock(queue / 'queue.lock', wait=True):
        state = read(root / 'state.json')
        if root / 'revisions' / f'{state["revision"]:03d}' != revision:
            raise ValueError('Repeat is no longer current')
        if not (revision / 'repeat_intent.json').is_file():
            raise ValueError('Recorded repeat required')
        if list((root / 'tasks').glob(f'{state["revision"]:03d}_*/result.json')):
            raise ValueError('Do not replace live result labels')
        for key in ('correctness', 'validation_status', 'qualification'):
            state.pop(key, None)
        save(root / 'state.json', state)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--queue', type=Path, default=DEFAULT_QUEUE)
    parser.add_argument('campaign', type=Path)
    parser.add_argument('--candidate', type=Path, required=True)
    parser.add_argument('--validation', type=Path, required=True)
    parser.add_argument('--authorization', type=Path, required=True)
    args = parser.parse_args()
    print(publish(args.queue, args.campaign, args.candidate, args.validation, args.authorization))
