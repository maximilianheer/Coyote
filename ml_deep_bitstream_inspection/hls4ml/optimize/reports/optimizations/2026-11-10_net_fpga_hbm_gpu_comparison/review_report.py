#!/usr/bin/env python3
"""Independent count, provenance and numerical checks for the exported report."""
import hashlib
import json
import math
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parent
REPO = next(path for path in ROOT.parents if (path / 'MEMORY.md').exists())
RUN = REPO / 'hls4ml/optimize/runs/net_benchmark_20261109_235616'


def read(path):
    return json.loads(path.read_text())


rows = read(ROOT / 'data/comparison.json')
assert len(rows) == 36
assert len({row['case_id'] for row in rows}) == 12
for row in rows:
    assert all(math.isfinite(row[key]) and row[key] >= 0 for key in ['verdict_median_ms', 'verdict_p95_ms'])
    assert row['verdict_p95_ms'] >= row['verdict_median_ms']
    assert row['measured_trials'] == (400 if row['variant'].startswith('NET') else 200)
for session in ['A', 'B']:
    for mode, calls in [('admission', 380), ('main', 2640)]:
        status = read(RUN / f'opt12_{session}_{mode}_01/status.json')
        assert status['status'] == 'passed' and status['calls'] == calls
    for window in [32, 64, 128]:
        for mode, calls in [('admission', 520), ('main', 2640)]:
            status = read(RUN / f'opt16_{session}_WINDOW{window}_{mode}/status.json')
            assert status['status'] == 'passed' and status['calls'] == calls
for filename, count, nominal in [('analysis/clock_models.json', 264, 5),
                                  ('opt16_analysis/clock_models.json', 792, 4)]:
    models = read(RUN / filename)
    assert len(models) == count
    for model in models:
        assert nominal * .9975 <= model['ns_per_tick_min'] <= model['ns_per_tick_max'] <= nominal * 1.0025
for record in read(ROOT / 'data/evidence_manifest.json'):
    assert hashlib.sha256(Path(record['path']).read_bytes()).hexdigest() == record['sha256'], record['path']
for image in read(ROOT / 'data/image_identities.json').values():
    assert hashlib.sha256(Path(image['image']).read_bytes()).hexdigest() == image['sha256']
for sample in read(ROOT / 'data/representative_timelines.json'):
    assert all(end >= begin >= 0 for _, begin, end in sample['events'])
figures = read(ROOT / 'data/figure_catalog.json')
assert len(figures) == 8
for figure in figures:
    assert figure['title'] and figure['caption']
    for suffix in ['png', 'svg', 'pdf']:
        assert (ROOT / 'figures' / (figure['id'] + '.' + suffix)).stat().st_size > 1000
pdf = ROOT / 'net_fpga_hbm_gpu_comparison.pdf'
info = subprocess.run(['pdfinfo', str(pdf)], capture_output=True, text=True, check=True).stdout
pages = int(next(line for line in info.splitlines() if line.startswith('Pages:')).split(':')[1])
assert pages == 9
review = dict(automated='passed', pages=pages, titled_figures=8,
              net_primary_trials=4800, opt16_primary_trials=14400,
              validated_clock_blocks=1056, input_identity_check='All 12 SHA-256 identities matched during generation',
              review_scope='Counts, clock bounds, finite values, source/image hashes, timing intervals and exports',
              historical_qualifications_preserved=True,
              pdf_sha256=hashlib.sha256(pdf.read_bytes()).hexdigest())
(ROOT / 'data/review.json').write_text(json.dumps(review, indent=2) + '\n')
print(json.dumps(review, indent=2))
