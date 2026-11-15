"""NET ABI5 adapter. Existing native gates remain independent of normalization.

The first physical execution is admission, never performance collection.
Historical sources and measured runs are not modified by this adapter.
"""

import importlib.util
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys

HERE = Path(__file__).resolve().parent


def read(path):
    return json.loads(Path(path).read_text())


def write(path, value):
    Path(path).write_text(json.dumps(value, indent=2) + '\n')


def terminal_command(command):
    # Site sudo policy requires a controlling terminal even for NOPASSWD
    # commands. script supplies one while preserving the watchdog environment.
    # --return propagates failures from the programming helper to the guardian.
    return ['/usr/bin/script', '--quiet', '--return', '--command',
            shlex.join(command), '/dev/null']


def environment(settings):
    return dict(os.environ, PYTHONPATH=settings['transport_directory'],
                LD_LIBRARY_PATH=settings['transport_directory'] + '/coyote:/opt/rocm/lib',
                HIP_VISIBLE_DEVICES='0', TF_CPP_MIN_LOG_LEVEL='2',
                OMP_NUM_THREADS='1', OPENBLAS_NUM_THREADS='1',
                TF_NUM_INTRAOP_THREADS='1', TF_NUM_INTEROP_THREADS='1',
                COYOTE_R06_REFERENCE=settings['r06_reference'])


def native(request, mode, manifest, window, suffix):
    settings = request['variant']['settings']
    directory = Path(request['attempt_dir']) / suffix
    command = [settings['python'], str(HERE / 'native/benchmark.py'), '--output', str(directory),
               '--variant', str(settings['variant']), '--session', 'A' if request['round'] == 1 else 'B',
               '--mode', mode, '--manifest', str(manifest), '--window', str(window),
               '--device', str(settings['device_index']),
               '--repeat', str(20 if mode == 'admission' else request['protocol']['repetitions']),
               '--warmup', str(0 if mode == 'admission' else request['protocol']['warmups'])]
    with (Path(request['attempt_dir']) / (suffix + '.log')).open('w') as log:
        # Native failure handling retains mappings while busy. The reservation's
        # independent watchdog bounds this foreground process and its descendants.
        completed = subprocess.run(command, env=environment(settings), stdout=log, stderr=subprocess.STDOUT)
    if completed.returncode:
        raise RuntimeError(f'Native {suffix} failed; retain evidence and inspect drain: {directory}')
    status = read(directory / 'status.json')
    if status.get('status') != 'passed':
        raise RuntimeError('Native collector did not accept its results')
    return directory


def normalize(directory, request):
    sys.path.insert(0, str(HERE / 'native'))
    from analyze import calibrations, derive, rows
    models, _ = calibrations(directory)
    inputs = {item['id']: item for item in request['inputs']}
    result = []
    for row in rows(directory / 'trials.jsonl'):
        mapped, fit = models[row['case_id'], row['block']]
        values = derive(row, mapped, fit)
        metrics = {key: values.get(key) for key in request['metrics']}
        result.append(dict(trial_id=f'{request["round"]}_{request["variant"]["id"]}_{row["trial"]}',
                           variant=request['variant']['id'], input=row['case_id'],
                           input_sha256=inputs[row['case_id']]['sha256'], round=request['round'],
                           attempt=request['attempt'], warmup=row['warmup'], valid=True,
                           captured_wall_time_ns=row['captured_wall_time_ns'], metrics=metrics,
                           raw=row, calibration=fit))
    return result


def preflight(request):
    target = request['environment']['device']
    for key, vendor in [('bdf', '0x10ee'), ('gpu_bdf', '0x1002')]:
        device = Path('/sys/bus/pci/devices') / target[key]
        if (device / 'vendor').read_text().strip() != vendor:
            raise RuntimeError('Unexpected PCIe device: ' + key)
    nic = Path('/sys/class/net') / target['nic']
    if (nic / 'device').resolve().name != target['nic_bdf']:
        raise RuntimeError('Unexpected NIC identity')
    if (nic / 'operstate').read_text().strip() != 'up':
        raise RuntimeError('NET benchmark requires the configured NIC link up')
    settings = request['variant']['settings']
    if settings['variant'] not in (12, 13) or settings['clock_hz'] != 200000000:
        raise RuntimeError('Adapter supports only qualified NET ABI5 OPT12/13 at 200 MHz')
    if any(item['bytes'] % 4 for item in request['inputs']):
        raise RuntimeError('Odd-length native RoCE remains unqualified')
    # Serial is checked against the actual programming helper output in setup.
    return dict(status='passed', device_identity=target,
                checks=['FPGA/GPU PCIe identity', 'NIC PCIe identity and link', 'qualified lengths'],
                serial_verification='required during setup')


def setup(request):
    attempt = Path(request['attempt_dir'])
    root = attempt / 'programming'
    root.mkdir()
    (root / 'logs').mkdir()
    image = request['variant']['image']
    target = request['environment']['device']
    write(root / 'board_target.json', dict(target, hostname=os.uname().nodename))
    write(root / 'images.json', dict(selected=dict(image=image['path'], sha256=image['sha256'])))
    settings = request['variant']['settings']
    command = [settings['python'], str(HERE / 'native/program.py'), '--root', str(root),
               '--image', 'selected', '--driver', settings['driver']]
    with (root / 'helper.log').open('w') as log:
        subprocess.run(terminal_command(command), check=True, stdout=log, stderr=subprocess.STDOUT,
                       env=environment(settings))
    return dict(status='passed', installed=read(root / 'installed_image.json'))


def cleanup(request):
    attempt = Path(request['attempt_dir'])
    collectors = list(attempt.glob('native_*/status.json'))
    if not collectors:
        # Setup failure can leave hardware state uncertain. Do not guess that
        # no recorded collector means the device is safe after programming.
        if (attempt / 'programming').exists():
            raise RuntimeError('Programming occurred without verified native drain; explicit recovery required')
        return dict(status='passed', safe=True, reason='No programming or DMA started')
    for path in collectors:
        status = read(path)
        if status.get('status') == 'passed':
            continue
        registers = status.get('registers', {})
        drained = (registers.get('csr_0') == 10 and
                   registers.get('csr_50') == registers.get('csr_51') == registers.get('csr_55') and
                   registers.get('csr_53') == registers.get('csr_54'))
        if not drained or status.get('status') == 'failed_holding_mappings':
            raise RuntimeError('Cannot establish safe full drain: ' + str(path))
    return dict(status='passed', safe=True, checks=['Native full-drain evidence; foreground collectors exited'])


def run(request):
    stage = request['stage']
    settings = request['variant']['settings']
    if stage == 'preflight':
        return preflight(request)
    if stage == 'setup':
        return setup(request)
    if stage == 'admit':
        for window in (1, 4):
            native(request, 'admission', Path(settings['admission_manifest']), window,
                   f'native_admit_w{window}')
        return dict(status='passed', checks=['Changing input GPU bytes and HBM readback',
                    'Numerical parity', 'Stale mailbox and delayed publication',
                    'Request accounting and full drain', 'Windows 1 and 4'])
    if stage == 'collect':
        manifest = Path(request['attempt_dir']) / 'measured.tsv'
        lines = []
        for item in request['inputs']:
            lines.append('\t'.join(map(str, [item['id'], item['group'], item['path'], item['bytes'],
                                             item['sha256'], item['quantized_bits']])))
        manifest.write_text('\n'.join(lines) + '\n')
        directory = native(request, 'main', manifest, 4, 'native_collect')
        rows = normalize(directory, request)
        output = Path(request['output']).parent / 'trials.jsonl'
        output.write_text(''.join(json.dumps(row) + '\n' for row in rows))
        return dict(status='passed', trials=len(rows))
    if stage == 'validate':
        rows = normalize(Path(request['attempt_dir']) / 'native_collect', request)
        if len(rows) != len(request['inputs']) * (request['protocol']['warmups'] + request['protocol']['repetitions']):
            raise RuntimeError('Native trial count mismatch')
        return dict(status='passed', checks=['Native counters and calibrated timestamp bounds', 'Exact trial counts'])
    if stage == 'cleanup':
        return cleanup(request)
    raise ValueError('Unknown stage: ' + stage)


if __name__ == '__main__':
    request = read(sys.argv[1])
    write(request['output'], run(request))
