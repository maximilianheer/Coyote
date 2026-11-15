"""Deterministic, device-free adapter and fault injector for benchctl examples."""

import hashlib
import json
from pathlib import Path
import sys
import time


def main(request_path):
    request = json.loads(request_path.read_text())
    output = Path(request['output'])
    attempt = Path(request['attempt_dir'])
    settings = request['variant']['settings']
    stage = request['stage']
    if not request['environment'].get('simulation'):
        raise ValueError('This adapter is simulation-only')
    time.sleep(settings.get('stage_delay', 0))
    if settings.get('fail_once_stage') == stage and request['attempt'] == 'attempt_01':
        raise RuntimeError('Intentional simulated first-attempt failure')
    if stage == 'cleanup' and settings.get('unsafe_once'):
        marker = attempt / 'unsafe_seen'
        if not marker.exists():
            marker.touch()
            raise RuntimeError('Intentional simulated unsafe drain')
    result = {'status': 'passed', 'stage': stage, 'simulation': True}
    if stage == 'preflight':
        for case in request['inputs']:
            data = Path(case['path']).read_bytes()
            assert hashlib.sha256(data).hexdigest() == case['sha256']
        result['device_identity'] = request['environment']['device']
    elif stage == 'admit':
        # An actual hardware adapter must implement its own numerical, ABI,
        # stale-result, transfer and reset gates. These are simulated checks.
        assert request['variant']['id']
        result['checks'] = ['input_hash', 'deterministic_reference']
    elif stage == 'collect':
        with (output.parent / 'trials.jsonl').open('x') as stream:
            for case in request['inputs']:
                counts = [(True, request['protocol']['warmups']),
                          (False, request['protocol']['repetitions'])]
                for warmup, count in counts:
                    for index in range(count):
                        latency = (1000 + case['bytes'] * 10 + index) * settings.get('scale', 1)
                        row = {
                            'trial_id': f'{attempt}:{case["id"]}:{warmup}:{index}',
                            'variant': request['variant']['id'], 'input': case['id'],
                            'input_sha256': case['sha256'], 'warmup': warmup,
                            'round': request['round'], 'attempt': request['attempt'],
                            'valid': True, 'captured_wall_time_ns': time.time_ns(),
                            'metrics': {'verdict_ns': latency},
                            'raw': {'synthetic_start_tick': 0, 'synthetic_verdict_tick': latency,
                                    'interval_unit': 'ns',
                                    'intervals': [{'label': 'Simulated compute', 'start': 0,
                                                   'end': latency}]},
                            'calibration': {'kind': 'simulated', 'ns_per_tick': 1,
                                            'uncertainty_ns': 0},
                        }
                        stream.write(json.dumps(row) + '\n')
    elif stage == 'validate':
        files = list(attempt.glob('*_collect/trials.jsonl'))
        assert len(files) == 1
        sizes = {c['id']: c['bytes'] for c in request['inputs']}
        for line in files[0].read_text().splitlines():
            row = json.loads(line)
            index = int(row['trial_id'].rsplit(':', 1)[1])
            expected = (1000 + sizes[row['input']] * 10 + index) * settings.get('scale', 1)
            assert row['metrics']['verdict_ns'] == expected
    elif stage == 'cleanup':
        result['safe'] = True
    output.write_text(json.dumps(result, indent=2) + '\n')


if __name__ == '__main__':
    main(Path(sys.argv[1]))
