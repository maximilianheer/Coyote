#!/usr/bin/env python3
"""Resume unaffected stages in an isolated queue after the GPU driver failure."""
import argparse
import json
import os
from pathlib import Path
import shlex
import shutil
import time

from schedule import PYTHON, REPO, net, notify, program, reader, save, wait


def programming_stage(root, queue, image, name):
    stage = program(root, image, name)
    evidence = queue / name
    evidence.mkdir(exist_ok=False)
    (evidence / 'logs').mkdir()
    for filename in ['board_target.json', 'images.json']:
        shutil.copy2(root / filename, evidence / filename)
    arguments = shlex.split(stage['argv'][4])
    arguments[arguments.index('--root') + 1] = str(evidence)
    stage['argv'][4] = shlex.join(arguments)
    return stage


def run(root, queue):
    assert Path('/proc/sys/kernel/random/boot_id').read_text().strip() != json.loads(
        (root / 'reboot_state.json').read_text()
    )['boot_id']
    state = dict(status='running', pid=os.getpid(), started_at=time.time(),
                 parent=str(root), rejected='OPT13 GPU byte-integrity admission')
    stages = [programming_stage(root, queue, 'OPT_12', 'program_opt12_B'),
              net(root, 12, 'B', 'admission', 'opt12_B_admission_01'),
              net(root, 12, 'B', 'main', 'opt12_B_main_01')]
    for session, settings in [('A', [32, 64, 128]), ('B', [128, 64, 32])]:
        stages.append(programming_stage(root, queue, 'OPT_16', f'program_opt16_{session}'))
        for setting in settings:
            stages.append(reader(root, setting, session, 'admission'))
            stages.append(reader(root, setting, session, 'main'))
    stages.append(programming_stage(root, queue, 'OPT_12', 'restore_opt12'))
    stages.append(net(root, 12, 'B', 'admission', 'restore_opt12_smoke', smoke=True))
    for analyzer in ['analyze', 'analyze_opt16']:
        stages.append(dict(stage=analyzer, argv=[str(PYTHON),
                           str(REPO / f'hls4ml/optimize/build_campaign/net/{analyzer}.py'),
                           str(root)], timeout=300))
    save(queue / 'schedule.json', stages)
    try:
        for index, stage in enumerate(stages, start=1):
            name = f'{index:03d}_' + stage['stage']
            state['stage'] = stage['stage']
            save(queue / 'schedule_status.json', state)
            save(queue / 'commands' / (name + '.json'), stage)
            wait(queue, name, state)
            if stage.get('output_status'):
                assert json.loads(Path(stage['output_status']).read_text())['status'] == 'passed'
            notify(queue, name, 'Post-reboot benchmark gate completed: ' + stage['stage'])
        state.update(status='completed_unaffected_stages', completed_at=time.time())
        save(queue / 'commands/099_finish.json', dict(finish=True))
        notify(queue, 'final', 'OPT12 and OPT16 benchmark rounds completed; board restored to OPT12. OPT13 remains rejected by GPU byte-integrity admission. NET odd-length qualification remains.')
    except BaseException as error:
        state.update(status='needs_attention', error=repr(error), failed_at=time.time())
        notify(queue, 'failure_' + state['stage'], 'Post-reboot benchmarks stopped at ' + state['stage'] + '; later stages remain unstarted.')
        raise
    finally:
        save(queue / 'schedule_status.json', state)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('root', type=Path)
    parser.add_argument('queue', type=Path)
    arguments = parser.parse_args()
    run(arguments.root.resolve(), arguments.queue.resolve())
