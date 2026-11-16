"""Admission is explicit, run-bound, evidence-bound and independent of raw labels."""

import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

import benchctl
from bench_admission import create_decision, resolve_admission
from bench_common import sha, validation_labels
from campaign_common import save


class AdmissionTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.run = Path(self.temporary.name) / 'run'
        self.attempt = self.run / 'sessions/round_01_OPT17/attempt_01'
        save(self.run / 'definition.json', {'report': {'scientific_admission': 'provisional'}})
        save(self.run / 'seal.json', {'fixture': True})
        save(self.run / 'state.json', {'sessions': [dict(id='round_01_OPT17', variant='OPT17', round=1,
             status='passed', attempts=['sessions/round_01_OPT17/attempt_01'])]})
        save(self.attempt / 'status.json', dict(status='passed', safe=True, eligible=True))
        save(self.attempt / 'evidence.json', {})
        for stage in ['02_admit', '03_collect', '05_cleanup']:
            save(self.attempt / stage / 'output.json', dict(status='passed', safe=True))
        (self.attempt / '03_collect/trials.jsonl').write_text('{"scientific_admission":"provisional"}\n')

    def tearDown(self):
        self.temporary.cleanup()

    def decision(self):
        with patch('bench_common.verify'), patch('benchctl.verify_session'):
            value = create_decision(self.run, 'User accepts completed correctness checks')
        save(self.run / 'admission_decision.json', value)
        return value

    def test_missing_decision_keeps_original_labels(self):
        self.assertIsNone(resolve_admission(self.run))
        self.assertEqual(validation_labels(self.run)['scientific_admission'], 'provisional')

    def test_admission_preserves_frozen_definition_and_trials(self):
        definition = sha(self.run / 'definition.json')
        trials = sha(self.attempt / '03_collect/trials.jsonl')
        self.decision()
        labels = validation_labels(self.run)
        self.assertEqual(labels['scientific_admission'], 'standard')
        self.assertTrue(labels['eligible_for_primary_results'])
        self.assertEqual(labels['correctness'], 'passed')
        self.assertEqual(sha(self.run / 'definition.json'), definition)
        self.assertEqual(sha(self.attempt / '03_collect/trials.jsonl'), trials)
        self.assertEqual(validation_labels(self.run), labels)

    def test_copied_decision_does_not_admit_another_run(self):
        self.decision()
        other = self.run.parent / 'unvalidated_revision007'
        shutil.copytree(self.run, other)
        with self.assertRaisesRegex(ValueError, 'mismatched'):
            resolve_admission(other)

    def test_changed_receipt_rejected(self):
        self.decision()
        save(self.attempt / '03_collect/output.json', dict(status='passed', altered=True))
        with self.assertRaisesRegex(ValueError, 'evidence changed'):
            resolve_admission(self.run)

    def test_changed_trial_rejected(self):
        self.decision()
        (self.attempt / '03_collect/trials.jsonl').write_text('{}\n')
        with self.assertRaisesRegex(ValueError, 'evidence changed'):
            resolve_admission(self.run)

    def test_changed_selection_rejected(self):
        self.decision()
        state = json.loads((self.run / 'state.json').read_text())
        state['sessions'][0]['round'] = 2
        save(self.run / 'state.json', state)
        with self.assertRaisesRegex(ValueError, 'selected sessions'):
            resolve_admission(self.run)

    def test_skipped_validation_never_admitted(self):
        save(self.attempt / 'status.json', dict(status='passed', safe=True, eligible=True,
                                               validation_status='not_run'))
        with self.assertRaisesRegex(ValueError, 'Skipped validation'):
            self.decision()
        self.assertFalse(validation_labels(self.run)['eligible_for_primary_results'])

    def test_skipped_admission_receipt_never_admitted(self):
        save(self.attempt / '02_admit/output.json', dict(status='passed', qualification='skipped_by_user'))
        with self.assertRaisesRegex(ValueError, 'Skipped validation'):
            self.decision()

    def test_report_regeneration_uses_admission_without_mutating_trials(self):
        import benchctl
        from test_benchctl import Experiments

        fixture = Experiments()
        fixture.setUp()
        try:
            fixture.spec['report'].update(scientific_admission='provisional',
                                          waiver_reason='Pending policy decision')
            run = fixture.prepare()
            benchctl.run_campaign(run)
            before = sha(run / 'definition.json')
            decision = create_decision(run, 'Explicit user admission after validation')
            save(run / 'admission_decision.json', decision)
            output = benchctl.render(run)
            review = json.loads((output / 'data/review.json').read_text())
            self.assertEqual(review['scientific_admission'], 'standard')
            self.assertTrue(review['eligible_for_primary_results'])
            definition = json.loads((output / 'report_definition.json').read_text())
            self.assertEqual(definition['admission_decision_sha256'], sha(run / 'admission_decision.json'))
            self.assertEqual(sha(run / 'definition.json'), before)
        except Exception:
            for log in fixture.base.glob('runs/*/reports/*/generation.log'):
                print(log.read_text())
            raise
        finally:
            fixture.tearDown()

    def test_campaign_admission_updates_only_selected_run_and_is_idempotent(self):
        import socket
        from campaign_admission import admit

        queue = Path(self.temporary.name) / 'queue'
        campaign = queue / 'experiments/example'
        target = campaign / 'revisions/008/measurements/validated'
        target.parent.mkdir(parents=True)
        shutil.move(str(self.run), target)
        self.run = target
        self.attempt = self.run / 'sessions/round_01_OPT17/attempt_01'
        old = campaign / 'revisions/007/measurements/unvalidated/state.json'
        save(old, {'status': 'complete', 'validation_status': 'not_run'})
        old_hash = sha(old)
        save(queue / 'config.json', {'build_host': socket.gethostname()})
        save(campaign / 'state.json', dict(phase='complete_provisional', revision=8,
                                         benchmark_run=str(self.run), used_revisions=12))
        with patch('bench_common.verify'), patch('benchctl.verify_session'):
            path = admit(queue, campaign, 'Explicit user decision')
        decision_hash = sha(path)
        self.assertEqual(admit(queue, campaign, 'Explicit user decision'), path)
        state = json.loads((campaign / 'state.json').read_text())
        self.assertEqual(state['phase'], 'complete')
        self.assertEqual(state['used_revisions'], 12)
        self.assertTrue(state['eligible_for_primary_results'])
        self.assertEqual(sha(path), decision_hash)
        self.assertEqual(sha(old), old_hash)

    def test_missing_pin_rejected(self):
        value = self.decision()
        value['evidence_sha256'].pop('seal.json')
        save(self.run / 'admission_decision.json', value)
        with self.assertRaisesRegex(ValueError, 'evidence set'):
            resolve_admission(self.run)


if __name__ == '__main__':
    unittest.main()
