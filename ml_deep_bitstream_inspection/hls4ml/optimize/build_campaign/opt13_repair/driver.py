#!/usr/bin/env python3
"""Isolated OPT_13 synthesis and physical portfolio; invoked by buildctl."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time

from hbm_clock import (verify_generated_hbm_clock, verify_report_application_clock,
                       verify_report_hbm_clock)
from network_timing import verify_generated_control_clocks, verify_report_user_clock
from implementation_permits import permit

VIVADO = '/tools/Xilinx/Vivado/2024.2/bin/vivado'
PROJECT = 'opt_13_net_gpu_p2p_r06'
WORK = Path.cwd()


def sha(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def read(path):
    return json.loads(Path(path).read_text())


def save(path, data):
    Path(path).write_text(json.dumps(data, indent=2) + '\n')


def progress(**fields):
    path = WORK / 'build_progress.json'
    data = read(path) if path.exists() else {}
    data.update(fields, updated_at=time.time(), pid=os.getpid())
    save(path, data)
    print(json.dumps(data), flush=True)


def verify_sources():
    for relative, digest in read('source_hashes.json').items():
        if sha(WORK / relative) != digest:
            raise RuntimeError('Changed frozen source: ' + relative)
    config = read('config.json')
    required = dict(variant=13, abi=5, clock_hz=200000000, user_clock_hz=200000000,
                    hbm_axi_mhz=350, threads=4, N_OUTSTANDING=32, N_TLB_ACTV=64,
                    gpu_runtime_selection='R06_XLA_ConcreteFunction_FP32')
    for key, value in required.items():
        if config[key] != value:
            raise RuntimeError('Changed contract: ' + key)
    model = Path(read('portfolio.json')['repository']) / config['gpu_configuration']['model']
    if sha(model) != config['gpu_configuration']['weights_sha256']:
        raise RuntimeError('Changed GPU weights')


def verify_cache():
    cache = Path(read('portfolio.json')['cache'])
    for relative, digest in read('cache_hashes.json').items():
        if sha(cache / relative) != digest:
            raise RuntimeError('Changed platform cache: ' + relative)
    return cache


def verify_evidence():
    evidence = read('qualification.json')
    if evidence['status'] != 'passed' or evidence['frames'] != 66:
        raise RuntimeError('Incomplete regression qualification')
    for path, digest in evidence['files'].items():
        if sha(path) != digest:
            raise RuntimeError('Changed qualification evidence: ' + path)
    if evidence['source_manifest_sha256'] != sha('source_hashes.json'):
        raise RuntimeError('Qualification does not match this source snapshot')
    for path, digest in read('legacy_validation.json')['evidence'].items():
        if sha(path) != digest:
            raise RuntimeError('Changed previous parity evidence: ' + path)


def validate():
    verify_sources()
    verify_cache()
    verify_evidence()
    output = subprocess.check_output([VIVADO, '-version'], text=True)
    if 'vivado v2024.2' not in output.lower():
        raise RuntimeError('Wrong tool version')
    (WORK / 'vivado_version.txt').write_text(output)
    save('validation.json', dict(status='passed', integrated_rtl_frames=66,
         source_manifest_sha256=sha('source_hashes.json'), board_validated=False,
         inherited_component_parity='Hash-verified unchanged component and preprocessing evidence',
         limitations=['Native RoCE four-byte padding on odd logical lengths remains unqualified',
                     'Separate kernel cleanup fault remains unresolved']))


def copy_file(source, target):
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)


def rebase_text(path, ancestor):
    if path.suffix not in ('.tcl', '.xpr', '.xml', '.json', '.sh', '.xdc'):
        return
    text = path.read_text(errors='strict')
    if str(ancestor) in text:
        path.write_text(text.replace(str(ancestor), str(WORK)))


def has_vivado_error(text):
    """Ignore Tcl source echoes; reject actual tool or Coyote error lines."""
    return bool(re.search(r'^(?:ERROR:|\*\* CERR:)', text, re.M))


def vivado(script):
    stage = script.stem
    progress(stage=stage, stage_started_at=time.time())
    logs = WORK / 'build/logs'
    logs.mkdir(parents=True, exist_ok=True)
    with (WORK / f'{stage}.log').open('w') as output:
        result = subprocess.run([VIVADO, '-mode', 'batch', '-source', str(script),
                                 '-log', str(logs / f'{stage}.vivado.log'),
                                 '-journal', str(logs / f'{stage}.jou')],
                                cwd=WORK / 'build', stdout=output, stderr=subprocess.STDOUT,
                                timeout=86400)
    text = (WORK / f'{stage}.log').read_text(errors='replace')
    if result.returncode or has_vivado_error(text):
        raise RuntimeError(f'Vivado {stage} failed, exit={result.returncode}')


def prepare_build(cache):
    build = WORK / 'build'
    build.mkdir(exist_ok=False)
    for folder in ('checkpoints/config_0', 'checkpoints/shell', 'reports/config_0', 'logs', 'bitstreams', 'iprepo'):
        (build / folder).mkdir(parents=True, exist_ok=True)
    for name in ('base.tcl', 'synth_user.tcl', 'link.tcl', 'pnr_shell.tcl', 'bitgen.tcl'):
        path = build / name
        copy_file(cache / 'build' / name, path)
        rebase_text(path, cache)
        if name == 'base.tcl':
            path.write_text(path.read_text().replace('set cfg(en_xterm)               1', 'set cfg(en_xterm)               0'))
    # These generated files prove the unchanged shell's clock settings and
    # identify the ARP register slice used by the routed user-clock audit.
    for relative in read('cache_hashes.json'):
        if relative.endswith('.xci') and '/design_' in relative or relative.endswith('/dynamic_top.sv'):
            copy_file(cache / relative, WORK / relative)
    verify_generated_control_clocks(build, 200, 200)
    verify_generated_hbm_clock(build, 350)


def frontend(cache):
    build = WORK / 'build'
    recovery = read('portfolio.json').get('completed_user_synthesis')
    if recovery:
        ancestor = Path(recovery['path'])
        for relative, digest in recovery['files'].items():
            if sha(ancestor / relative) != digest:
                raise RuntimeError('Changed synthesis continuation evidence: ' + relative)
        if sha(ancestor / 'source_hashes.json') != sha('source_hashes.json'):
            raise RuntimeError('Synthesis continuation source identity differs')
        generated = read(ancestor / 'generated_application_sources.json')
        for relative, digest in generated.items():
            if sha(ancestor / relative) != digest:
                raise RuntimeError('Changed synthesized application source: ' + relative)
        log = (ancestor / 'synth_user.log').read_text()
        if has_vivado_error(log) or 'User synthesis completed' not in log:
            raise RuntimeError('Cannot prove synthesis completed successfully')
        for relative in ['build/checkpoints/config_0/user_synthed_c0_0.dcp',
                         'build/reports/config_0/user_synthed_c0_0.rpt']:
            copy_file(ancestor / relative, WORK / relative)
        copy_file(cache / 'build/checkpoints/shell/shell_synthed.dcp',
                  build / 'checkpoints/shell/shell_synthed.dcp')
        save('generated_application_sources.json', generated)
        save('synthesis_continuation.json', recovery)
        vivado(build / 'link.tcl')
        save('frontend_manifest.json', dict(status='passed', board_validated=False,
             source_manifest_sha256=sha('source_hashes.json'),
             linked_sha256=sha(build / 'checkpoints/shell_linked.dcp'),
             user_sha256=sha(build / 'checkpoints/config_0/user_synthed_c0_0.dcp'),
             shell_sha256=sha(build / 'checkpoints/shell/shell_synthed.dcp'),
             generated_sources=generated, generated_sources_root=str(ancestor), synthesis_continuation=recovery))
        return
    for relative in [f'build/{PROJECT}_config_0', 'build/iprepo']:
        shutil.copytree(cache / relative, WORK / relative, symlinks=False, dirs_exist_ok=True)
    user = build / f'{PROJECT}_config_0/user_c0_0'
    # Coyote copied application sources into the generated project. Replace
    # those copies explicitly; editing only hw/src would rebuild the old bug.
    generated = user / 'hdl/ext/raw'
    replaced = {}
    for source in (WORK / 'hw/src').rglob('*'):
        if source.is_file() and (generated / source.name).exists():
            copy_file(source, generated / source.name)
            replaced[str((generated / source.name).relative_to(WORK))] = sha(source)
    if not any(name.endswith('/network_base.svh') for name in replaced):
        raise RuntimeError('Generated wrapper source was not replaced')
    for path in user.rglob('*'):
        if path.is_file():
            rebase_text(path, cache)
    save('generated_application_sources.json', replaced)
    copy_file(cache / 'build/checkpoints/shell/shell_synthed.dcp',
              build / 'checkpoints/shell/shell_synthed.dcp')
    # Before synthesis, resolve every project source path and reject references
    # back into an archived campaign. Reusable IP output products are local.
    audit = '''
        set local_root [file normalize "__WORK__"]
        foreach file [get_files -all] {
            set filename [file normalize [get_property NAME $file]]
            if {![file exists $filename]} {error "Missing migrated source $filename"}
            if {[string first "$local_root/" $filename] != 0} {
                error "Nonlocal migrated source $filename"
            }
        }
    '''.replace('__WORK__', str(WORK))
    script = build / 'synth_user.tcl'
    text = script.read_text().replace('        update_compile_order', audit + '\n        update_compile_order')
    hook = build / 'synthesis_threads.tcl'
    hook.write_text('set_param general.maxThreads 4\n')
    text = text.replace('        reset_run synth_1',
                        '        set_property STEPS.SYNTH_DESIGN.TCL.PRE {' + str(hook) + '} [get_runs synth_1]\n        reset_run synth_1')
    script.write_text(text)
    vivado(script)
    vivado(build / 'link.tcl')
    save('frontend_manifest.json', dict(status='passed', board_validated=False,
         source_manifest_sha256=sha('source_hashes.json'),
         linked_sha256=sha(build / 'checkpoints/shell_linked.dcp'),
         user_sha256=sha(build / 'checkpoints/config_0/user_synthed_c0_0.dcp'),
         shell_sha256=sha(build / 'checkpoints/shell/shell_synthed.dcp'),
         generated_sources=replaced))


def find_frontend():
    campaign = Path(read('portfolio.json')['campaign'])
    record = read(campaign / 'artifact_manifest.json')['OPT13_FRONTEND']
    for name, item in record['files'].items():
        if sha(item['path']) != item['sha256']:
            raise RuntimeError('Changed accepted frontend artifact: ' + name)
    manifest_path = Path(record['files']['frontend_manifest.json']['path'])
    manifest = read(manifest_path)
    if manifest['source_manifest_sha256'] != sha('source_hashes.json'):
        raise RuntimeError('Frontend source identity differs')
    return manifest_path.parent, manifest


def timing_checks():
    report = WORK / 'build/reports/shell_timing_summary.rpt'
    text = report.read_text()
    if re.search(r'timing constraints are not met|not all user specified timing constraints are met', text, re.I):
        raise RuntimeError('Routed timing failure')
    if not re.search(r'^\s*(?:All user specified )?Timing constraints are met\.?\s*$', text, re.I | re.M):
        raise RuntimeError('No affirmative routed timing closure')
    verify_report_application_clock(report, 200)
    verify_report_hbm_clock(report, 350)
    verify_report_user_clock(report, 200)
    # The network domain must retain its independent 4 ns clock.
    rows = [line.split() for line in text.splitlines()]
    if not any(len(row) == 5 and row[0] == 'clk_out2_design_ctrl_clk_wiz_0_0'
               and abs(float(row[3]) - 4) < .001 and abs(float(row[4]) - 250) < .001 for row in rows):
        raise RuntimeError('Missing 250 MHz routed network clock')


def physical():
    source, manifest = find_frontend()
    checkpoint = WORK / 'build/checkpoints/shell_linked.dcp'
    copy_file(source / 'build/checkpoints/shell_linked.dcp', checkpoint)
    if sha(checkpoint) != manifest['linked_sha256']:
        raise RuntimeError('Linked checkpoint copy mismatch')
    save('frontend_identity.json', dict(path=str(source), **manifest))
    lane = read('portfolio.json')['lane']
    script = WORK / 'build/pnr_shell.tcl'
    text = script.read_text()
    if lane == 'physical':
        # Placement stays identical; test timing-driven fanout optimization.
        text = text.replace('phys_opt_design -directive AggressiveExplore',
                            'phys_opt_design -directive AggressiveFanoutOpt', 1)
    elif lane == 'placement':
        text = text.replace('place_design -directive Auto_1', 'place_design -directive Explore')
    elif lane != 'baseline':
        raise RuntimeError('Unknown physical lane')
    script.write_text(text)
    vivado(script)
    timing_checks()
    vivado(WORK / 'build/bitgen.tcl')


def build():
    verify_sources()
    cache = verify_cache()
    os.environ['HLS4ML_IMPLEMENTATION_PERMITS'] = read('portfolio.json')['permits']
    with permit(progress):
        prepare_build(cache)
        if read('portfolio.json')['lane'] == 'frontend':
            frontend(cache)
        else:
            physical()
    verify_sources()
    progress(stage='build_complete')


def verify():
    verify_sources()
    verify_evidence()
    lane = read('portfolio.json')['lane']
    result = dict(status='passed', lane=lane, board_validated=False,
                  source_manifest_sha256=sha('source_hashes.json'),
                  clocks_mhz=dict(application=200, user=200, network=250, hbm=350),
                  integrated_rtl_frames=66, limitations=read('validation.json')['limitations'])
    if lane == 'frontend':
        result['kind'] = 'qualified_synthesis_and_link_only_not_a_bitstream'
        result['frontend'] = read('frontend_manifest.json')
    else:
        timing_checks()
        paths = [WORK / name for name in (
            'build/bitstreams/cyt_top.bit', 'build/checkpoints/shell_routed.dcp',
            'build/reports/shell_timing_summary.rpt', 'build/reports/shell_utilization.rpt',
            'build/reports/shell_utilization_hierarchical.rpt',
            'build/reports/shell_route_status.rpt', 'build/reports/shell_drc_bitstream_checks.rpt')]
        for path in paths:
            if not path.is_file() or not path.stat().st_size:
                raise RuntimeError('Missing artifact: ' + str(path))
        result['files'] = {str(path.relative_to(WORK)): dict(sha256=sha(path), bytes=path.stat().st_size)
                           for path in paths}
        result['kind'] = 'routed_bitstream_board_admission_required'
    save('verification.json', result)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('stage', choices=['validate', 'build', 'verify'])
    args = parser.parse_args()
    globals()[args.stage]()
