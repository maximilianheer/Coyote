#!/usr/bin/env python3
"""Expose the reader repair gates to buildctl without nested supervisors."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_science(root):
    science = json.loads((root / 'scientific_invariants.json').read_text())
    assert sha(root / 'config.json') == science['config_sha256']
    pin = json.loads((root / 'model_clock_pin.json').read_text())
    for name, expected in science['pin_values'].items():
        assert pin[name] == expected, name
    for section, expected in science['pin_sections'].items():
        actual = dict(pin[section])
        actual.pop('hw/src/hdl/reader_window.sv', None)
        assert actual == expected, section
    assert sha(Path(pin['weights'])) == pin['weights_sha256']
    assert sha(Path(pin['cpu_reference_library']['path'])) == pin['cpu_reference_library']['sha256']
    for name, digest in science['source_hashes'].items():
        if name not in science['editable_sources']:
            assert sha(root / name) == digest, name
    return science


def command(arguments, root, log):
    with (root / log).open('w') as output:
        subprocess.run(arguments, cwd=root, stdout=output,
                       stderr=subprocess.STDOUT, check=True)


def validate(root):
    science = check_science(root)
    origin = json.loads((root / 'orchestrator_origin.json').read_text())
    old = origin['prepared_root'].encode()
    # Source-only inputs stay small. Copy the immutable prepared cache into
    # this attempt's owned workdir; never modify or execute the old campaign.
    if not (root / 'build').exists():
        shutil.copytree(Path(origin['prepared_root']) / 'build', root / 'build')
    for name, digest in science['cache_checkpoints'].items():
        assert sha(root / name) == digest, name
    repair = json.loads((root / 'repair_identity.json').read_text())
    assert sha(Path(repair['ancestor']) / 'build/checkpoints/shell_routed.dcp') == repair['seed_sha256']
    for path in (root / 'build').rglob('*'):
        if path.is_file() and path.suffix in ['.tcl', '.xpr', '.xci', '.bd', '.xml',
                                               '.json', '.sh', '.prj', '.txt', '.dep']:
            data = path.read_bytes()
            if b'\0' not in data and old in data:
                path.write_bytes(data.replace(old, str(root).encode()))
    probe = root / 'recovery_project_probe.tcl'
    probe.write_text(probe.read_text().replace(origin['prepared_root'], str(root)))
    source = root / 'hw/src/hdl/reader_window.sv'
    for path in (root / 'build').glob('**/reader_window.sv'):
        path.write_bytes(source.read_bytes())
    pin_path = root / 'model_clock_pin.json'
    pin = json.loads(pin_path.read_text())
    pin['integration_helpers']['hw/src/hdl/reader_window.sv'] = sha(source)
    pin_path.write_text(json.dumps(pin, indent=2) + '\n')
    source_path = root / 'source_hashes.json'
    source_path.write_text(json.dumps({name: sha(root / name)
                                      for name in science['source_hashes']}, indent=2) + '\n')
    physical = root / 'repair_timing.tcl'
    if physical.exists():
        assert not re.search(r'\b(set_false_path|set_multicycle_path|set_clock_groups|set_max_delay|set_min_delay|create_clock|create_generated_clock)\b', physical.read_text())
    command([sys.executable, str(root / 'tooling/validate.py'), str(root)],
            root, 'validate.log')
    command(['/tools/Xilinx/Vivado/2024.2/bin/vivado', '-mode', 'batch', '-source',
             str(probe), '-notrace'], root, 'project_probe.log')
    assert 'RECOVERY_PROJECT_VALIDATION_PASSED' in (root / 'project_probe.log').read_text()
    assert json.loads((root / 'validation.json').read_text())['status'] == 'passed'
    check_science(root)
    (root / 'orchestrator_validation.json').write_text(json.dumps({
        'status': 'passed', 'source_manifest_sha256': sha(source_path),
        'validation_sha256': sha(root / 'validation.json'),
        'project_probe_sha256': sha(root / 'project_probe.log'),
        'clocks_mhz': {'application': 250, 'hbm': 450},
    }, indent=2) + '\n')


def build(root):
    check_science(root)
    subprocess.run([sys.executable, str(root / 'tooling/readers_recovery_worker.py'),
                    '--run', str(root), '--validated'], cwd=root, check=True)
    result = json.loads((root / 'status.json').read_text())
    if result['status'] != 'passed':
        raise RuntimeError(result.get('error', 'Reader build did not pass'))


def verify(root):
    check_science(root)
    command([sys.executable, str(root / 'tooling/verify.py'), str(root)],
            root, 'orchestrator_verify.log')
    assert json.loads((root / 'verification.json').read_text())['status'] == 'passed'
    for name, digest in json.loads((root / 'artifacts.json').read_text())['files'].items():
        assert sha(root / name) == digest, name


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('stage', choices=['validate', 'build', 'verify'])
    args = parser.parse_args()
    {'validate': validate, 'build': build, 'verify': verify}[args.stage](Path.cwd())
