#!/usr/bin/env python3
"""Reconcile exported statistics with canonical trials and check PDF geometry."""
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import subprocess
import xml.etree.ElementTree as ET

import numpy as np

OUTPUT = Path(__file__).resolve().parent
manifest = json.loads((OUTPUT / 'reproducibility_manifest.json').read_text())
run = Path(manifest['run'])
repo = next(p for p in OUTPUT.parents if (p / 'MEMORY.md').exists())
groups = defaultdict(list)
trials = 0
for path in run.glob('sessions/*/attempt_*/03_collect/trials.jsonl'):
    for line in path.read_text().splitlines():
        row = json.loads(line)
        if row['warmup']:
            continue
        assert row['valid']
        trials += 1
        for round_id in [0, row['round']]:
            for metric, value in row['metrics'].items():
                if value is not None:
                    groups[row['input'], row['variant'], round_id, metric].append(value)
assert trials == 9600
assert manifest['scientific_admission'] == 'standard'
assert manifest['eligible_for_primary_results'] is True
checks = 0
for row in json.loads((OUTPUT / 'data/statistics.json').read_text()):
    values = groups[row['input'], row['variant'], row['round'], row['metric']]
    assert len(values) == row['n']
    for name, expected in [('median', np.median(values)), ('mean', np.mean(values)), ('p95', np.percentile(values, 95))]:
        assert np.isclose(row[name], expected, rtol=1e-12, atol=1e-12)
        checks += 1
for source, expected in manifest['source_sha256'].items():
    assert hashlib.sha256((repo / source).read_bytes()).hexdigest() == expected, source
for source, expected in manifest['output_sha256'].items():
    assert hashlib.sha256((OUTPUT / source).read_bytes()).hexdigest() == expected, source
pdf = OUTPUT / 'net_validated_benchmarks.pdf'
xml = subprocess.check_output(['pdftotext', '-bbox', str(pdf), '-'])
root = ET.fromstring(xml)
ns = {'x': 'http://www.w3.org/1999/xhtml'}
pages = root.findall('.//x:page', ns)
assert len(pages) == 11
for page in pages:
    width = float(page.attrib['width'])
    height = float(page.attrib['height'])
    for word in page.findall('.//x:word', ns):
        assert 0 <= float(word.attrib['xMin']) <= float(word.attrib['xMax']) <= width
        assert 0 <= float(word.attrib['yMin']) <= float(word.attrib['yMax']) <= height
catalog = json.loads((OUTPUT / 'data/figure_catalog.json').read_text())
assert len(catalog) == 8
for figure in catalog:
    for suffix in ['png', 'svg', 'pdf']:
        assert (OUTPUT / 'figures' / f'{figure["id"]}.{suffix}').stat().st_size > 1000
result = dict(status='passed', measured_trials=trials, statistic_checks=checks,
              pages=len(pages), standalone_figures=len(catalog),
              source_hashes='matched', output_hashes='matched',
              pdf_text_within_page=True,
              scientific_admission=manifest['scientific_admission'], eligible_for_primary_results=manifest['eligible_for_primary_results'],
              ordering_argument='no universal proof claimed; empirical benchmark admitted')
(OUTPUT / 'data/review.json').write_text(json.dumps(result, indent=2) + '\n')
print(json.dumps(result, indent=2))
