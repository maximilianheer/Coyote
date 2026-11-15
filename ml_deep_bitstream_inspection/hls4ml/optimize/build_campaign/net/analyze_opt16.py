#!/usr/bin/env python3
"""Two independent programming rounds of OPT16; no host-fed controls."""
import argparse
import json
from pathlib import Path
import sys

import numpy as np

# Resolve the NET helpers before adding the HBM directory, which also has an
# analyze.py module. The native HBM clock/metric derivation is reused below.
from analyze import rows, write_csv

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'hbm'))
from readers_analyze import clock_models, derive


def run(root):
    trials = []
    fits = []
    for directory in sorted(root.glob('opt16_[AB]_WINDOW*_main')):
        status = json.loads((directory / 'status.json').read_text())
        assert status['status'] == 'passed'
        models, blocks = clock_models(directory)
        fits.extend(dict(directory=directory.name, **item) for item in blocks)
        for row in rows(directory / 'trials.jsonl'):
            if not row['warmup']:
                mapped, fit = models[row['case_id'], row['block']]
                trials.append(derive(row, mapped, fit))
    summaries = []
    drift = []
    for setting in [32, 64, 128]:
        for case_id in sorted({row['case_id'] for row in trials}):
            combined = [row for row in trials if row['setting'] == setting and row['case_id'] == case_id]
            for session in ['A', 'B', 'pooled']:
                selected = [row for row in combined if session == 'pooled' or row['session'] == session]
                assert len(selected) == (400 if session == 'pooled' else 200)
                result = dict(setting=setting, case_id=case_id, session=session,
                              input_bytes=selected[0]['input_bytes'], samples=len(selected))
                for key in ['verdict_ms', 'requested_payload_GBps', 'requested_bytes', 'logical_requests',
                            'counter_peak_outstanding', 'counter_request_stalls', 'counter_credit_stalls',
                            'counter_response_backpressure', 'counter_cnn_starvation', 'counter_cnn_backpressure']:
                    values = [row[key] for row in selected if row.get(key) is not None]
                    result[key + '_median'] = float(np.median(values))
                    result[key + '_p95'] = float(np.percentile(values, 95))
                summaries.append(result)
            rounds = {item['session']: item for item in summaries
                      if item['setting'] == setting and item['case_id'] == case_id and item['session'] != 'pooled'}
            percent = abs(rounds['B']['verdict_ms_median'] / rounds['A']['verdict_ms_median'] - 1) * 100
            drift.append(dict(setting=setting, case_id=case_id, drift_percent=percent,
                              within_five_percent=percent <= 5))
    output = root / 'opt16_analysis'
    output.mkdir(exist_ok=True)
    write_csv(output / 'trial_events.csv', trials)
    write_csv(output / 'statistics.csv', summaries)
    (output / 'clock_models.json').write_text(json.dumps(fits, indent=2) + '\n')
    summary = dict(status='complete' if len(trials) == 14400 else 'incomplete',
                   primary_samples=len(trials), configurations=[32, 64, 128],
                   timing_scope='Complete raw input already in HBM; accepted FPGA arm to verdict; 250 MHz',
                   statistics=summaries, programming_round_drift=drift,
                   comparisons='Within OPT16 only; historical OPT10 is context, not a fresh control')
    (root / 'opt16_summary.json').write_text(json.dumps(summary, indent=2) + '\n')
    print(json.dumps(dict(status=summary['status'], samples=len(trials),
                          max_drift_percent=max(item['drift_percent'] for item in drift)), indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('root', type=Path)
    run(parser.parse_args().root)
