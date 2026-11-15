#!/usr/bin/env python3
"""Queue benchmark stages under the existing exclusive board-lease controller."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import time
import subprocess

REPO = Path(__file__).resolve().parents[4]
PYTHON = REPO / 'hls4ml/optimize/runs/gpu_fp32_20261018/venv/bin/python'


def save(path, value):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(value, indent=2) + '\n')
    temporary.replace(path)


def notify(root, identifier, message):
    directory = root / 'notifications'
    directory.mkdir(exist_ok=True)
    path = directory / (identifier + '.json')
    if not path.exists():
        save(path, dict(message=message, delivered=False, tries=0))
    for pending in directory.glob('*.json'):
        item = json.loads(pending.read_text())
        if item['delivered']:
            continue
        result = subprocess.run(['curl', '-fsS', '--max-time', '5', '--data-binary',
                                 item['message'], 'https://ntfy.sh/coyote-build-sdeheredia'],
                                capture_output=True, text=True)
        item.update(delivered=result.returncode == 0, tries=item['tries'] + 1,
                    response=result.stdout[:1000], last_try=time.time())
        save(pending, item)


def environment(root, readers=False):
    build = root / 'software' / ('readers_build' if readers else 'build')
    return dict(PYTHONPATH=str(build), LD_LIBRARY_PATH=str(build / 'coyote') + ':/opt/rocm/lib',
                HIP_VISIBLE_DEVICES='0', TF_CPP_MIN_LOG_LEVEL='2', OMP_NUM_THREADS='1',
                OPENBLAS_NUM_THREADS='1', TF_NUM_INTRAOP_THREADS='1', TF_NUM_INTEROP_THREADS='1')


def program(root, image, stage):
    command = json.loads((root / 'commands/001_program_diagnostic.json').read_text())
    command['stage'] = stage
    command['argv'][4] = command['argv'][4].replace('--image NET_DIAG_HBM', '--image ' + image)
    return command


def net(root, variant, session, mode, stage, smoke=False):
    output = root / stage
    arguments = [str(PYTHON), str(REPO / 'hls4ml/optimize/build_campaign/net/benchmark.py'),
                 '--output', str(output), '--variant', str(variant), '--session', session,
                 '--mode', mode, '--repeat', '3' if smoke else '20' if mode == 'admission' else '200',
                 '--window', '1' if smoke else '4']
    if smoke:
        arguments += ['--case', 'smoke_64']
    elif mode == 'admission':
        arguments += ['--manifest', str(root / 'admission_word_aligned.tsv')]
    else:
        arguments += ['--warmup', '20']
        if session == 'B':
            arguments += ['--reverse']
    return dict(stage=stage, argv=arguments, env=environment(root), timeout=1800,
                output_status=str(output / 'status.json'))


def reader(root, setting, session, mode):
    stage = f'opt16_{session}_WINDOW{setting}_{mode}'
    output = root / stage
    arguments = [str(PYTHON), str(REPO / 'hls4ml/optimize/build_campaign/hbm/readers_benchmark.py'),
                 '--output', str(output), '--configuration', 'WINDOW' + str(setting),
                 '--session', session, '--mode', mode, '--repeat', '20' if mode == 'admission' else '200']
    if mode == 'main':
        arguments += ['--warmup', '20']
    if session == 'B':
        arguments += ['--reverse']
    return dict(stage=stage, argv=arguments, env=environment(root, True), timeout=1800,
                output_status=str(output / 'status.json'))


def plan(root):
    stages = []
    for variant, session in [(13, 'A'), (13, 'B'), (12, 'B')]:
        stages.append(program(root, f'OPT_{variant}', f'program_opt{variant}_{session}'))
        if variant == 13 and session == 'A':
            stages.append(net(root, variant, session, 'admission', 'opt13_A_smoke_01', smoke=True))
        stages.append(net(root, variant, session, 'admission', f'opt{variant}_{session}_admission_01'))
        stages.append(net(root, variant, session, 'main', f'opt{variant}_{session}_main_01'))
    for session, settings in [('A', [32, 64, 128]), ('B', [128, 64, 32])]:
        stages.append(program(root, 'OPT_16', f'program_opt16_{session}'))
        for setting in settings:
            stages.append(reader(root, setting, session, 'admission'))
            stages.append(reader(root, setting, session, 'main'))
    stages.append(program(root, 'OPT_12', 'restore_opt12'))
    stages.append(dict(stage='analyze_net', argv=[str(PYTHON), str(REPO / 'hls4ml/optimize/build_campaign/net/analyze.py'), str(root)], timeout=300))
    stages.append(dict(stage='analyze_opt16', argv=[str(PYTHON), str(REPO / 'hls4ml/optimize/build_campaign/net/analyze_opt16.py'), str(root)], timeout=300))
    return stages


def wait(root, command_name, state):
    path = root / 'logs' / (command_name + '.result.json')
    started = time.monotonic()
    while not path.exists():
        state.update(waiting_for=command_name, heartbeat=time.time())
        save(root / 'schedule_status.json', state)
        # A failed live-DMA trial holds its mappings for supervised recovery.
        # Never let a generic process timeout release them while work is active.
        command = json.loads((root / 'commands' / (command_name + '.json')).read_text())
        output_status = command.get('output_status')
        if output_status and Path(output_status).exists():
            outcome = json.loads(Path(output_status).read_text())
            if outcome['status'].startswith('failed'):
                raise RuntimeError(f'{command_name}: {outcome}')
        time.sleep(5)
        if time.monotonic() - started > 18000:
            raise RuntimeError('Stage exceeded bounded five-hour supervision window')
    result = json.loads(path.read_text())
    if result['exit_code']:
        raise RuntimeError(f'{command_name}: exit {result["exit_code"]}')
    return result


def run(root):
    state = dict(pid=os.getpid(), status='running', started_at=time.time())
    stages = plan(root)
    save(root / 'schedule.json', stages)
    try:
        wait(root, '009_opt12_A_main', state)
        for index, stage in enumerate(stages, start=10):
            name = f'{index:03d}_' + stage['stage']
            path = root / 'commands' / (name + '.json')
            if not path.exists():
                save(path, stage)
            else:
                assert json.loads(path.read_text()) == stage
            state.update(stage=stage['stage'])
            save(root / 'schedule_status.json', state)
            wait(root, name, state)
            output_status = stage.get('output_status')
            if output_status:
                assert json.loads(Path(output_status).read_text())['status'] == 'passed'
            notify(root, name, f'NET/OPT16 benchmark gate completed: {stage["stage"]}.')
        save(root / 'commands/099_finish.json', dict(finish=True))
        state.update(status='complete_with_qualifications', completed_at=time.time())
        notify(root, 'final', 'NET and OPT16 benchmark measurements completed. NET results retain the four-byte-aligned input qualification; detailed summaries are saved.')
    except BaseException as error:
        state.update(status='needs_attention', error=repr(error), failed_at=time.time())
        notify(root, 'failure_' + state.get('stage', 'opt12_A_main'), 'NET/OPT16 benchmark needs supervised investigation; later stages remain queued.')
        raise
    finally:
        save(root / 'schedule_status.json', state)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('root', type=Path)
    run(parser.parse_args().root.resolve())
