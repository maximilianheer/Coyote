"""Device-free tests for shared dispatch, immutable contracts and hard deadlines."""

import copy
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import yaml

import campaignctl
import campaign_worker
import campaign_watchdog
import campaign_agents
from campaign_common import HERE, read, save, sha, tree


class CampaignTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='campaign-test-')
        self.base = Path(self.temp.name)
        self.queue = self.base / 'queue'
        campaignctl.initialize(self.queue, simulation=True)
        self.bundle = self.base / 'bundle'
        self.bundle.mkdir()
        self.benchmark = yaml.safe_load((HERE / 'examples/simulated.yaml').read_text())
        self.benchmark['adapter']['root'] = 'adapter'
        self.benchmark['environment']['require']['host'] = socket.gethostname()
        self.benchmark['environment']['lease'] = str(self.base / 'board.lock')
        self.benchmark['inputs'][0]['path'] = str(HERE / 'examples/simulated/input.txt')
        self.benchmark['protocol'].update(rounds=1, warmups=1, repetitions=2)
        self.benchmark['report']['recipes'] = []
        import shutil
        shutil.copytree(HERE / 'examples/simulated', self.bundle / 'adapter')
        self.spec = dict(schema=1, name='simulated', execution_policy='strict',
                         benchmark=dict(spec='bench.yaml', max_session_seconds=60))

    def tearDown(self):
        self.temp.cleanup()

    def submit(self):
        (self.bundle / 'bench.yaml').write_text(yaml.safe_dump(self.benchmark))
        (self.bundle / 'campaign.yaml').write_text(yaml.safe_dump(self.spec))
        return campaignctl.submit(self.queue, self.bundle / 'campaign.yaml')

    def test_prepare_dispatch_once_and_complete_sessions(self):
        root = self.submit()
        campaignctl.tick(self.queue)
        state = read(root / 'state.json')
        self.assertEqual(state['phase'], 'ready')
        reservation = dict(id='test', deadline=time.time() + 300, cleanup_seconds=30)
        local = self.base / 'local'
        local.mkdir()
        task = campaign_worker.next_task(self.queue, reservation)
        self.assertIsNotNone(task)
        self.assertIsNone(campaign_worker.next_task(self.queue, reservation))
        self.assertTrue(campaign_worker.execute_task(task, local))
        campaignctl.tick(self.queue)
        state = read(root / 'state.json')
        self.assertEqual(sum(v == 'passed' for v in state['sessions'].values()), 1)
        second = campaign_worker.next_task(self.queue, reservation)
        self.assertIsNotNone(second)
        self.assertTrue(campaign_worker.execute_task(second, local))
        # Do not invoke a real review agent in tests.
        with patch('campaignctl.agent_tick'):
            campaignctl.tick(self.queue)
        state = read(root / 'state.json')
        self.assertEqual(state['phase'], 'reviewing', state)
        self.assertTrue((Path(state['report']) / 'report.pdf').exists())

    def test_iterative_collects_and_reports_without_agent_review(self):
        self.spec['execution_policy'] = 'iterative'
        root = self.submit()
        campaignctl.tick(self.queue)
        reservation = dict(id='test', deadline=time.time() + 300, cleanup_seconds=30)
        local = self.base / 'iterative_worker'
        local.mkdir()
        with patch('campaignctl.agent_tick') as review:
            for _ in range(2):
                task = campaign_worker.next_task(self.queue, reservation)
                self.assertTrue(campaign_worker.execute_task(task, local))
                campaignctl.tick(self.queue)
        review.assert_not_called()
        state = read(root / 'state.json')
        self.assertEqual(state['phase'], 'complete')
        self.assertEqual(state['report_review'], 'optional_not_blocking')
        self.assertTrue((Path(state['report']) / 'report.pdf').exists())

    def test_report_revision_preserves_skipped_validation_and_original_evidence(self):
        self.spec['execution_policy'] = 'iterative'
        self.benchmark['report'].update(scientific_admission='provisional',
                                        waiver_reason='Fixture collection waiver')
        root = self.submit()
        campaignctl.tick(self.queue)
        reservation = dict(id='test', deadline=time.time() + 300, cleanup_seconds=30)
        local = self.base / 'report_worker'
        local.mkdir()
        for _ in range(2):
            task = campaign_worker.next_task(self.queue, reservation)
            self.assertTrue(campaign_worker.execute_task(task, local))
            # Model an explicit skipped-validation receipt in this test fixture.
            attempt = Path(read(task / 'result.json')['attempt'])
            status = read(attempt / 'status.json')
            status.update(validation_status='not_run', eligible_for_primary_results=False)
            save(attempt / 'status.json', status)
            campaignctl.tick(self.queue)
        state = read(root / 'state.json')
        run = Path(state['benchmark_run'])
        original = Path(state['report'])
        original_hashes = tree(original)
        evidence_hashes = tree(run / 'sessions')
        with patch('benchctl.launch', side_effect=AssertionError('Report accessed hardware')):
            revised = campaignctl.revise_existing_report(self.queue, root)
        self.assertNotEqual(original, revised)
        self.assertEqual(tree(original), original_hashes)
        self.assertEqual(tree(run / 'sessions'), evidence_hashes)
        self.assertEqual(read(original / 'data/statistics.json'), read(revised / 'data/statistics.json'))
        for data in [read(root / 'state.json'), read(run / 'state.json'),
                     read(revised / 'data/review.json')]:
            self.assertEqual(data['correctness'], 'not_run')
            self.assertEqual(data['validation_status'], 'not_run')
            self.assertEqual(data['qualification'], 'skipped_by_user')
            self.assertFalse(data['eligible_for_primary_results'])
        self.assertIn('VALIDATION NOT RUN', (revised / 'figures/01_latency.svg').read_text())
        self.assertIn('validation_status=not_run', (revised / 'README.md').read_text())
        (attempt / '03_collect/trials.jsonl').write_text('corrupted evidence')
        with self.assertRaisesRegex(ValueError, 'evidence changed'):
            campaignctl.revise_existing_report(self.queue, root)
        self.assertEqual(read(root / 'state.json')['report'], str(revised))

    def test_gpu_runtime_repair_promotes_without_build_agent(self):
        root = self.submit()
        save(root / 'agent_policy.json', {'runtime_owner': 'gpu'})
        task = root / 'tasks/000_round_01_TEST'
        save(task / 'result.json', {'status': 'failed', 'safe': True})
        state = read(root / 'state.json')
        state.update(phase='repair_pending', evidence=str(task), failed_candidate='TEST')
        save(root / 'state.json', state)
        with patch.object(campaign_agents, 'reservation_for', return_value={'id': 'booking'}):
            local = self.base / 'local_agent'
            save(local / 'reservation.json', {'id': 'booking'})
            candidate = campaign_agents.begin_repair(self.queue, root, local)
            (candidate / 'adapter/runtime_fix.txt').write_text('tested new runtime\n')
            repair = candidate.parent
            (repair / 'regression.log').write_text('runtime regression passed\n')
            validation = repair / 'test_receipt.json'
            save(validation, dict(status='passed', source_hashes=tree(candidate),
                 evidence_hashes={'regression.log': sha(repair / 'regression.log')}))
            with patch.object(campaignctl, 'spawn_record') as spawn:
                campaign_agents.publish_repair(self.queue, root, local, validation)
                spawn.assert_not_called()
        final = read(root / 'state.json')
        self.assertEqual(final['revision'], 1)
        self.assertEqual(final['used_revisions'], 1)
        self.assertEqual(final['phase'], 'building')
        self.assertTrue((root / 'revisions/000/repair/validation.json').exists())

    def test_gpu_repair_refuses_exhausted_budget(self):
        root = self.submit()
        save(root / 'agent_policy.json', {'runtime_owner': 'gpu'})
        state = read(root / 'state.json')
        state.update(phase='repair_pending', failed_candidate='TEST', repairs_by_candidate={'TEST': 3})
        save(root / 'state.json', state)
        with patch.object(campaign_agents, 'reservation_for', return_value={'id': 'booking'}):
            with self.assertRaisesRegex(RuntimeError, 'budget exhausted'):
                campaign_agents.begin_repair(self.queue, root, self.base)
        self.assertFalse((root / 'revisions/000/repair').exists())

    def test_recovery_required_blocks_dispatch_even_without_marker(self):
        root = self.submit()
        campaignctl.tick(self.queue)
        state = read(root / 'state.json')
        state['recovery_required'] = True
        save(root / 'state.json', state)
        reservation = dict(id='test', deadline=time.time() + 300, cleanup_seconds=30)
        self.assertIsNone(campaign_worker.next_task(self.queue, reservation))

    def test_capacity_deadline_and_quarantine_block_dispatch(self):
        root = self.submit()
        campaignctl.tick(self.queue)
        reservation = dict(id='test', deadline=time.time() + 50, cleanup_seconds=30)
        self.assertIsNone(campaign_worker.next_task(self.queue, reservation))
        reservation['deadline'] += 100
        save(Path(str(self.base / 'board.lock') + '.bench-unsafe.json'), {'reason': 'test'})
        self.assertIsNone(campaign_worker.next_task(self.queue, reservation))

    def test_provisional_collection_is_not_promoted_by_report_review(self):
        self.benchmark['report'].update(scientific_admission='provisional',
                                        waiver_reason='User permits provisional data before ordering proof')
        root = self.submit()
        campaignctl.tick(self.queue)
        state = read(root / 'state.json')
        reservation = dict(id='provisional', deadline=time.time() + 300, cleanup_seconds=30)
        local = self.base / 'provisional_worker'
        local.mkdir()
        for _ in range(2):
            task = campaign_worker.next_task(self.queue, reservation)
            self.assertTrue(campaign_worker.execute_task(task, local))
            attempt = Path(read(task / 'result.json')['attempt'])
            status = read(attempt / 'status.json')
            self.assertEqual(status['scientific_admission'], 'provisional')
            self.assertFalse(status['eligible_for_primary_results'])
            with patch('campaignctl.agent_tick'):
                campaignctl.tick(self.queue)
        state, revision, spec = campaignctl.verified(root)
        self.assertEqual(state['phase'], 'reviewing')
        save(revision / 'review/decision.json', {'action': 'accept', 'explanation': 'Fixture review', 'evidence': []})
        campaignctl.agent_tick(self.queue, root, state, revision, spec, review=True)
        self.assertEqual(state['phase'], 'complete_provisional')
        self.assertFalse(state['eligible_for_primary_results'])
        report = read(Path(state['report']) / 'data/review.json')
        self.assertEqual(report['scientific_admission'], 'provisional')
        self.assertFalse(report['eligible_for_primary_results'])

    def test_unsafe_session_queues_diagnostics_without_accepting_cleanup(self):
        root = self.submit()
        campaignctl.tick(self.queue)
        state = read(root / 'state.json')
        reservation = dict(id='unsafe_case', host=socket.gethostname(), token='fixture-only',
                           deadline=time.time() + 300, cleanup_seconds=30)
        save(self.queue / 'reservations/unsafe_case/reservation.json', reservation)
        task = campaign_worker.next_task(self.queue, reservation)
        claim = read(task / 'claim.json')
        marker = Path(str(self.base / 'board.lock') + '.bench-unsafe.json')
        save(marker, {'attempt': claim['attempt']})
        save(task / 'result.json', dict(status='failed', safe=False, attempt=claim['attempt'], error='cleanup unproven'))
        campaignctl.session_tick(self.queue, root, state)
        self.assertEqual(state['phase'], 'repair_pending')
        self.assertTrue(state['recovery_required'])
        self.assertEqual(read(Path(state['recovery_task']) / 'plan.json')['kind'], 'inspect')
        self.assertTrue(marker.exists())
        self.assertFalse(read(task / 'result.json')['safe'])

    def test_source_and_science_contracts_are_sealed(self):
        root = self.submit()
        state, revision, spec = campaignctl.verified(root)
        (revision / 'bundle/adapter/adapter.py').write_text('changed')
        with self.assertRaisesRegex(ValueError, 'source revision changed'):
            campaignctl.verified(root)
        original = campaignctl.contract(self.bundle, self.spec)
        self.benchmark['protocol']['repetitions'] += 1
        (self.bundle / 'bench.yaml').write_text(yaml.safe_dump(self.benchmark))
        self.assertNotEqual(original, campaignctl.contract(self.bundle, self.spec))

    def test_duration_limit(self):
        self.assertEqual(campaign_worker.duration('5h'), 18000)
        self.assertEqual(campaign_worker.duration('90m'), 5400)
        for invalid in ['6h', '0h', '-1h', '1d']:
            with self.assertRaises(ValueError):
                campaign_worker.duration(invalid)

    def test_expiring_booking_with_pending_work_requests_action(self):
        self.submit()
        local = self.base / 'ending_booking'
        local.mkdir()
        (local / 'STOP').touch()
        shared = self.queue / 'reservations/ending'
        shared.mkdir()
        save(local / 'reservation.json', dict(id='ending', shared=str(shared),
             deadline=time.time() + 10, cleanup_seconds=30))
        campaign_worker.run(self.queue, local)
        notices = [read(path) for path in (self.queue / 'notifications').glob('*.json')]
        notice = next(item for item in notices if item['key'] == 'ending:stop')
        self.assertTrue(notice['action_required'])
        self.assertIn('ACTION REQUIRED:', notice['message'])
        self.assertIn('Book another slot', notice['message'])

    def test_priority_and_duplicate_submission(self):
        first = self.submit()
        with self.assertRaisesRegex(ValueError, 'active experiment'):
            self.submit()
        self.spec['name'] = 'higher_priority'
        self.spec['priority'] = 20
        second = self.submit()
        campaignctl.tick(self.queue)
        reservation = dict(id='priority', deadline=time.time() + 300, cleanup_seconds=30)
        task = campaign_worker.next_task(self.queue, reservation)
        self.assertTrue(task.is_relative_to(second))

    def test_external_owner_must_finish_and_hashes_must_match(self):
        owner = self.base / 'owner'
        owner.mkdir()
        image = self.base / 'image.bit'
        image.write_bytes(b'valid-image')
        from campaign_common import sha
        manifest = owner / 'artifact_manifest.json'
        save(manifest, {'candidate': {'verification': {'status': 'passed'},
             'files': {'build/bitstreams/cyt_top.bit': {'path': str(image), 'sha256': sha(image)}}}})
        selection = [dict(owner=str(owner), manifest=str(manifest), job='candidate')]
        save(owner / 'monitor_state.json', {'jobs': {'candidate': {'phase': 'build'}}})
        self.assertIsNone(campaignctl.accepted_selection(selection))
        save(owner / 'monitor_state.json', {'jobs': {'candidate': {'phase': 'passed'}}})
        self.assertIsNotNone(campaignctl.accepted_selection(selection))
        image.write_bytes(b'corrupt')
        with self.assertRaisesRegex(ValueError, 'artifact changed'):
            campaignctl.accepted_selection(selection)

    def test_repair_creates_revision_and_rejects_scientific_change(self):
        root = self.submit()
        state, revision, spec = campaignctl.verified(root)
        state.update(phase='repair_pending', failed_candidate='candidate')
        directory = revision / 'repair'
        directory.mkdir()
        import shutil
        shutil.copytree(revision / 'bundle', directory / 'candidate')
        path = directory / 'candidate/adapter/adapter.py'
        path.write_text(path.read_text() + '\n# Tested correction in owned source.\n')
        save(directory / 'decision.json', dict(action='retry', explanation='test', evidence=[]))
        campaignctl.agent_tick(self.queue, root, state, revision, spec)
        self.assertEqual(state['revision'], 1)
        self.assertEqual(state['phase'], 'building')
        self.assertTrue((root / 'revisions/001/ancestry.json').exists())
        self.assertTrue((revision / 'bundle/adapter/adapter.py').exists())

    def test_exhausted_budget_does_not_launch_agent(self):
        root = self.submit()
        state, revision, spec = campaignctl.verified(root)
        state.update(phase='repair_pending', failed_candidate='candidate',
                     repairs_by_candidate={'candidate': 3})
        with patch('campaignctl.spawn_record', side_effect=AssertionError('Unexpected launch')):
            campaignctl.agent_tick(self.queue, root, state, revision, spec)
        self.assertEqual(state['phase'], 'needs_attention')

    def test_expired_claim_never_replays(self):
        root = self.submit()
        campaignctl.tick(self.queue)
        reservation = dict(id='expired', deadline=time.time() + 300, cleanup_seconds=30)
        task = campaign_worker.next_task(self.queue, reservation)
        reservation['deadline'] = time.time() - 1
        save(self.queue / 'reservations/expired/reservation.json', reservation)
        campaignctl.tick(self.queue)
        self.assertEqual(read(root / 'state.json')['phase'], 'needs_attention')
        self.assertIsNotNone(read(task / 'claim.json'))

    def test_worker_waits_for_queue_lock_instead_of_exiting(self):
        import fcntl
        local = self.base / 'contended_worker'
        local.mkdir()
        shared = self.queue / 'reservations/contention'
        shared.mkdir()
        save(local / 'reservation.json', dict(id='contention', shared=str(shared),
             deadline=time.time() + 30, cleanup_seconds=2))
        with (self.queue / 'queue.lock').open('a') as lease:
            fcntl.flock(lease, fcntl.LOCK_EX)
            process = subprocess.Popen([sys.executable, str(HERE / 'campaign_worker.py'),
                '--queue', str(self.queue), '_run', '--local', str(local)])
            try:
                time.sleep(.5)
                self.assertIsNone(process.poll())
                fcntl.flock(lease, fcntl.LOCK_UN)
                deadline = time.monotonic() + 5
                while not (shared / 'status.json').exists() and time.monotonic() < deadline:
                    time.sleep(.1)
                self.assertEqual(read(shared / 'status.json')['status'], 'waiting')
                (local / 'STOP').touch()
                self.assertEqual(process.wait(timeout=5), 0)
            finally:
                if process.poll() is None:
                    process.terminate()
                    process.wait(timeout=5)

    def test_build_only_submission_preserves_pinned_vendor_bytecode(self):
        hardware = self.bundle / 'hardware'
        hardware.mkdir()
        (hardware / 'gate.py').write_text('print("gate")\n')
        (hardware / 'memlib.pyc').write_bytes(b'archived vendor input')
        self.spec.pop('benchmark')
        self.spec['builds'] = [dict(id='new_build', source='hardware',
             validate=['python3', 'gate.py'], build=['true'], verify=['python3', 'gate.py'],
             artifacts=['image.bit'], invariants=['memlib.pyc'])]
        root = self.submit()
        self.assertEqual((root / 'revisions/000/bundle/hardware/memlib.pyc').read_bytes(),
                         b'archived vendor input')
        campaignctl.verified(root)

    def test_bad_preparation_does_not_stop_other_experiments(self):
        root = self.submit()
        broken = self.queue / 'preparations/broken'
        broken.mkdir()
        save(broken / 'state.json', {'phase': 'queued', 'plan_sha256': 'missing-plan'})
        campaignctl.preparation_tick(self.queue)
        self.assertEqual(read(broken / 'state.json')['phase'], 'needs_attention')
        campaignctl.tick(self.queue)
        self.assertEqual(read(root / 'state.json')['phase'], 'ready')

    def test_blocked_preparation_gets_bounded_contextual_followup(self):
        plan = self.base / 'approved_plan.md'
        plan.write_text('No new FPGA builds. Resolve the missing validation.')
        original = campaignctl.enqueue_preparation(self.queue, plan)
        save(original / 'agent/decision.json', {'status': 'blocked', 'explanation': 'Missing diagnostic'})
        state = read(original / 'state.json')
        state['phase'] = 'needs_attention'
        state['error'] = 'Missing diagnostic'
        with patch('campaignctl.launch_alive', return_value=False):
            self.assertTrue(campaignctl.preparation_followup(self.queue, original, state))
        child = Path(state['superseded_by'])
        self.assertEqual(state['phase'], 'followup_queued')
        self.assertEqual(read(child / 'request.json')['autonomous_followups_remaining'], 1)
        self.assertIn('No new FPGA builds', (child / 'PLAN.md').read_text())
        self.assertTrue((original / 'agent/decision.json').exists())
        count = len(list((self.queue / 'preparations').iterdir()))
        with patch('campaignctl.launch_alive', return_value=False):
            self.assertTrue(campaignctl.preparation_followup(self.queue, original, state))
        self.assertEqual(len(list((self.queue / 'preparations').iterdir())), count)
        notices = [read(path) for path in (self.queue / 'notifications').glob('*.json')]
        self.assertFalse(any(item['action_required'] for item in notices))

    def test_preparation_followup_never_overrides_exhaustion_or_integrity(self):
        plan = self.base / 'approved_plan.md'
        plan.write_text('Preserve model and clocks.')
        root = campaignctl.enqueue_preparation(self.queue, plan)
        state = read(root / 'state.json')
        save(root / 'request.json', {'autonomous_followups_remaining': 0})
        self.assertFalse(campaignctl.preparation_followup(self.queue, root, state))
        save(root / 'request.json', {'autonomous_followups_remaining': 2})
        (root / 'PLAN.md').write_text('Changed scope')
        with patch('campaignctl.launch_alive', return_value=False):
            self.assertFalse(campaignctl.preparation_followup(self.queue, root, state))
        self.assertEqual(len(list((self.queue / 'preparations').iterdir())), 1)

    def test_interrupted_followup_intent_is_not_replayed(self):
        plan = self.base / 'approved_plan.md'
        plan.write_text('Preserve model and clocks.')
        root = campaignctl.enqueue_preparation(self.queue, plan)
        save(root / 'followup.json', {'root': str(self.queue / 'preparations/missing')})
        with patch('campaignctl.launch_alive', return_value=False):
            with self.assertRaisesRegex(RuntimeError, 'launch was interrupted'):
                campaignctl.preparation_followup(self.queue, root, read(root / 'state.json'))

    def test_phone_start_is_detached_and_does_not_extend_deadline(self):
        base = self.base / 'local_worker'
        with patch('campaign_worker.local_base', return_value=base):
            local = campaign_worker.start(self.queue, 3)
            first = read(local / 'reservation.json')
            # Wait for the watchdog to hold its host lease and launch the worker.
            time.sleep(0.2)
            second = campaign_worker.start(self.queue, 18000)
            self.assertEqual(local, second)
            self.assertEqual(read(local / 'reservation.json')['deadline'], first['deadline'])
            (local / 'STOP').touch()
            end = time.monotonic() + 8
            while not (local / 'terminal.json').exists() and time.monotonic() < end:
                time.sleep(0.1)
            self.assertTrue((local / 'terminal.json').exists())

    def test_watchdog_kills_owned_detached_children_not_unrelated(self):
        local = self.base / 'watchdog'
        local.mkdir()
        token = 'test-' + self.base.name
        code = ('import subprocess,sys,time,signal; '
                'signal.signal(signal.SIGTERM, signal.SIG_IGN); '
                'subprocess.Popen([sys.executable,"-c",'
                '"import signal,time; signal.signal(signal.SIGTERM,signal.SIG_IGN); time.sleep(60)"],'
                'start_new_session=True); time.sleep(60)')
        save(local / 'reservation.json', dict(token=token, deadline=time.time() + 3,
             monotonic_deadline=time.monotonic() + 3, cleanup_seconds=1,
             command=[sys.executable, '-c', code]))
        unrelated = subprocess.Popen([sys.executable, '-c', 'import time;time.sleep(30)'])
        try:
            process = subprocess.Popen([sys.executable, str(HERE / 'campaign_watchdog.py'), str(local)])
            self.assertEqual(process.wait(timeout=10), 0)
            self.assertIsNone(unrelated.poll())
            self.assertEqual(read(local / 'terminal.json')['status'], 'deadline')
            for _ in range(30):
                if not campaign_watchdog.owned(token, {}):
                    break
                time.sleep(0.1)
            self.assertEqual(campaign_watchdog.owned(token, {}), {})
        finally:
            unrelated.terminate()
            unrelated.wait(timeout=5)

    def test_renew_replaces_real_idle_watchdog_without_touching_other_processes(self):
        base = self.base / 'renew_worker'
        workers = []
        unrelated = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])
        try:
            with patch('campaign_worker.local_base', return_value=base):
                old = campaign_worker.start(self.queue, 1800)
                workers.append(old)
                old_spec = read(old / 'reservation.json')
                deadline = time.monotonic() + 8
                while not (old / 'heartbeat.json').exists() and time.monotonic() < deadline:
                    time.sleep(0.1)
                self.assertTrue((old / 'heartbeat.json').exists())

                new = campaign_worker.renew(self.queue, 3600)
                workers.append(new)
                self.assertNotEqual(old, new)
                self.assertFalse(read(old / 'terminal.json')['forced'])
                self.assertEqual(campaign_watchdog.owned(old_spec['token'], {}), {})
                self.assertEqual(read(old / 'reservation.json'), old_spec)
                new_spec = read(new / 'reservation.json')
                self.assertEqual(new_spec['renews_reservation'], old_spec['id'])
                self.assertGreater(new_spec['deadline'], old_spec['deadline'])
                self.assertIsNone(unrelated.poll())

                # Ordinary start must still reuse the live replacement.
                self.assertEqual(campaign_worker.start(self.queue, 18000), new)
                self.assertEqual(read(new / 'reservation.json'), new_spec)
        finally:
            for local in workers:
                (local / 'STOP').touch(exist_ok=True)
            for local in workers:
                deadline = time.monotonic() + 8
                while not (local / 'terminal.json').exists() and time.monotonic() < deadline:
                    time.sleep(0.1)
                self.assertTrue((local / 'terminal.json').exists())
            unrelated.terminate()
            unrelated.wait(timeout=5)


if __name__ == '__main__':
    unittest.main()
