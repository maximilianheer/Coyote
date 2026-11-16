"""Deterministic analysis and standard figures from eligible benchmark sessions."""

import argparse
import csv
from datetime import datetime
import json
import os
from pathlib import Path
import textwrap

os.environ.setdefault('MPLCONFIGDIR', '/tmp/benchctl-matplotlib')
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
import numpy as np
import yaml

from bench_common import hashes, read, sha, validate_trials, validation_labels, verify
from benchctl import verify_session
from runner import save


def collection_file(attempt):
    # Adapters may retain native raw files beside their normalized stage output.
    # Select the declared collection stage, whose request and trials are both
    # covered by the accepted session's evidence manifest.
    stages = [path.parent for path in attempt.glob('*/request.json')
              if read(path).get('stage') == 'collect']
    if len(stages) != 1:
        raise ValueError('Expected exactly one collection stage per accepted session')
    output = stages[0] / 'trials.jsonl'
    if not output.is_file():
        raise ValueError('Accepted collection stage has no normalized trials')
    return output


def analyze(run):
    spec = verify(run)
    state = read(run / 'state.json')
    rows = []
    evidence = {}
    for session in state['sessions']:
        if session['status'] != 'passed':
            raise ValueError('Report requires all scheduled sessions to pass')
        attempt = run / session['attempts'][-1]
        verify_session(attempt)
        collected = collection_file(attempt)
        trials = [json.loads(line) for line in collected.read_text().splitlines()]
        variant = next(v for v in spec['variants'] if v['id'] == session['variant'])
        validate_trials(trials, spec, variant, spec['inputs'], session['round'], attempt.name)
        evidence[str(attempt / 'evidence.json')] = sha(attempt / 'evidence.json')
        for row in trials:
            row.update(source=str(collected), session=session['id'])
            if not row['warmup']:
                rows.append(row)
    groups = {}
    for row in rows:
        for name, value in row['metrics'].items():
            if name not in spec['metrics'] or value is None:
                continue
            for round_id in [row['round'], 'pooled']:
                key = (row['variant'], row['input'], name, str(round_id))
                groups.setdefault(key, []).append(value)
    statistics = []
    for (variant, workload, metric, round_id), values in sorted(groups.items()):
        statistics.append({'variant': variant, 'input': workload, 'metric': metric,
                           'round': round_id, 'count': len(values),
                           'median': float(np.median(values)),
                           'p95': float(np.percentile(values, 95)),
                           'min': float(min(values)), 'max': float(max(values)),
                           'unit': spec['metrics'][metric]['unit']})
    return spec, rows, statistics, evidence


def report(run, output, recipe_path=None):
    spec, rows, stats, evidence = analyze(run)
    labels_status = validation_labels(run)
    skipped = labels_status.get('validation_status') == 'not_run'
    if labels_status.get('admission_decision'):
        evidence[labels_status['admission_decision']] = labels_status['admission_decision_sha256']
        # Export current labels while preserving original raw qualification facts.
        for row in rows:
            row['recorded_scientific_admission'] = row.get('scientific_admission')
            row.update(labels_status)
    output.mkdir(parents=True, exist_ok=True)
    data = output / 'data'
    figures = output / 'figures'
    data.mkdir()
    figures.mkdir()
    save(data / 'trials.json', rows)
    save(data / 'statistics.json', stats)
    with (data / 'statistics.csv').open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(stats[0]))
        writer.writeheader()
        writer.writerows(stats)
    with (data / 'trials.csv').open('w', newline='') as stream:
        fields = ['trial_id', 'variant', 'input', 'round', 'attempt', 'session', 'source']
        writer = csv.DictWriter(stream, fieldnames=fields + list(spec['metrics']))
        writer.writeheader()
        for row in rows:
            writer.writerow(dict({k: row[k] for k in fields}, **row['metrics']))
    recipes = spec['report']['recipes']
    if recipe_path:
        # Report revisions can change presentation only; experiment metrics
        # and selected trials remain sealed and are revalidated above.
        recipes = yaml.safe_load(recipe_path.read_text())['recipes']
        (output / 'recipe.yaml').write_bytes(recipe_path.read_bytes())
    save(output / 'report_definition.json', {'recipes': recipes,
                                            **labels_status,
                                            'scientific_admission': labels_status['scientific_admission'],
                                            'experiment_sha256': sha(run / 'definition.json'),
                                            'renderer_sha256': sha(Path(__file__)),
                                            'numpy': np.__version__,
                                            'matplotlib': matplotlib.__version__})
    labels = {v['id']: v['label'] for v in spec['variants']}
    cases = [w['id'] for w in spec['inputs']]
    variants = list(labels)
    primary = spec['report']['primary_metric']
    index = {(s['variant'], s['input'], s['metric'], s['round']): s for s in stats}
    catalog = []
    representatives = []
    pdf = PdfPages(output / 'report.pdf')

    def export(fig, name):
        if labels_status['scientific_admission'] == 'provisional':
            disclosure = 'PROVISIONAL — NOT ADMITTED TO PRIMARY RESULTS'
            if skipped:
                disclosure += ' — VALIDATION NOT RUN'
            fig.text(0.5, 0.01, disclosure,
                     ha='center', fontsize=9, color='darkred')
            fig.tight_layout(rect=(0, 0.04, 1, 1))
        else:
            fig.tight_layout()
        for extension in ['png', 'svg', 'pdf']:
            fig.savefig(figures / f'{name}.{extension}', dpi=160, bbox_inches='tight')
        pdf.savefig(fig, bbox_inches='tight')
        plt.close(fig)
        catalog.append(name)

    def text_page(title, lines):
        wrapped = []
        for line in lines:
            wrapped.extend(textwrap.wrap(str(line), 105) or [''])
        for start in range(0, len(wrapped), 42):
            fig = plt.figure(figsize=(11.7, 8.3))
            fig.suptitle(title, fontsize=17)
            fig.text(0.05, 0.91, '\n'.join(wrapped[start:start + 42]),
                     va='top', fontsize=10, linespacing=1.45)
            pdf.savefig(fig)
            plt.close(fig)

    def bars(metric, title, name, denominator=None):
        definition = spec['metrics'][metric]
        fig, ax = plt.subplots(figsize=(11, 5))
        width = 0.8 / len(variants)
        for position, variant in enumerate(variants):
            values = [index.get((variant, case, metric, 'pooled')) for case in cases]
            medians = [v['median'] if v else np.nan for v in values]
            p95 = [v['p95'] if v else np.nan for v in values]
            x = np.arange(len(cases)) + (position - (len(variants) - 1) / 2) * width
            artist = ax.bar(x, medians, width, label=labels[variant])
            ax.bar_label(artist, fmt='%.3g', fontsize=7, padding=3)
            ax.scatter(x, p95, marker='_', color='black', s=65)
        ax.set(xticks=np.arange(len(cases)), xticklabels=cases,
               ylabel=definition['unit'], title=title)
        ax.set_title(title, pad=28)
        ax.tick_params(axis='x', labelrotation=20)
        ax.margins(y=0.2)
        ax.legend(fontsize=8)
        ax.text(0.01, 1.01, 'Bars: median; black marks: p95; missing values omitted',
                transform=ax.transAxes, fontsize=8)
        if denominator:
            ax.secondary_yaxis('right', functions=(lambda x: 100 * x / denominator,
                                                   lambda x: x * denominator / 100)).set_ylabel('Utilization (%)')
        export(fig, name)

    created = datetime.now().astimezone().isoformat()
    scope = spec['metrics'][primary]
    provisional = labels_status['scientific_admission'] == 'provisional'
    if provisional:
        text_page('PROVISIONAL — NOT ADMITTED TO PRIMARY RESULTS', [
            spec['report']['waiver_reason'],
            ('Admission and numerical validation: skipped_by_user; validation_status=not_run.'
             if skipped else 'Validation scope is recorded in the session receipts.'),
            'Collection was authorized before the outstanding qualification was resolved.',
            'Passing operational checks or report review does not lift this provisional status.',
            'Later scientific admission requires a separate explicit decision using the correctness evidence.',
        ])
    diagnostic = primary == 'validation_wall_seconds'
    session_label = 'programming session' if any('image' in v for v in spec['variants']) else 'execution session'
    primary_title = 'GPU validation suite duration' if diagnostic else 'verdict latency'
    limitation = ('One session cannot establish repeatability.'
                  if spec['protocol']['rounds'] == 1 else 'Independent session comparisons are shown below.')
    if skipped:
        policy_description = 'User-authorized collection: admission, smoke and numerical validation were skipped.'
    elif spec.get('execution_policy') == 'iterative':
        policy_description = ('Iterative: short correctness smoke and per-trial checks; exhaustive admission, '
                              'fault injection and separate protocol/trace audits are deferred, not claimed passed.')
    else:
        policy_description = 'Strict adapter qualification policy.'
    text_page(spec['name'] + ' — benchmark report', [
        'Created: ' + created, 'Run: ' + str(run),
        'Revision: ' + spec['revision'],
        (read(Path(labels_status['admission_decision']))['reason']
         if labels_status.get('admission_decision') else spec['purpose']),
        'Primary metric: ' + primary,
        f"Scope: {scope['start']} → {scope['end']}; input residency: {scope['residency']}",
        'Simulation: ' + str(spec['environment']['simulation']),
        'Required environment: ' + json.dumps(spec['environment']),
        'Protocol: ' + json.dumps(spec['protocol']),
        'Execution policy: ' + spec.get('execution_policy', 'strict'),
        policy_description,
        f'Accepted measured calls: {len(rows)}. Warmups excluded.',
        ('Collection and cleanup receipts passed; output correctness was not validated.'
         if skipped else 'Adapter checks and collection validation passed for each accepted ' + session_label + '.'),
        limitation,
        ('GPU-only qualification: no FPGA programming, FPGA DMA or integrated board admission. '
         'The duration includes compilation and validation, not inference latency.'
         if diagnostic else 'Hardware qualification scope is defined by the adapter and recorded evidence.'),
        'Partial failed attempts are retained in the run and excluded from primary aggregation.',
        ('Structural report checks passed; numerical validation was not run. Visual review remains pending.'
         if skipped else 'Automated numerical checks passed. Human/agent visual review remains pending.'),
        'Activity intervals may overlap. They are never summed automatically.',
    ])
    bars(primary, spec['name'] + ' — ' + primary_title, '01_latency')
    baseline = spec['report'].get('baseline')
    speedups = []
    if baseline and len(variants) > 1:
        fig, ax = plt.subplots(figsize=(11, 5))
        candidates = [v for v in variants if v != baseline]
        width = 0.8 / len(candidates)
        for position, variant in enumerate(candidates):
            ratios = []
            for case in cases:
                original = index[(baseline, case, primary, 'pooled')]['median']
                candidate = index[(variant, case, primary, 'pooled')]['median']
                if original <= 0 or candidate <= 0:
                    raise ValueError('Speedup requires positive latency')
                ratio = original / candidate
                ratios.append(ratio)
                speedups.append({'baseline': baseline, 'candidate': variant,
                                 'input': case, 'ratio': ratio})
            x = np.arange(len(cases)) + (position - (len(candidates) - 1) / 2) * width
            bars_artist = ax.bar(x, ratios, width, label=labels[variant])
            ax.bar_label(bars_artist, fmt='%.2fx', padding=3)
        ax.axhline(1, color='black', linestyle='--')
        ax.set(xticks=np.arange(len(cases)), xticklabels=cases,
               ylabel=f'{labels[baseline]} latency / candidate latency',
               title=spec['name'] + ' — latency speedup')
        ax.margins(y=0.2)
        ax.legend()
        export(fig, '02_speedup')
    save(data / 'speedups.json', speedups)
    fig, ax = plt.subplots(figsize=(11, 5))
    variation = []
    for variant in variants:
        for case in cases:
            points = [index[(variant, case, primary, str(r))]['median']
                      for r in range(1, spec['protocol']['rounds'] + 1)]
            ax.plot(range(1, len(points) + 1), points, 'o-', label=f'{labels[variant]} / {case}')
            variation.append({'variant': variant, 'input': case, 'session_medians': points,
                              'range_percent_of_min': 100 * (max(points) - min(points)) / min(points)
                              if min(points) > 0 else None})
    ax.set(xlabel='Independent ' + session_label + ' round', ylabel=scope['unit'],
           title=spec['name'] + ' — between-session variation')
    if spec['protocol']['rounds'] == 1:
        ax.text(0.02, 0.03, limitation, transform=ax.transAxes, fontsize=9)
    ax.legend(fontsize=7, loc='best')
    export(fig, '03_sessions')
    save(data / 'repeatability.json', variation)
    fig, ax = plt.subplots(figsize=(11, 5))
    for variant in variants:
        for case in cases:
            values = sorted(row['metrics'][primary] for row in rows
                            if row['variant'] == variant and row['input'] == case)
            ax.step(values, np.arange(1, len(values) + 1) / len(values),
                    marker='o' if len(values) == 1 else None,
                    label=f'{labels[variant]} / {case}')
    ax.set(xlabel=scope['unit'], ylabel='Cumulative fraction',
           title=spec['name'] + ' — observed primary-metric values')
    if len(rows) == len(variants) * len(cases):
        ax.text(0.02, 0.03, 'One observation per group; insufficient for a distribution estimate.',
                transform=ax.transAxes, fontsize=9)
    ax.legend(fontsize=7)
    export(fig, '04_distributions')
    for number, recipe in enumerate(recipes):
        kind = recipe['kind']
        if kind in ['metric_bars', 'resources']:
            metric = recipe['metric']
            if metric not in spec['metrics']:
                raise ValueError('Recipe references unknown metric')
            capacity = recipe.get('capacity') if kind == 'resources' else None
            if kind == 'resources' and (not isinstance(capacity, (int, float)) or capacity <= 0):
                raise ValueError('Resources recipe requires positive device capacity')
            bars(metric, recipe['title'], f'custom_{number:02d}', capacity)
        elif kind == 'timeline':
            selected = [row for row in rows if row['variant'] == recipe['variant']
                        and row['input'] == recipe['input']]
            median = np.median([row['metrics'][primary] for row in selected])
            row = min(selected, key=lambda item: abs(item['metrics'][primary] - median))
            representatives.append({'figure': f'custom_{number:02d}',
                                    'trial_id': row['trial_id'], 'source': row['source']})
            intervals = row['raw']['intervals']
            if row['raw'].get('interval_unit') != recipe['unit']:
                raise ValueError('Timeline unit does not match recorded intervals')
            fig, ax = plt.subplots(figsize=(11, 5))
            for number_lane, lane in enumerate(intervals):
                if lane['end'] < lane['start']:
                    raise ValueError('Invalid activity interval')
                ax.barh(number_lane, lane['end'] - lane['start'], left=lane['start'])
            ax.set(yticks=range(len(intervals)), yticklabels=[i['label'] for i in intervals],
                   xlabel=recipe['unit'], title=recipe['title'])
            ax.set_title(recipe['title'], pad=28)
            ax.text(0, 1.01, f'Measured trial nearest median; round {row["round"]}; intervals may overlap',
                    transform=ax.transAxes, fontsize=8)
            export(fig, f'custom_{number:02d}')
        else:
            raise ValueError('Unknown plot recipe: ' + kind)
    text_page('Provenance and interpretation', [
        'Experiment definition SHA256: ' + sha(run / 'definition.json'),
        'Measurement time and native timestamps are retained in data/trials.json.',
        'Each statistics row retains its session, input, variant, metric and unit.',
        'Pooled statistics use the same measured count in each session.',
        'Between-session differences are disclosed, not used to select faster samples.',
        *[f'{path}: {digest}' for path, digest in evidence.items()],
    ])
    pdf.close()
    save(data / 'review.json', {'automated': 'passed', 'visual': 'pending',
                              'execution_policy': spec.get('execution_policy', 'strict'),
                              'accepted_trials': len(rows), 'figures': catalog,
                              'execution': 'passed',
                              'repeatability': 'reported_not_thresholded',
                              **labels_status})
    save(data / 'evidence_manifest.json', evidence)
    save(data / 'representative_trials.json', representatives)
    (output / 'README.md').write_text(
        f'# {spec["name"]}\n\nCreated {created}.\n\n'
        '[Report](report.pdf), [automated review](data/review.json).\n\n'
        + ('PROVISIONAL; validation_status=not_run; qualification=skipped_by_user; '
           'eligible_for_primary_results=false.\n\n' if skipped else '') +
        'Visual review is pending. Raw measurements remain in the linked run.\n')
    manifest = hashes(output)
    manifest.pop('generation.log', None)  # The invoking process still owns this log.
    save(output / 'manifest.json', manifest)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('run', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--recipe', type=Path)
    args = parser.parse_args()
    report(args.run, args.output, args.recipe)
