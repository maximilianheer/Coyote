#!/usr/bin/env python3
"""NET ABI5 admission and primary first-accepted-byte-to-verdict measurements."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import sys
import time

import numpy as np
from net_transport import Transport
from gpu_runtime import Gpu, REFERENCE, cases
from diagnostic import network_snapshot

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from host_environment import snapshot as host_snapshot


def save(path, value):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(value, indent=2) + '\n')
    temporary.replace(path)


def validate(row, case, variant, expected):
    assert row['csr_0'] == 10, row
    assert row['csr_48'] == case['bytes']
    assert row['csr_49'] == case['bytes']
    chunks = (case['bytes'] + 65535) // 65536
    assert row['csr_50'] == row['csr_51'] == chunks
    assert row['csr_55'] == chunks
    assert row['csr_56'] <= 4096
    assert row['csr_60'] == 0
    assert row['nic_posted_cumulative'] == row['nic_completed_cumulative']
    assert row['csr_7'] & (1 << 8)
    assert row['csr_24'] >= row['csr_6']
    if case['bytes']:
        for bit in [2, 3, 10, 11, 18, 19, 20, 21]:
            assert row['csr_7'] & (1 << bit), (case['id'], bit)
        assert row['csr_18'] <= row['csr_19']
        assert row['csr_18'] <= row['csr_24']
        assert row['csr_19'] <= row['csr_35']
    bits = row['csr_40'] & 0xffffffff
    score = struct.unpack('<f', struct.pack('<I', bits))[0]
    assert np.isfinite(score)
    assert ((row['csr_40'] >> 32) & 1) == int(score >= 0)
    if variant == 12:
        assert bits == case['quantized_bits'], (case['id'], hex(bits), hex(case['quantized_bits']))
        for bit in [4, 5, 6, 7]:
            assert row['csr_7'] & (1 << bit)
    else:
        if case['bytes']:
            for bit in [12, 13, 14, 15, 16, 17]:
                assert row['csr_7'] & (1 << bit)
        Gpu.validate(score, expected)
        assert row['csr_52'] == (case['bytes'] + 63) // 64
        assert row['csr_53'] == row['csr_54'] == chunks
        assert row['csr_61'] > 0
    return score


def run(args):
    os.sched_setaffinity(0, {64})
    args.output.mkdir(parents=True, exist_ok=False)
    shutil.copy2(__file__, args.output / 'collector_snapshot.py')
    os.environ['COYOTE_BENCH_PCI_BDF'] = '0000:81:00.0'
    save(args.output / 'network_before.json', network_snapshot())
    save(args.output / 'environment_before.json', host_snapshot())
    save(args.output / 'status.json', dict(status='running', stage='initializing_runtime',
                                          variant=args.variant, updated_at=time.time()))
    manifest = cases(args.manifest or REFERENCE / ('admission.tsv' if args.mode == 'admission' else 'cases.tsv'))
    if args.mode != 'admission' and not args.manifest:
        manifest = [case for case in manifest if case['sweep'] in ['real', 'synthetic']]
        assert len(manifest) == 12
    if args.case:
        manifest = [case for case in manifest if case['id'] == args.case]
    if args.reverse:
        manifest.reverse()
    assert manifest
    save(args.output / 'manifest.json', manifest)
    transport = Transport(134217728, args.device)
    endpoint = dict(transport.endpoint())
    variant = endpoint['variant']
    assert variant == args.variant
    transport.set_window(args.window)
    save(args.output / 'endpoint.json', endpoint)
    gpu = Gpu() if variant == 13 else None
    trial = (int(time.time()) << 20) + os.getpid()
    calls = 0
    try:
        with (args.output / 'trials.jsonl').open('w', buffering=1) as output, \
             (args.output / 'calibration.jsonl').open('w', buffering=1) as calibration:
            for case in manifest:
                raw = np.fromfile(case['path'], dtype=np.uint8)
                assert len(raw) == case['bytes']
                assert hashlib.sha256(raw).hexdigest() == case['sha256']
                expected = gpu.prepare(raw) if gpu else None
                transport.load(raw)
                for block_start in range(0, args.warmup + args.repeat, 20):
                    before = list(transport.calibrate())
                    first_trial = trial + 1
                    for index in range(block_start, min(block_start + 20, args.warmup + args.repeat)):
                        stop = os.environ.get('COYOTE_BENCH_STOP')
                        if stop and Path(stop).exists():
                            raise InterruptedError('Reservation cleanup requested between drained trials')
                        trial += 1
                        transport.start(trial)
                        begin, end, publication = None, None, None
                        if gpu:
                            begin, end, publication = gpu.run(
                                transport,
                                delay=args.mode == 'admission' and index == 0,
                                validate_bytes=raw if args.mode == 'admission' else None,
                                stale=args.mode == 'admission',
                            )
                        row = dict(transport.finish())
                        assert row['csr_2'] == trial
                        row.update(trial=trial, variant=variant, case_id=case['id'],
                                   sweep=case['sweep'], input_bytes=len(raw),
                                   input_sha256=case['sha256'], session=args.session,
                                   mode=args.mode, warmup=index < args.warmup,
                                   block=block_start // 20, clock_hz=200000000,
                                   gpu_framework_begin_ns=begin, gpu_framework_end_ns=end,
                                   gpu_publication_complete_ns=publication, fp32_reference=expected,
                                   captured_wall_time_ns=time.time_ns())
                        row['score'] = validate(row, case, variant, expected)
                        row['validation'] = 'passed'
                        if len(raw):
                            row['nominal_verdict_ms'] = (row['csr_24'] - row['csr_18']) * 5e-6
                            row['nominal_receive_ms'] = (row['csr_19'] - row['csr_18']) * 5e-6
                            row['nominal_storage_ms'] = (row['csr_35'] - row['csr_18']) * 5e-6
                        output.write(json.dumps(row) + '\n')
                        calls += 1
                        if args.mode == 'admission':
                            assert transport.verify(raw)
                    calibration.write(json.dumps(dict(case_id=case['id'], block=block_start // 20,
                                                       first_trial=first_trial, last_trial=trial,
                                                       before=before, after=list(transport.calibrate()))) + '\n')
                    save(args.output / 'status.json', dict(status='running', calls=calls,
                                                          case=case['id'], block=block_start // 20,
                                                          updated_at=time.time()))
                assert transport.verify(raw)
                if gpu:
                    np.testing.assert_array_equal(transport.read_gpu(), raw)
                print(args.session, variant, args.mode, case['id'], calls, 'validated calls', flush=True)
    except BaseException as error:
        registers = dict(transport.snapshot())
        holding = bool(registers['csr_0'] & 1)
        save(args.output / 'status.json', dict(status='failed_holding_mappings' if holding else 'failed',
                                              error=repr(error), calls=calls, registers=registers,
                                              updated_at=time.time()))
        # Preserve external-DMA mappings until supervised drain/reset on failure.
        while holding and not (args.output / 'release_after_safe_drain').exists():
            time.sleep(1)
        raise
    finally:
        save(args.output / 'network_after.json', network_snapshot())
        save(args.output / 'environment_after.json', host_snapshot())
    save(args.output / 'status.json', dict(status='passed', calls=calls, variant=variant,
                                          session=args.session, mode=args.mode,
                                          credit_window=args.window, completed_at=time.time()))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--variant', type=int, choices=[12, 13], required=True)
    parser.add_argument('--session', choices=['A', 'B'], required=True)
    parser.add_argument('--mode', choices=['admission', 'pilot', 'main'], required=True)
    parser.add_argument('--manifest', type=Path)
    parser.add_argument('--case')
    parser.add_argument('--window', type=int, choices=[1, 4], default=4)
    parser.add_argument('--device', type=int, default=0)
    parser.add_argument('--warmup', type=int, default=0)
    parser.add_argument('--repeat', type=int, required=True)
    parser.add_argument('--reverse', action='store_true')
    run(parser.parse_args())
