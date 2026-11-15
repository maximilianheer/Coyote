#!/usr/bin/env python3
"""Compare accepted NET and HBM measurements without changing timing scopes."""
import csv
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import zipfile

os.environ.setdefault('MPLCONFIGDIR', '/tmp/net_comparison_matplotlib')
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch
import numpy as np

REPO = next(path for path in Path(__file__).resolve().parents if (path / 'MEMORY.md').exists())
OUTPUT = Path(__file__).resolve().parent
RUN = REPO / 'hls4ml/optimize/runs/net_benchmark_20261109_235616'
HBM_RUN = REPO / 'hls4ml/optimize/runs/hbm_benchmark_20261108'
HBM_REPORT = REPO / 'hls4ml/optimize/reports/optimizations/2026-11-08_hbm_resident_verdict'
REFERENCE = REPO / 'hls4ml/optimize/reports/optimizations/2026-10-22_gpu_opt_xla_concretefunction/data/real_inputs.json'

# Reuse the established report layout and exports. Its archived source is hashed
# in this report's evidence manifest and is never edited by this generator.
spec = importlib.util.spec_from_file_location('archived_hbm_report', HBM_REPORT / 'build_report.py')
layout = importlib.util.module_from_spec(spec)
spec.loader.exec_module(layout)
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.platypus import SimpleDocTemplate, PageBreak
from reportlab.lib.pagesizes import A4

COLORS = ['#2878B5', '#35A175', '#E98A25']
LABELS = ['NET FPGA · OPT_12', 'HBM FPGA · OPT_10', 'HBM GPU_P2P · OPT_11']
CAPACITIES = dict(LUT=1303680, FF=2607360, BRAM_tiles=2016, DSP=9024, URAM=960)


def read(path):
    return json.loads(path.read_text())


def lines(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def write(path, value):
    path.write_text(json.dumps(value, indent=2) + '\n')


class Comparison(layout.Report):
    def __init__(self):
        self.output = OUTPUT
        self.figures = OUTPUT / 'figures'
        self.story = []
        self.catalog = []
        self.styles = getSampleStyleSheet()
        self.styles.add(ParagraphStyle('CaptionSmall', parent=self.styles['BodyText'],
                                       fontSize=9, leading=12, spaceAfter=8))
        self.styles['BodyText'].fontSize = 10
        self.styles['BodyText'].leading = 14
        self.real = read(REFERENCE)
        self.real_cases = [item['case_id'] for item in self.real]
        self.net_stats = {row['case_id']: row for row in read(RUN / 'analysis/statistics.json')
                          if row['session'] == 'pooled' and row['variant'] == 12}
        self.old_stats = {(row['variant'], row['case_id']): row for row in read(HBM_REPORT / 'data/statistics.json')}
        self.old_trials = read(HBM_REPORT / 'data/trial_events.json')
        self.opt16 = read(RUN / 'opt16_summary.json')
        self.net_summary = read(RUN / 'net_summary.json')
        self.inputs = {item['id']: item for item in read(HBM_RUN / 'opt10_main/manifest.json')}
        net_manifest = read(RUN / 'opt12_A_main_01/manifest.json')
        gpu_manifest = {item['id']: item for item in read(HBM_RUN / 'opt11_main_02/manifest.json')}
        for item in net_manifest:
            for manifest in [self.inputs, gpu_manifest]:
                assert item['sha256'] == manifest[item['id']]['sha256']
                assert item['bytes'] == manifest[item['id']]['bytes']
        assert len(net_manifest) == 12
        assert self.opt16['status'] == 'complete'
        assert self.net_summary['primary_samples'] == 4800
        assert read(RUN / 'restore_opt12_smoke/status.json')['status'] == 'passed'
        plt.rcParams.update({'font.size': 10, 'axes.spines.top': False,
                             'axes.spines.right': False, 'svg.fonttype': 'none',
                             'pdf.fonttype': 42, 'axes.titleweight': 'bold'})
        self.export_data()

    def metric(self, variant, case, stat='median'):
        if variant == 0:
            return self.net_stats[case]['verdict_ms_' + stat]
        key = 'FPGA_HLS4ML' if variant == 1 else 'GPU_P2P'
        return self.old_stats[key, case]['metrics']['verdict_ms'][stat]

    def old_range(self, case):
        values = [self.old_stats[name, case]['metrics']['verdict_ms']['median']
                  for name in ['FPGA_HLS4ML', 'FPGA closing', 'FPGA program 3']]
        return min(values), max(values)

    def labels(self, cases):
        names = {item['case_id']: item['id'] for item in self.real}
        return [f"{names.get(case, '')}\n{self.inputs[case]['bytes'] / 2**20:.2f} MiB" for case in cases]

    def export_data(self):
        rows = []
        for case in sorted(self.net_stats, key=lambda item: self.inputs[item]['bytes']):
            for variant, label in enumerate(LABELS):
                row = dict(case_id=case, input_bytes=self.inputs[case]['bytes'],
                           input_sha256=self.inputs[case]['sha256'], variant=label,
                           measured_trials=400 if variant == 0 else 200,
                           verdict_median_ms=self.metric(variant, case),
                           verdict_p95_ms=self.metric(variant, case, 'p95'),
                           timing_origin='first accepted network payload' if variant == 0 else 'accepted HBM arm')
                rows.append(row)
        write(OUTPUT / 'data/comparison.json', rows)
        with (OUTPUT / 'data/comparison.csv').open('w') as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        self.comparison = rows

    def overview(self):
        self.text('NET FPGA, HBM FPGA and HBM GPU_P2P', 'Title')
        self.text('Report created 10 November 2026. NET / OPT_16 measurements: 9–10 November; historical HBM measurements: 8 November 2026.', 'CaptionSmall')
        self.text('The same 12 input byte sequences are compared across three deployment paths. NET FPGA inspects incoming RoCE traffic while storing the complete input in HBM. The HBM variants start after the complete input has already been placed in HBM. All endpoints are the verdict event captured at the FPGA.')
        self.table([['Variant', 'Timed origin; application / HBM clock', 'Evidence'],
                    [LABELS[0], 'First accepted application payload; 200 / 350 MHz', '2 programs; 4,800 primary trials; 760 aligned admission calls'],
                    [LABELS[1], 'Accepted arm, input resident in HBM; 250 / 450 MHz', 'Historical initial program; 2,400 primary trials; 520 admission calls'],
                    [LABELS[2], 'Accepted arm, input resident in HBM; 250 / 450 MHz', 'Historical 2,400 primary trials; 520 admission calls']], [135, 200, 160])
        fig, axes = plt.subplots(3, 1, figsize=(10.4, 4.2))
        paths = [
            ['Host + 100GbE NIC', 'FPGA RoCE ingress\nTIMING START', 'Ring: store + preprocess', 'Streaming CNN\nFPGA verdict'],
            ['HBM: full input resident', 'Arm\nTIMING START', 'Selective gather\n+ preprocessing', 'Streaming CNN\nFPGA verdict'],
            ['HBM: full input resident', 'Arm\nTIMING START', 'HBM → PCIe P2P\nMI210 GPU0', 'R06 FP32 + mailbox\nFPGA polls verdict'],
        ]
        for index, (ax, labels) in enumerate(zip(axes, paths)):
            ax.set_xlim(0, 10)
            ax.set_ylim(0, 1)
            ax.axis('off')
            for n, label in enumerate(labels):
                x = n * 2.55
                ax.add_patch(FancyBboxPatch((x, 0.12), 2.25, .66, boxstyle='round,pad=0.04',
                                           facecolor=COLORS[index], alpha=.15, edgecolor=COLORS[index]))
                ax.text(x + 1.125, .45, label, ha='center', va='center', fontsize=9)
                if n < 3:
                    ax.annotate('', (x + 2.5, .45), (x + 2.29, .45), arrowprops={'arrowstyle': '->'})
        self.figure('01_deployment_paths', fig, '1 · Three deployment paths; different input residency',
                    'U55C device2 (81:00.0); MI210 GPU0 (03:00.0); ConnectX-5 data1 (61:00.0), 100 GbE. '
                    'The host supplies NIC traffic or emulates the integrated CPU that preloads HBM; no embedded CPU or PR enforcement is implemented. '
                    'GPU inference is host dispatched, optimized with XLA compilation + ConcreteFunction FP32. '
                    'File access, HBM preload, compilation and warmup are outside these intervals.', page=False)

    def latency_plot(self, cases, number, filename, title):
        fig, ax = plt.subplots(figsize=(10.4, 5.2))
        x = np.arange(len(cases))
        for variant in range(3):
            offset = (variant - 1) * .26
            medians = [self.metric(variant, case) for case in cases]
            p95 = [self.metric(variant, case, 'p95') for case in cases]
            bars = ax.bar(x + offset, medians, .245, color=COLORS[variant], label=LABELS[variant])
            ax.scatter(x + offset, p95, marker='_', color='black', s=70, zorder=4)
            ax.bar_label(bars, labels=[f'{value:.2f}' for value in medians], padding=6, fontsize=8, rotation=90)
        for index, case in enumerate(cases):
            low, high = self.old_range(case)
            ax.plot([index, index], [low, high], color='#153C2D', lw=2.2, zorder=5)
            ax.scatter([index, index], [low, high], s=16, marker='o', facecolors='white', edgecolors='#153C2D', zorder=6)
        ax.plot([], [], color='black', marker='_', linestyle='', label='p95')
        ax.plot([], [], color='#153C2D', marker='o', markerfacecolor='white', label='OPT_10 program-state range')
        ax.set_xticks(x, self.labels(cases))
        ax.set_ylabel('Deployment-specific start → FPGA verdict (ms)')
        ax.set_ylim(0, max(self.metric(v, c, 'p95') for v in range(3) for c in cases) * 1.27)
        ax.legend(fontsize=8, ncol=2, loc='upper left')
        ax.grid(axis='y', alpha=.2)
        self.figure(filename, fig, f'{number} · {title}',
                    'Bars: median; black ticks: p95. NET pools 200 measured trials from each of two independently programmed rounds; '
                    'HBM bars retain the 200-trial historical primary program. Green ranges show the medians of three OPT_10 programming states '
                    '(200 / 200 / 20 trials), not confidence intervals. NET starts at first accepted payload; HBM starts at accepted arm with input already resident. '
                    'This compares deployment paths, not isolated accelerator speed or equal-start network delivery.')

    def speedup(self):
        cases = self.real_cases
        x = np.arange(len(cases))
        fig, ax = plt.subplots(figsize=(10.4, 4.7))
        ratios = []
        for variant, offset in [(0, -.18), (1, .18)]:
            values = [self.metric(2, case) / self.metric(variant, case) for case in cases]
            ratios.append(values)
            bars = ax.bar(x + offset, values, .34, color=COLORS[variant], label=LABELS[variant])
            ax.bar_label(bars, labels=[f'{value:.2f}×' for value in values], padding=5, fontsize=9)
        for index, case in enumerate(cases):
            lo, hi = self.old_range(case)
            ax.plot([index + .18] * 2, [self.metric(2, case) / hi, self.metric(2, case) / lo], color='black', lw=1.5)
        ax.axhline(1, color='black', ls='--', label='Equal elapsed verdict time')
        ax.set_xticks(x, self.labels(cases))
        ax.set_ylabel('HBM GPU_P2P median / FPGA-path median')
        ax.set_ylim(0, max(max(values) for values in ratios) * 1.25)
        ax.legend(fontsize=9)
        ax.grid(axis='y', alpha=.2)
        self.figure('03_real_speedup', fig, '3 · Verdict-time ratios relative to HBM GPU_P2P',
                    'Above 1×: the FPGA path has a shorter timed interval. Below 1×: HBM GPU_P2P is shorter. '
                    'The blue ratios include NET payload reception; the green ratios start with the input in HBM. '
                    'They are ratios of the declared deployment intervals, not an inference-only speedup. '
                    'Black ranges retain the historical OPT_10 programming-state sensitivity.')
        net_wins = [self.real[i]['id'] for i, value in enumerate(ratios[0]) if value > 1]
        hbm_wins = [self.real[i]['id'] for i, value in enumerate(ratios[1]) if value > 1]
        self.text('In the primary measurements, NET FPGA has a shorter timed verdict interval than HBM GPU_P2P for ' + ', '.join(net_wins) + '. HBM FPGA has a shorter interval for ' + ', '.join(hbm_wins) + '.')

    def timelines(self):
        case = 'real_55676772'
        fig, axes = plt.subplots(3, 1, figsize=(10.4, 6.1), sharex=True)
        selected = []
        net_rows = []
        for session in ['A', 'B']:
            for row in lines(RUN / f'opt12_{session}_main_01/trials.jsonl'):
                if row['case_id'] == case and not row['warmup']:
                    net_rows.append(row)
        # The per-trial calibrated NET record supplies its own clock scale.
        with (RUN / 'analysis/trial_events.csv').open() as stream:
            derived = {int(row['trial']): row for row in csv.DictReader(stream)}
        nrow = min(net_rows, key=lambda row: abs(float(derived[row['trial']]['verdict_ms']) - self.metric(0, case)))
        tick = float(derived[nrow['trial']]['clock_ns']) / 1e6
        origin = nrow['csr_18']
        net_events = [(name, (nrow[f'csr_{a}'] - origin) * tick, (nrow[f'csr_{b}'] - origin) * tick)
                      for name, a, b in [('Payload reception', 18, 19), ('HBM store stream', 26, 27),
                                         ('Preprocessed pixels', 20, 21), ('CNN input stream', 22, 23)]]
        net_events.append(('Final CNN tail', (nrow['csr_23'] - origin) * tick, (nrow['csr_24'] - origin) * tick))
        selected.append(dict(variant=LABELS[0], trial=nrow['trial'], session=nrow['session'], events=net_events))
        for index, name in [(1, 'FPGA_HLS4ML'), (2, 'GPU_P2P')]:
            rows = [row for row in self.old_trials if row['variant'] == name and row['case_id'] == case]
            row = min(rows, key=lambda value: abs(value['verdict_ms'] - self.metric(index, case)))
            if index == 1:
                events = [('HBM return stream', row['hbm_return_start_ms'], row['hbm_return_end_ms']),
                          ('Preprocessed pixels', row['pixel_start_ms'], row['pixel_end_ms']),
                          ('CNN input stream', row['cnn_start_ms'], row['cnn_end_ms']),
                          ('Final CNN tail', row['cnn_end_ms'], row['verdict_ms'])]
            else:
                events = [('HBM → GPU stream', row['gpu_forward_start_ms'], row['gpu_forward_end_ms']),
                          ('GPU framework work', row['gpu_framework_begin_ms'], row['gpu_framework_end_ms']),
                          ('Autonomous polling', row['poll_request_start_ms'], row['verdict_ms'])]
            selected.append(dict(variant=LABELS[index], trial=row['trial'], source=row['source'], events=events))
        for index, (ax, item) in enumerate(zip(axes, selected)):
            for y, (label, begin, end) in enumerate(item['events']):
                assert end >= begin >= 0
                ax.barh(y, end - begin, left=begin, height=.55, color=COLORS[index])
            ax.set_yticks(range(len(item['events'])), [event[0] for event in item['events']], fontsize=9)
            ax.invert_yaxis()
            verdict = max(event[2] for event in item['events'])
            ax.axvline(verdict, color='black', ls='--', lw=1)
            ax.text(verdict + .08, .4, f'{verdict:.3f} ms', fontsize=9)
            ax.set_title(item['variant'], loc='left', fontsize=11)
            ax.grid(axis='x', alpha=.2)
        axes[-1].set_xlabel('Elapsed time from each path’s declared origin (ms)')
        axes[-1].set_xlim(0, 9.1)
        write(OUTPUT / 'data/representative_timelines.json', selected)
        self.figure('04_overlap_timelines', fig, '4 · R8 (53.10 MiB): observed work and overlap',
                    'Each panel uses one actual trial nearest its path’s median. Lanes overlap and must not be summed. '
                    'CNN input span is the time over which pixels enter the CNN, not isolated CNN compute time. '
                    'GPU framework work includes CPU dispatch, preprocessing, inference and synchronization; it is not a kernel-only span. '
                    'Polling overlaps framework work. Host clock events use the archived affine mapping; network lanes use FPGA ticks. '
                    'Dashed line: verdict available at FPGA. Full successful drain was checked separately.')

    def transport(self):
        cases = self.real_cases
        x = np.arange(len(cases))
        fig, axes = plt.subplots(2, 1, figsize=(10.4, 6.1), sharex=True)
        transport = []
        for variant in range(3):
            payloads, rates = [], []
            for case in cases:
                if variant == 0:
                    payload = self.inputs[case]['bytes']
                    rate = self.net_stats[case]['received_payload_GB_s_median']
                else:
                    name = 'FPGA_HLS4ML' if variant == 1 else 'GPU_P2P'
                    rows = [row for row in self.old_trials if row['variant'] == name and row['case_id'] == case]
                    payload = float(np.median([row['requested_hbm_bytes'] for row in rows]))
                    rate = float(np.median([row['hbm_return_requested_GBps'] for row in rows]))
                payloads.append(payload / 2**20)
                rates.append(rate)
                transport.append(dict(variant=LABELS[variant], case_id=case, measured_payload_bytes=payload, payload_GB_s=rate))
            axes[0].bar(x + (variant - 1) * .26, payloads, .245, label=LABELS[variant], color=COLORS[variant])
            axes[1].plot(x, rates, 'o-', label=LABELS[variant], color=COLORS[variant])
        axes[0].set_ylabel('Payload used by measured path (MiB)')
        axes[0].legend(fontsize=9)
        axes[1].set_ylabel('Measured payload rate (GB/s)')
        axes[1].set_xticks(x, self.labels(cases))
        for ax in axes:
            ax.grid(axis='y', alpha=.2)
        write(OUTPUT / 'data/transport.json', transport)
        self.figure('05_transport', fig, '5 · Full-stream reception versus selective HBM reads',
                    'NET rate = complete raw bytes / first-to-last accepted application payload interval. '
                    'HBM rate = requested payload bytes / first-to-last HBM return interval. These are interface payload rates, '
                    'not physical HBM-wire bandwidth or link-capacity measurements. All real OPT_10 cases request 4 MiB, '
                    'while NET and GPU process the entire raw input. Small NET inputs are backpressured by the streaming checker; '
                    'large NET inputs reach about 9.5 GB/s. Smaller transfer volume alone does not remove individual-read overhead.')

    def resource_plot(self):
        old = read(HBM_REPORT / 'data/resources.json')
        resources = [None, old['OPT_10 (HBM FPGA)'], old['OPT_11 (HBM GPU)']]
        path = REPO / 'hls4ml/optimize/runs/hbm_network_20261107/OPT_12_NET_STREAMING/attempt_07/build/reports/shell_utilization_hierarchical.rpt'
        net = dict(source=str(path), sha256=hashlib.sha256(path.read_bytes()).hexdigest())
        for line in path.read_text().splitlines():
            cells = [cell.strip() for cell in line.split('|')[1:-1]]
            if cells and cells[0] in ['cyt_top', 'inst_user_wrapper_0']:
                values = dict(LUT=int(cells[4]), FF=int(cells[8]),
                              BRAM_tiles=int(cells[9]) + int(cells[10]) / 2,
                              URAM=int(cells[11]), DSP=int(cells[12]))
                net['full' if cells[0] == 'cyt_top' else 'wrapper'] = values
        assert set(net) >= {'full', 'wrapper'}
        resources[0] = net
        write(OUTPUT / 'data/resources.json', dict(zip(LABELS, resources)))
        fig, axes = plt.subplots(2, 3, figsize=(11.2, 6.5))
        for ax, (key, capacity) in zip(axes.flat, CAPACITIES.items()):
            values = [item['full'][key] for item in resources]
            bars = ax.bar(range(3), values, color=COLORS)
            ax.set_title(key.replace('_', ' '), fontsize=11)
            ax.set_xticks(range(3), ['NET\nFPGA', 'HBM\nFPGA', 'HBM\nGPU'])
            ax.set_ylabel('Routed full-design count')
            top = max(values) * 1.3 or 1
            ax.set_ylim(0, top)
            right = ax.secondary_yaxis('right', functions=(lambda count, c=capacity: count / c * 100,
                                                           lambda pct, c=capacity: pct * c / 100))
            right.set_ylabel('U55C utilization (%)', fontsize=8)
            for bar, value in zip(bars, values):
                ax.text(bar.get_x() + bar.get_width()/2, value + top*.02,
                        f'{value:g}\n({value/capacity*100:.1f}%)', ha='center', fontsize=8)
            ax.grid(axis='y', alpha=.2)
        axes.flat[-1].axis('off')
        axes.flat[-1].text(.05, .85, 'Application / HBM clocks\n\nNET FPGA: 200 / 350 MHz\nHBM FPGA: 250 / 450 MHz\nHBM GPU: 250 / 450 MHz\n\nFull routed shells, including\ntransport and HBM infrastructure.', va='top', fontsize=10)
        self.figure('06_resources', fig, '6 · Routed FPGA resource usage',
                    'Full design counts from the accepted images, with device utilization on the right axes and on each bar. '
                    'GPU_P2P still consumes FPGA resources for HBM transport and autonomous polling; GPU device resources and power are not included. '
                    'BRAM uses 36-Kib tile equivalents. Network-shell overhead and the different clock targets prevent attributing the complete resource difference to the CNN alone.')
        self.table([['Application wrapper', 'LUT', 'FF', 'BRAM', 'DSP', 'URAM']] +
                   [[LABELS[i]] + [f"{resources[i]['wrapper'][key]:g}" for key in CAPACITIES] for i in range(3)],
                   [155, 68, 68, 68, 68, 68])

    def opt16_page(self):
        values = self.opt16['statistics']
        fig, ax = plt.subplots(figsize=(10.4, 4.6))
        x = np.arange(8)
        settings = [32, 64, 128]
        for index, setting in enumerate(settings):
            selected = {row['case_id']: row for row in values if row['session'] == 'pooled' and row['setting'] == setting}
            medians = [selected[case]['verdict_ms_median'] for case in self.real_cases]
            bars = ax.bar(x + (index - 1)*.26, medians, .245, color=COLORS[index], label=f'Window {setting}')
            ax.bar_label(bars, fmt='%.2f', rotation=90, padding=4, fontsize=8)
            ax.scatter(x + (index - 1)*.26, [selected[c]['verdict_ms_p95'] for c in self.real_cases], marker='_', color='black', s=70)
        ax.set_xticks(x, self.labels(self.real_cases))
        ax.set_ylabel('HBM accepted arm → FPGA verdict (ms)')
        ax.set_ylim(0, 3.7)
        ax.legend(ncol=3)
        ax.grid(axis='y', alpha=.2)
        self.figure('08_opt16_windows', fig, '8 · OPT_16: does more outstanding-read capacity help?',
                    'Fresh OPT_16 measurements: windows 32, 64 and 128; two independently programmed rounds, reverse order in round B; '
                    '20 warmups + 200 measurements per input/configuration/round. All 3,120 admission checks and 14,400 primary trials passed. '
                    'Bars pool both rounds; ticks show p95. Native clocks remain 250 MHz application / 450 MHz HBM. '
                    'Increasing the window reached the configured outstanding count but did not materially improve verdict latency.')
        maximum = max(row['drift_percent'] for row in self.opt16['programming_round_drift'])
        self.text(f'Maximum same-setting round-to-round median change: <b>{maximum:.3f}%</b>. '
                  'Within the first programming round, all window-to-window median differences were below 0.03%. '
                  'These counters show that adding concurrency alone did not solve the small-transaction delivery bottleneck. '
                  'The physical source of that bottleneck is not isolated by this experiment. Historical OPT_10 is context, not a fresh control for OPT_16.')

    def appendix(self):
        self.story.append(PageBreak())
        self.text('Appendix · Values, acceptance and provenance', 'Heading1')
        rows = [['Input', 'Raw size (MiB)', 'NET FPGA', 'HBM FPGA', 'HBM GPU_P2P']]
        for item in self.real:
            case = item['case_id']
            rows.append([item['id'], f"{item['input_bytes']/2**20:.2f}"] +
                        [f'{self.metric(v, case):.3f} / {self.metric(v, case, "p95"):.3f}' for v in range(3)])
        self.table(rows, [40, 85, 120, 120, 130])
        self.text('Each latency cell is median / p95 in milliseconds. Use the timing origins on page 1. NET has 400 measured samples per cell; HBM primary bars have 200.', 'CaptionSmall')
        self.text('Qualifications', 'Heading2')
        self.text('• NET admission covers 19 four-byte-aligned cases, including all 12 primary inputs. Seven odd-length cases remain unqualified because native RoCE payload padding reaches the application counters. The separate network-to-HBM diagnostic passed 28 transfers, including odd lengths; that does not qualify the production checker for those lengths.<br/>'
                  '• Historical OPT_10 changed by up to 9.825% across identical-image programming cycles; physical cause unproven. The initial primary results are preserved, with alternative-state ranges shown. Fresh NET round drift is below 0.017%.<br/>'
                  '• NET GPU OPT_13 is excluded: changing-input admission returned stale GPU bytes. RTL simulation confirms two GPU write requests while counting one during frame start. An isolated guard fixes the reproduction; no repaired image or board acceptance exists. Historical HBM GPU OPT_11 is a different, accepted design.<br/>'
                  '• The GPU uses the original FP32 model; FPGA uses the quantized OPT_6 CNN. Each passes its own numerical reference, not mutual score equality. No file-inclusive timing, PR execution, physical HBM-wire bandwidth or power is inferred.')
        self.text('Evidence and reproducibility', 'Heading2')
        self.text('New measurements: runs/net_benchmark_20261109_235616. Historical measurements: runs/hbm_benchmark_20261108. '
                  'Both paths are under hls4ml/optimize. Source hashes and selected image identities are in data/evidence_manifest.json and data/image_identities.json. '
                  'Input SHA-256 identities match across all three primary datasets. The archived HBM report and measurements are unchanged. '
                  'The supplied build_report.py regenerates this PDF and every titled PNG/SVG/PDF figure from the recorded evidence.')
        self.text('The post-reboot campaign completed unaffected hardware measurements, restored OPT_12, and checked it with three further smoke calls. '
                  'An analysis import collision was corrected without recollecting data. OPT_13 and the NET odd-length qualification remain unresolved.')

    def build(self):
        self.overview()
        self.latency_plot(self.real_cases, 2, '02_real_latency', 'Real bitstreams: time until verdict is available at FPGA')
        self.speedup()
        self.timelines()
        self.transport()
        self.resource_plot()
        synthetic = sorted([case for case in self.net_stats if case.startswith('synthetic_')], key=lambda case: self.inputs[case]['bytes'])
        self.latency_plot(synthetic, 7, '07_synthetic_latency', 'Synthetic inputs: complete deployment intervals')
        self.text('The largest synthetic input contains 134,217,664 bytes: 128 MiB minus 64 bytes, preserving the established allocation/header limit. '
                  'It is labeled by its rounded MiB size in the plot. No special cutoff diagnostics are mixed into these four standard cases.')
        self.opt16_page()
        self.appendix()
        target = OUTPUT / 'net_fpga_hbm_gpu_comparison.pdf'
        document = SimpleDocTemplate(str(target), pagesize=A4, rightMargin=48, leftMargin=48, topMargin=40, bottomMargin=40,
                                     title='NET FPGA, HBM FPGA and HBM GPU_P2P — 10 November 2026', author='ML Deep Bitstream Inspection')
        def footer(canvas, doc):
            canvas.setFont('Helvetica', 8)
            canvas.drawString(48, 23, '10 November 2026 · NET and HBM deployment comparison')
            canvas.drawRightString(A4[0]-48, 23, str(doc.page))
        document.build(self.story, onFirstPage=footer, onLaterPages=footer)
        write(OUTPUT / 'data/figure_catalog.json', self.catalog)
        with zipfile.ZipFile(OUTPUT / 'standalone_figures.zip', 'w', zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(self.figures.iterdir()):
                archive.write(path, path.relative_to(OUTPUT))


def provenance():
    paths = [HBM_REPORT / 'build_report.py', HBM_REPORT / 'README.md', REFERENCE,
             HBM_REPORT / 'data/statistics.json', HBM_REPORT / 'data/trial_events.json',
             HBM_REPORT / 'data/resources.json', HBM_RUN / 'summary.json',
             HBM_RUN / 'opt10_main/manifest.json', HBM_RUN / 'opt11_main_02/manifest.json',
             RUN / 'analysis/statistics.json', RUN / 'analysis/trial_events.csv', RUN / 'net_summary.json',
             RUN / 'opt16_summary.json', RUN / 'images.json', RUN / 'build_evidence_identity.json',
             RUN / 'runtime_identity_recovery_v1.json', RUN / 'gpu_arm_rtl_reproduction/finding.json',
             Path(__file__).resolve()]
    for directory in sorted(RUN.glob('opt1[26]_*')):
        if directory.is_dir():
            paths.extend(path for path in directory.iterdir() if path.name in ['trials.jsonl', 'calibration.jsonl', 'status.json', 'manifest.json', 'collector_snapshot.py'])
    write(OUTPUT / 'data/evidence_manifest.json', [dict(path=str(path), sha256=hashlib.sha256(path.read_bytes()).hexdigest()) for path in paths])
    identities = read(RUN / 'images.json')
    for key in ['OPT_10', 'OPT_11']:
        directory = HBM_RUN / ('opt10_main' if key == 'OPT_10' else 'opt11_main_02')
        resource = read(HBM_REPORT / 'data/resources.json')[
            'OPT_10 (HBM FPGA)' if key == 'OPT_10' else 'OPT_11 (HBM GPU)'
        ]
        image_path = Path(resource['source']).parents[1] / 'bitstreams/cyt_top.bit'
        identities[key] = dict(
            measurement_source=str(directory), archived_report=str(HBM_REPORT),
            resource_source=resource['source'], image=str(image_path),
            sha256=hashlib.sha256(image_path.read_bytes()).hexdigest(),
            clock_hz=250000000,
        )
    write(OUTPUT / 'data/image_identities.json', identities)


if __name__ == '__main__':
    Comparison().build()
    provenance()
    print(OUTPUT / 'net_fpga_hbm_gpu_comparison.pdf')
