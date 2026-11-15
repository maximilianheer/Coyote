"""Status must distinguish liveness, unvalidated activity and actual completion."""
import json
import io
from contextlib import redirect_stdout
from unittest.mock import patch
from pathlib import Path
import tempfile
import unittest

from campaign_progress import task_progress, last_journal_event


class ProgressTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.task = self.base / 'task'
        self.attempt = self.base / 'attempt'
        self.run = self.base / 'run'
        self.write(self.task / 'claim.json', dict(attempt=str(self.attempt), run=str(self.run)))
        self.write(self.run / 'definition.json', dict(inputs=[{}, {}],
                   protocol=dict(repetitions=2, warmups=1),
                   report=dict(scientific_admission='provisional')))
        self.write(self.attempt / 'status.json', dict(status='running', stage='collect', heartbeat=100))

    def write(self, path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value))

    def text(self):
        return '\n'.join(task_progress(self.task))

    def test_bench_status_renders_active_task_details(self):
        import campaign_worker
        queue = self.base / 'queue'
        local = self.base / 'local'
        shared = self.base / 'shared'
        self.write(queue / 'config.json', dict(benchmark_host='gpu-host'))
        self.write(local / 'current.json', dict(local=str(local)))
        self.write(local / 'reservation.json', dict(deadline=9999999999, shared=str(shared)))
        self.write(shared / 'status.json', dict(status='running', task=str(self.task)))
        self.write(self.attempt / 'changing_inputs/reset.json', dict(status='passed'))
        output = io.StringIO()
        with patch.object(campaign_worker, 'local_base', return_value=local), redirect_stdout(output):
            campaign_worker.print_status(queue)
        self.assertIn('Stage: collect', output.getvalue())
        self.assertIn('Reset/rearm: passed', output.getvalue())
        self.assertIn('Last completed progress:', output.getvalue())

    def test_heartbeat_is_not_completed_progress(self):
        text = self.text()
        self.assertIn('Worker heartbeat:', text)
        self.assertNotIn('Last completed progress:', text)
        self.assertNotIn('Validated measurements:', text)

    def test_successful_reset_and_failed_stage_display_separately(self):
        self.write(self.attempt / 'changing_inputs/reset.json', dict(status='passed'))
        self.write(self.attempt / '03_collect/exit.json', dict(returncode=1, finished_at=200))
        text = self.text()
        self.assertIn('Reset/rearm: passed', text)
        self.assertIn('03_collect: FAILED', text)
        self.assertIn('Last completed progress: Reset/rearm', text)

    def test_only_validated_rows_count(self):
        self.write(self.attempt / 'measurements/trials.json', [
            dict(valid=True, warmup=True), dict(valid=True, warmup=False),
            dict(valid=False, warmup=False), dict(warmup=False)])
        self.assertIn('Validated measurements: 1/4; warmups: 1/2', self.text())
        self.assertIn('Scientific status: provisional', self.text())

    def test_partial_journal_line_preserves_latest_complete_event(self):
        path = self.attempt / 'measurements/trial_journal.jsonl'
        path.parent.mkdir()
        path.write_text('{"event":"begin","input":"test","repetition":1}\n{"event":')
        self.assertEqual(last_journal_event(path)['event'], 'begin')
        text = self.text()
        self.assertIn('Latest trial activity: begin', text)
        self.assertNotIn('Validated measurements:', text)

    def test_missing_or_incomplete_files_do_not_break_status(self):
        path = self.attempt / 'measurements/trials.json'
        path.parent.mkdir()
        path.write_text('[{')
        self.assertIn('Stage: collect', self.text())
        self.assertNotIn('Validated measurements:', self.text())
        self.assertIn('waiting for the session claim', task_progress(self.base / 'missing')[0])

    def test_native_collection_total_includes_warmups(self):
        self.write(self.attempt / '03_collect/output.json', dict(status='passed', trials=2640))
        self.assertIn('2640 total trials (including warmups)', self.text())

    def test_live_heartbeat_does_not_hide_native_failure(self):
        self.write(self.attempt / 'measurements/status.json',
                   dict(status='failed_holding_mappings', safe=False, error='NIC retry exceeded'))
        text = self.text()
        self.assertIn('FAILURE: measurements: failed_holding_mappings', text)
        self.assertIn('Reason: NIC retry exceeded', text)
        self.assertIn('A live heartbeat is not benchmark progress', text)


if __name__ == '__main__':
    unittest.main()
