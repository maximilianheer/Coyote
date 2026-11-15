#!/usr/bin/env python3
"""Calibrate NET measurements, retaining programming rounds and qualifications."""
import argparse
import csv
import json
from pathlib import Path

import numpy as np
from clock_model import clock_model


def rows(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def calibrations(directory):
    models = {}
    fits = []
    for block in rows(directory / 'calibration.jsonl'):
        samples = [dict(position=position, host_before_ns=before, fpga_tick=tick,
                        host_after_ns=after)
                   for position in ['before', 'after']
                   for before, tick, after in block[position]]
        mapped, fit = clock_model(samples, 5.0)
        models[block['case_id'], block['block']] = mapped, fit
        fits.append(dict(case_id=block['case_id'], block=block['block'], **fit))
    return models, fits


def derive(row, mapped, fit):
    tick_ns = (fit['ns_per_tick_min'] + fit['ns_per_tick_max']) / 2
    verdict_low, verdict_high = mapped(row['csr_24'])
    assert verdict_low <= row['host_verdict_seen_ns']
    assert verdict_high >= row['host_start_ns']
    origin = row['csr_18']
    assert row['csr_0'] == 10 and row['validation'] == 'passed'
    result = dict(variant=row['variant'], session=row['session'], case_id=row['case_id'],
                  sweep=row['sweep'], input_bytes=row['input_bytes'], trial=row['trial'],
                  clock_ns=tick_ns, credit_window=row['credit_window'],
                  verdict_ms=(row['csr_24'] - origin) * tick_ns / 1e6,
                  reception_ms=(row['csr_19'] - origin) * tick_ns / 1e6,
                  hbm_storage_ms=(row['csr_35'] - origin) * tick_ns / 1e6,
                  last_input_to_verdict_ms=(row['csr_24'] - row['csr_19']) * tick_ns / 1e6,
                  deployment_complete_ms=(max(row['csr_24'], row['csr_35']) - origin) * tick_ns / 1e6,
                  sender_observed_ms=(row['host_verdict_seen_ns'] - row['sender_begin_ns']) / 1e6,
                  nic_ack_ms=(row['sender_cq_complete_ns'] - row['sender_begin_ns']) / 1e6,
                  ring_peak_words=row['csr_56'], network_stall_cycles=row['csr_57'],
                  hbm_branch_stall_cycles=row['csr_58'], inspection_stall_cycles=row['csr_59'],
                  credit_wait_iterations=row['sender_credit_wait_iterations'])
    assert result['verdict_ms'] >= 0 and result['hbm_storage_ms'] >= 0
    result['received_payload_GB_s'] = row['input_bytes'] / result['reception_ms'] / 1e6
    if row['variant'] == 12:
        result['cnn_input_span_ms'] = (row['csr_23'] - row['csr_22']) * tick_ns / 1e6
        result['first_pixel_to_verdict_ms'] = (row['csr_24'] - row['csr_20']) * tick_ns / 1e6
        result['last_pixel_to_verdict_ms'] = (row['csr_24'] - row['csr_21']) * tick_ns / 1e6
    else:
        completion_low, completion_high = mapped(row['csr_31'])
        result['gpu_forward_span_ms'] = (row['csr_29'] - row['csr_28']) * tick_ns / 1e6
        result['gpu_forward_complete_ms'] = (row['csr_31'] - origin) * tick_ns / 1e6
        result['gpu_dispatch_after_forward_ms'] = (
            row['gpu_framework_begin_ns'] - (completion_low + completion_high) / 2) / 1e6
        result['gpu_framework_ms'] = (row['gpu_framework_end_ns'] - row['gpu_framework_begin_ns']) / 1e6
        result['gpu_publication_host_ms'] = (row['gpu_publication_complete_ns'] - row['gpu_framework_end_ns']) / 1e6
        result['poll_requests'] = row['csr_61']
        result['poll_ready_to_verdict_ms'] = (row['csr_24'] - row['csr_62']) * tick_ns / 1e6
    return result


def write_csv(path, values):
    if not values:
        return
    columns = sorted(set().union(*(value.keys() for value in values)))
    with path.open('w') as output:
        writer = csv.DictWriter(output, fieldnames=columns)
        writer.writeheader()
        writer.writerows(values)


def run(root):
    all_trials = []
    all_fits = []
    summaries = []
    directories = sorted(root.glob('opt1[23]_[AB]_main*'))
    for directory in directories:
        status = json.loads((directory / 'status.json').read_text())
        assert status['status'] == 'passed', (directory, status)
        models, fits = calibrations(directory)
        all_fits.extend(dict(directory=directory.name, **fit) for fit in fits)
        selected = []
        for row in rows(directory / 'trials.jsonl'):
            if row['warmup']:
                continue
            mapped, fit = models[row['case_id'], row['block']]
            selected.append(derive(row, mapped, fit))
        all_trials.extend(selected)
    for variant in [12, 13]:
        for case_id in sorted({row['case_id'] for row in all_trials}):
            combined = [row for row in all_trials if row['variant'] == variant and row['case_id'] == case_id]
            if not combined:
                continue
            for session in ['A', 'B', 'pooled']:
                selected = [row for row in combined if session == 'pooled' or row['session'] == session]
                if not selected:
                    continue
                assert len(selected) == (400 if session == 'pooled' else 200)
                result = dict(variant=variant, case_id=case_id, session=session,
                              input_bytes=selected[0]['input_bytes'], samples=len(selected))
                for key in selected[0]:
                    if key.endswith('_ms') or key.endswith('_GB_s') or key in ['ring_peak_words', 'poll_requests']:
                        values = [row[key] for row in selected]
                        result[key + '_median'] = float(np.median(values))
                        result[key + '_p95'] = float(np.percentile(values, 95))
                summaries.append(result)
    comparisons = []
    for case_id in sorted({row['case_id'] for row in summaries}):
        pooled = {row['variant']: row for row in summaries if row['session'] == 'pooled' and row['case_id'] == case_id}
        if len(pooled) == 2:
            comparisons.append(dict(case_id=case_id, input_bytes=pooled[12]['input_bytes'],
                                    fpga_verdict_ms=pooled[12]['verdict_ms_median'],
                                    gpu_verdict_ms=pooled[13]['verdict_ms_median'],
                                    fpga_speedup=pooled[13]['verdict_ms_median'] / pooled[12]['verdict_ms_median']))
    output = root / 'analysis'
    output.mkdir(exist_ok=True)
    write_csv(output / 'trial_events.csv', all_trials)
    write_csv(output / 'statistics.csv', summaries)
    write_csv(output / 'comparisons.csv', comparisons)
    (output / 'statistics.json').write_text(json.dumps(summaries, indent=2) + '\n')
    (output / 'clock_models.json').write_text(json.dumps(all_fits, indent=2) + '\n')
    drift = []
    for variant in [12, 13]:
        for case_id in sorted({row['case_id'] for row in summaries}):
            sessions = {row['session']: row for row in summaries
                        if row['variant'] == variant and row['case_id'] == case_id and row['session'] != 'pooled'}
            if len(sessions) == 2:
                percent = abs(sessions['B']['verdict_ms_median'] / sessions['A']['verdict_ms_median'] - 1) * 100
                drift.append(dict(variant=variant, case_id=case_id, drift_percent=percent,
                                  within_five_percent=percent <= 5))
    qualification = json.loads((root / 'preflight/transport_padding.json').read_text())
    summary = dict(status='complete_with_qualifications' if len(all_trials) == 9600 else 'incomplete',
                   primary_samples=len(all_trials), comparisons=comparisons, programming_round_drift=drift,
                   qualification=qualification,
                   timing_scope='First accepted FPGA application payload to FPGA verdict; 200 MHz application')
    (root / 'net_summary.json').write_text(json.dumps(summary, indent=2) + '\n')
    print(json.dumps(summary, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('root', type=Path)
    run(parser.parse_args().root)
