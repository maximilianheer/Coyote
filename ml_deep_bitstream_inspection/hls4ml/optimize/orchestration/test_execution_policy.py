"""Iterative execution keeps correctness gates while removing redundant suites."""

import ast
import importlib.util
from pathlib import Path
import shutil
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch
import yaml

from execution_policy import policy, smoke_inputs
from net_iterative_policy import install
import campaignctl
import campaign_policy
from campaign_common import read, save, sha


class PolicyTests(unittest.TestCase):
    def test_smoke_selects_small_large_and_boundary(self):
        items = [dict(id=str(n), bytes=n) for n in [1, 64, 4194303, 4194304, 8000000]]
        self.assertEqual([item['bytes'] for item in smoke_inputs(items)], [1, 8000000, 4194303, 4194304])
        self.assertEqual(smoke_inputs(items[:1]), items[:1])

    def test_unknown_policy_rejected(self):
        with self.assertRaises(ValueError):
            policy('unchecked')

    def test_policy_revision_preserves_history_budget_and_quarantine(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            queue = base / 'queue'
            campaignctl.initialize(queue, simulation=True)
            bundle = base / 'bundle'
            bundle.mkdir()
            definition = bundle / 'campaign.yaml'
            definition.write_text(yaml.safe_dump(dict(schema=1, name='policy_fixture',
                execution_policy='strict', repair={'max_revisions': 20, 'used_revisions': 5})))
            root = campaignctl.submit(queue, definition)
            state = read(root / 'state.json')
            state.update(phase='ready', recovery_required=True, evidence=str(root / 'tasks/old'),
                         repairs_by_candidate={'OPT17': 5})
            save(root / 'state.json', state)
            save(root / 'tasks/old/claim.json', {'attempt': 'old_failed_attempt'})
            save(root / 'tasks/old/result.json', {'status': 'failed', 'safe': False})
            before = sha(root / 'seal.json')
            with patch.object(campaign_policy, 'install'):
                revision = campaign_policy.migrate(queue, root)
            updated, selected, spec = campaignctl.verified(root)
            self.assertEqual(selected, revision)
            self.assertEqual(spec['execution_policy'], 'iterative')
            self.assertEqual(updated['used_revisions'], 5)
            self.assertEqual(updated['max_revisions'], 20)
            self.assertTrue(updated['recovery_required'])
            self.assertEqual(updated['evidence'], state['evidence'])
            self.assertEqual(sha(root / 'seal.json'), before)
            self.assertEqual(campaign_policy.migrate(queue, root), revision)
            (revision / 'engine/campaignctl.py').write_text('tampered')
            with self.assertRaisesRegex(ValueError, 'policy revision changed'):
                campaignctl.verified(root)

    def test_policy_migration_refuses_running_task(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            queue = base / 'queue'
            campaignctl.initialize(queue, simulation=True)
            bundle = base / 'bundle'
            bundle.mkdir()
            definition = bundle / 'campaign.yaml'
            definition.write_text(yaml.safe_dump(dict(schema=1, name='running', execution_policy='strict')))
            root = campaignctl.submit(queue, definition)
            state = read(root / 'state.json')
            state['phase'] = 'ready'
            save(root / 'state.json', state)
            save(root / 'tasks/current/claim.json', {'attempt': 'active'})
            with self.assertRaisesRegex(RuntimeError, 'still in flight'):
                campaign_policy.migrate(queue, root)

    def test_current_adapter_overlay_and_smoke_order(self):
        repository = Path(__file__).resolve().parents[3]
        bundle = repository / ('hls4ml/optimize/runs/experiment_queue/experiments/'
                 '2026-11-10_130442_OPT12_OPT17_NET_PROVISIONAL_20261110_a10069/revisions/004/bundle')
        if not bundle.exists():
            self.skipTest('Historical local adapter fixture is unavailable')
        with tempfile.TemporaryDirectory() as directory:
            copied = Path(directory)
            for relative in ['adapter/opt17/adapter.py', 'adapter/opt17/provisional.py',
                             'adapter/opt17/repeated.py', 'adapter/opt12/adapter.py']:
                target = copied / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(bundle / relative, target)
            install(copied)
            for path in copied.rglob('*.py'):
                ast.parse(path.read_text())
            protocol = types.ModuleType('protocol')
            protocol.require = lambda condition, text: None if condition else (_ for _ in ()).throw(ValueError(text))
            protocol.payload_drain = Mock()
            protocol.save = Mock()
            repeated = types.ModuleType('repeated')
            repeated.schedule = Mock()
            adapter = types.ModuleType('adapter')
            adapter.integrated_gate = Mock()
            adapter.worker = Mock()
            adapter.annotate = lambda value: value
            with patch.dict(sys.modules, protocol=protocol, repeated=repeated, adapter=adapter):
                location = importlib.util.spec_from_file_location('policy_test_provisional', copied / 'adapter/opt17/provisional.py')
                module = importlib.util.module_from_spec(location)
                location.loader.exec_module(module)
                request = dict(stage='admit', attempt_dir=directory, execution_policy='iterative')
                result = module.run(request, Path(directory) / 'request.json')
                self.assertEqual(result['status'], 'passed')
                self.assertEqual(adapter.worker.call_count, 2)
                self.assertFalse(adapter.worker.call_args_list[0].kwargs['trace'])
                self.assertEqual(adapter.worker.call_args_list[0].args[2], 'qualify')
                self.assertEqual(adapter.worker.call_args_list[1].args[2], 'reset')
                adapter.worker.reset_mock()
                adapter.worker.side_effect = RuntimeError('Wrong verdict')
                with self.assertRaisesRegex(RuntimeError, 'Wrong verdict'):
                    module.run(request, Path(directory) / 'request.json')
                self.assertEqual(adapter.worker.call_count, 1)
                adapter.worker.reset_mock(side_effect=True)
                module.normalized = Mock(return_value=[])
                request['stage'] = 'validate'
                module.run(request, Path(directory) / 'request.json')
                adapter.worker.assert_not_called()


if __name__ == '__main__':
    unittest.main()
