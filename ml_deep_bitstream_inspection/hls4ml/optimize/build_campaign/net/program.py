#!/usr/bin/env python3
"""Program only the leased U55C device2 and reject misleading helper success."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess


def run(args):
    root = args.root.resolve()
    target = json.loads((root / 'board_target.json').read_text())
    assert os.uname().nodename == target['hostname']
    image = json.loads((root / 'images.json').read_text())[args.image]
    assert hashlib.sha256(Path(image['image']).read_bytes()).hexdigest() == image['sha256']
    environment = dict(os.environ)
    environment.pop('LD_LIBRARY_PATH', None)
    environment['PATH'] = '/tools/Xilinx/Vivado/2024.2/bin:' + environment['PATH']
    environment['TERM'] = 'xterm'
    if Path('/sys/module/coyote_driver').exists():
        subprocess.run(['sudo', '-n', '/sbin/rmmod', 'coyote_driver'], check=True)
    result = subprocess.run(
        ['/opt/hdev/cli/hdev', 'program', 'vivado', '-b', image['image'], '-d', '2'],
        env=environment, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
    )
    print(result.stdout, flush=True)
    (root / 'logs' / (args.image + '_program_output.log')).write_text(result.stdout)
    assert result.returncode == 0
    assert 'ERROR:' not in result.stdout
    assert 'program_hw_devices: Time' in result.stdout
    assert target['serial'] in result.stdout
    # IP/MAC are explicitly device2 QSFP0; the historical helper used device1.
    module = Path(args.driver).resolve()
    subprocess.run(
        ['sudo', '-n', '/sbin/insmod', str(module),
         'ip_addr=0AFD4A72', 'mac_addr=000A350F5218'], check=True,
    )
    device = Path('/sys/bus/pci/devices') / target['bdf']
    assert (device / 'vendor').read_text().strip() == '0x10ee'
    assert (device / 'device').read_text().strip() == '0x903f'
    assert (device / 'driver').resolve().name == 'coyote_driver'
    nodes = []
    for entry in Path('/sys/class').glob('fpga*/*'):
        if (entry / 'device').exists():
            nodes.append(str(entry))
    installed = dict(image, bdf=target['bdf'], serial=target['serial'],
                     driver_sha256=hashlib.sha256(module.read_bytes()).hexdigest(),
                     driver=str(module), sysfs_candidates=nodes)
    (root / 'installed_image.json').write_text(json.dumps(installed, indent=2) + '\n')
    print(json.dumps(installed), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--image', required=True)
    parser.add_argument('--driver', required=True)
    run(parser.parse_args())
