"""Explicit policy revisions preserve scientific contracts and old engine seals."""

import argparse
from pathlib import Path
import time

import campaignctl
from campaign_common import DEFAULT_QUEUE, engine_snapshot, lock, read, save, sha, snapshot, tree
from net_iterative_policy import install


def migrate(queue, root):
    root = root.resolve()
    if root.parent != queue.resolve() / 'experiments':
        raise ValueError('Campaign must belong to this queue')
    with lock(queue / 'queue.lock', wait=True):
        state, previous, spec = campaignctl.verified(root)
        if spec.get('execution_policy') == 'iterative':
            return previous
        if state['phase'] not in {'ready', 'needs_attention', 'repair_pending'}:
            raise RuntimeError('Wait for an idle campaign task boundary')
        if (previous / 'repair').exists():
            raise RuntimeError('An existing repair must finish before policy migration')
        for task in (root / 'tasks').glob('*'):
            if (task / 'claim.json').exists() and not (task / 'result.json').exists():
                raise RuntimeError('Task still in flight: ' + str(task))
        number = state['revision'] + 1
        revision = root / 'revisions' / f'{number:03d}'
        revision.mkdir()
        save(revision / 'migration_intent.json', dict(at=time.time(), parent=str(previous),
             authorization='User approved iterative-policy plan and requested current-campaign integration',
             before=state))
        snapshot(previous / 'bundle', revision / 'bundle')
        install(revision / 'bundle')
        spec['execution_policy'] = 'iterative'
        save(revision / 'spec.json', spec)
        # The benchmark workload, model, metrics, clocks and existing scientific
        # waiver are byte-for-byte the old contract. Only execution policy and
        # adapter orchestration change in this explicit revision.
        baseline = campaignctl.contract(revision / 'bundle', spec)
        if baseline != campaignctl.campaign_contract(root, previous):
            raise ValueError('Policy migration unexpectedly changed the scientific contract')
        save(revision / 'contract.json', baseline)
        engine = engine_snapshot(revision / 'engine')
        save(revision / 'policy_seal.json', dict(engine=engine, contract=sha(revision / 'contract.json')))
        save(revision / 'policy_reference.json', dict(revision=str(revision.relative_to(root))))
        save(revision / 'source_hashes.json', tree(revision / 'bundle'))
        save(revision / 'accepted.json', read(previous / 'accepted.json', {}))
        save(revision / 'ancestry.json', dict(parent=str(previous), kind='user_authorized_execution_policy',
             charged_repair=False, deferred_checks=['GPU-only qualification', 'HIP trace audit',
             'exhaustive admission', 'postcollection qualification', 'blocking agent success review']))
        # Keep the original failed-task identity and recovery state intact.
        state.update(revision=number, phase='building', builds={}, sessions={})
        state.pop('benchmark_run', None)
        state['execution_policy'] = 'iterative'
        save(root / 'state.json', state)
        save(revision / 'migration_completed.json', dict(at=time.time(), used_revisions=state['used_revisions'],
             max_revisions=state['max_revisions'], recovery_required=state.get('recovery_required', False)))
        return revision


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--queue', type=Path, default=DEFAULT_QUEUE)
    parser.add_argument('campaign', type=Path)
    args = parser.parse_args()
    print(migrate(args.queue.resolve(), args.campaign))
