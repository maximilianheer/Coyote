#!/usr/bin/env python3
"""Run the actual OPT_13 wrapper with native Coyote interface definitions."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess

TOOLS = Path('/tools/Xilinx/Vivado/2024.2/bin')


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(source, package, bench, output, expected):
    output.mkdir(parents=True, exist_ok=False)
    rtl = source / 'hw/src'
    interfaces = source / 'coyote/hw/hdl/pkg'
    files = [package, interfaces / 'axi_intf.sv', interfaces / 'lynx_intf.sv',
             *sorted((rtl / 'hdl').glob('*.sv')), bench]
    manifest = {str(path): sha(path) for path in files + list(rtl.rglob('*.svh'))}
    (output / 'source_hashes.json').write_text(json.dumps(manifest, indent=2) + '\n')
    commands = [
        ['xvlog', '--sv', '-i', str(rtl), '-i', str(rtl / 'hdl'), '-i', str(interfaces), *map(str, files)],
        ['xelab', 'top_elaboration', '-s', 'frame_boundary', '-mt', '4'],
        ['xsim', 'frame_boundary', '-runall'],
    ]
    for command in commands:
        result = subprocess.run([str(TOOLS / command[0]), *command[1:]], cwd=output,
                                capture_output=True, text=True, timeout=900)
        text = result.stdout + result.stderr
        (output / f'{command[0]}_stdout.log').write_text(text)
        print(command[0], result.returncode, text[-1800:], flush=True)
        if result.returncode or 'ERROR:' in text or ('Fatal:' in text and expected not in text):
            raise RuntimeError(f'{command[0]} failed: {output}')
    if expected not in text:
        raise RuntimeError(f'Missing expected simulation outcome: {expected}')
    result = dict(status='passed', expected=expected, sources=manifest,
                  frames=text.count('FRAME_PASS'), board_validated=False)
    (output / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('source', type=Path)
    parser.add_argument('package', type=Path)
    parser.add_argument('bench', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--expected', default='PASS integrated frame-boundary regression frames=66')
    args = parser.parse_args()
    run(args.source.resolve(), args.package.resolve(), args.bench.resolve(),
        args.output.resolve(), args.expected)
