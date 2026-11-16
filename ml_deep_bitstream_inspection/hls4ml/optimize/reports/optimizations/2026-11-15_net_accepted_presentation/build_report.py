#!/usr/bin/env python3
"""Presentation report from canonical revision008 trials; no device operations."""
import csv
from datetime import datetime
import hashlib
import importlib.util
import json
import os
import sys
from pathlib import Path
import zipfile

os.environ.setdefault('MPLCONFIGDIR', '/tmp/net_validated_report_mpl')
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Patch, FancyBboxPatch
import numpy as np

OUTPUT = Path(__file__).resolve().parent
REPO = next(p for p in OUTPUT.parents if (p / 'MEMORY.md').exists())
ARCHIVE = REPO / 'hls4ml/optimize/reports/optimizations/2026-11-08_hbm_resident_verdict/build_report.py'
import layout_support as layout
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.platypus import SimpleDocTemplate, PageBreak

CAMPAIGN = REPO / 'hls4ml/optimize/runs/experiment_queue/experiments/2026-11-10_130442_OPT12_OPT17_NET_PROVISIONAL_20261110_a10069'
RUN = CAMPAIGN / 'revisions/008/measurements/2026-11-11_035305_OPT12_OPT17_NET_PROVISIONAL_20261110_2b8a3dd9'
LABELS = {'OPT12': 'FPGA_HLS4ML', 'OPT17': 'GPU_P2P'}
sys.path.insert(0, str(REPO / 'hls4ml/optimize/orchestration'))
from bench_common import validation_labels
COLORS = {'OPT12': '#2878B5', 'OPT17': '#E98A25'}


def read(path):
    return json.loads(path.read_text())


def write(path, value):
    path.write_text(json.dumps(value, indent=2) + '\n')


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Report(layout.Report):
    def __init__(self):
        self.output = OUTPUT
        self.figures = OUTPUT / 'figures'
        self.figures.mkdir(exist_ok=True)
        (OUTPUT / 'data').mkdir(exist_ok=True)
        self.story = []
        self.catalog = []
        self.styles = getSampleStyleSheet()
        self.styles.add(ParagraphStyle('CaptionSmall', parent=self.styles['BodyText'], fontSize=9, leading=12, spaceAfter=8))
        self.styles['BodyText'].fontSize = 10
        self.styles['BodyText'].leading = 14
        self.definition = read(RUN / 'definition.json')
        self.admission = validation_labels(RUN)
        assert self.admission['scientific_admission'] == 'standard'
        assert self.admission['eligible_for_primary_results'] is True
        self.inputs = {x['id']: x for x in self.definition['inputs']}
        self.synthetic = sorted([k for k, v in self.inputs.items() if v['group'] == 'synthetic'], key=lambda k: self.inputs[k]['bytes'])
        self.real = sorted([k for k, v in self.inputs.items() if v['group'] == 'real'], key=lambda k: self.inputs[k]['bytes'])
        self.names = {case: f'R{i + 1}' for i, case in enumerate(self.real)}
        self.rows = []
        self.sources = [RUN / 'definition.json', RUN / 'admission_decision.json', ARCHIVE, OUTPUT / 'layout_support.py', Path(__file__)]
        self.receipts = []
        # Only canonical collection files: native collector copies would double count.
        for session in read(RUN / 'state.json')['sessions']:
            assert session['status'] == 'passed', session
            attempts = [RUN / p for p in session['attempts']]
            accepted = [p for p in attempts if read(p / 'status.json')['status'] == 'passed']
            assert len(accepted) == 1
            attempt = accepted[0]
            for stage in ['02_admit', '03_collect', '05_cleanup']:
                path = attempt / stage / 'output.json'
                value = read(path)
                assert value['status'] == 'passed', (stage, value)
                if stage == '05_cleanup':
                    assert value['safe'] is True
                self.sources.append(path)
                self.receipts.append({'session': attempt.parent.name, 'stage': stage, 'receipt': value})
            path = attempt / '03_collect/trials.jsonl'
            self.sources.append(path)
            rows = [json.loads(line) for line in path.read_text().splitlines()]
            measured = [r for r in rows if not r['warmup']]
            assert len(measured) == 2400
            assert all(r['valid'] for r in measured)
            for row in measured:
                assert row['input_sha256'] == self.inputs[row['input']]['sha256']
            self.rows.extend(measured)
        assert len(self.rows) == 9600
        assert len({(r['variant'], r['round'], r['trial_id']) for r in self.rows}) == 9600
        self.stats = []
        for case in self.synthetic + self.real:
            for variant in LABELS:
                for round_id in [0, 1, 2]:
                    rows = self.select(variant, case, round_id)
                    assert len(rows) == (400 if round_id == 0 else 200)
                    for metric in ['verdict_ms', 'reception_ms', 'hbm_storage_ms', 'deployment_complete_ms']:
                        values = np.array([r['metrics'][metric] for r in rows])
                        assert np.all(np.isfinite(values)) and np.all(values >= 0)
                        self.stats.append(dict(input=case, variant=variant, round=round_id, metric=metric, n=len(values), median=float(np.median(values)), mean=float(np.mean(values)), p95=float(np.percentile(values, 95))))
        write(OUTPUT / 'data/statistics.json', self.stats)
        with (OUTPUT / 'data/statistics.csv').open('w') as stream:
            writer = csv.DictWriter(stream, fieldnames=list(self.stats[0]))
            writer.writeheader()
            writer.writerows(self.stats)
        write(OUTPUT / 'data/inputs.json', self.definition['inputs'])
        write(OUTPUT / 'data/validation_receipts.json', self.receipts)
        plt.rcParams.update({'font.size': 11, 'axes.spines.top': False, 'axes.spines.right': False, 'svg.fonttype': 'none', 'pdf.fonttype': 42, 'axes.titleweight': 'bold'})

    def select(self, variant, case, round_id=0):
        return [r for r in self.rows if r['variant'] == variant and r['input'] == case and (not round_id or r['round'] == round_id)]

    def metric(self, variant, case, metric='verdict_ms', stat='median', round_id=0):
        return next(r[stat] for r in self.stats if r['variant'] == variant and r['input'] == case and r['metric'] == metric and r['round'] == round_id)

    def labels(self, cases):
        result = []
        for case in cases:
            size = self.inputs[case]['bytes'] / 2**20
            if case in self.names:
                result.append(f'{self.names[case]}\n{size:.2f} MiB')
            elif self.inputs[case]['bytes'] == 134217664:
                result.append('128 MiB\n− 64 B')
            else:
                result.append(f'{size:g} MiB')
        return result

    def figure(self, name, fig, title, caption, page=True):
        fig.text(.5, .006, 'Validated NET benchmark · Measurements: 11 November 2026', ha='center', fontsize=8, color='#65717C')
        super().figure(name, fig, title, caption, page=page)

    def cover(self):
        self.text('Network-resident bitstream inspection', 'Title')
        self.text('FPGA_HLS4ML versus GPU_P2P', 'Heading2')
        self.text('Created 15 November 2026 · Measurements 11 November 2026 · Accepted validated repeat, revision 008', 'CaptionSmall')
        self.text('<b>Headline:</b> the FPGA returns the verdict faster for seven of eight real bitstreams, by 1.39–1.45×. The GPU is faster for the smallest real input and the 4 MiB synthetic input. These observations reproduce the earlier exploratory round.')
        self.table([['What we compare', 'Measured configuration'], ['FPGA_HLS4ML · OPT12', 'Network input → streaming preprocessing → quantized, resource-optimized hls4ml CNN.'], ['GPU_P2P · OPT17', 'Network input → FPGA → PCIe P2P → MI210 FP32 inference; finite prequeued execution and autonomous FPGA polling.'], ['Primary interval', 'First accepted NET payload → verdict available at FPGA. Sender setup, file I/O, GPU compilation, warmup and prequeue preparation are excluded.'], ['Evidence', '12 inputs; two programming rounds; 200 measured trials per input, variant and round. Total: 9,600 measured trials; 960 warmups excluded.']], [135, 360])
        self.text('<b>Correctness scope:</b> the restored changing-input checks passed before each session. FPGA output/reference parity, GPU acquisition snapshots, numerical comparisons, request identity and drain checks are recorded. All collection and cleanup receipts passed.')
        self.text('<b>Benchmark admission:</b> the validated repeat is accepted for primary results following the explicit admission decision of 15 November 2026. A separate 32-case changing-data, delayed-start and buffer-reuse audit also passed. The original observations and historical receipts are preserved.')
        self.text('Figures 1–5 focus on the synthetic comparison, measured time breakdown and repeatability. Real-input figures and exact values follow in the appendix. No new hardware measurements were taken to generate this report.', 'CaptionSmall')

    def latency(self, cases, name, title):
        fig, ax = plt.subplots(figsize=(10.4, 5.2))
        x = np.arange(len(cases))
        for variant, offset in [('OPT12', -.19), ('OPT17', .19)]:
            median = [self.metric(variant, c) for c in cases]
            p95 = [self.metric(variant, c, stat='p95') for c in cases]
            bars = ax.bar(x + offset, median, .36, color=COLORS[variant], label=LABELS[variant])
            ax.scatter(x + offset, p95, marker='_', s=85, color='#222222', zorder=4)
            for bar, value, upper in zip(bars, median, p95):
                ax.text(bar.get_x() + bar.get_width()/2, max(value, upper) + max(median)*.025, f'{value:.2f}', ha='center', va='bottom', fontsize=9, rotation=90 if len(cases)>4 else 0)
        ax.plot([], [], marker='_', color='#222222', linestyle='', label='p95')
        ax.set_xticks(x, self.labels(cases))
        ax.set_ylabel('First NET payload → FPGA verdict (ms)')
        ax.set_xlabel('Raw bitstream size')
        ax.set_ylim(0, max(self.metric(v,c,stat='p95') for v in LABELS for c in cases)*1.26)
        ax.legend(loc='upper left', fontsize=9)
        ax.grid(axis='y', alpha=.18)
        ax.set_axisbelow(True)
        self.figure(name, fig, title, 'Bars show pooled medians; black ticks show p95, not confidence intervals. Each bar contains 400 measurements across two programming rounds. GPU_P2P uses FP32 inference optimized with XLA compilation + ConcreteFunction, prequeued before measurement. The FPGA uses the quantized model; this compares deployment paths, not identical arithmetic kernels.')

    def speedup(self, cases, name, title):
        fig, ax = plt.subplots(figsize=(10.4, 4.7))
        ratios = [self.metric('OPT17', c)/self.metric('OPT12', c) for c in cases]
        bars = ax.bar(np.arange(len(cases)), ratios, .58, color=[COLORS['OPT12'] if r>=1 else COLORS['OPT17'] for r in ratios])
        ax.bar_label(bars, labels=[f'{r:.2f}×' for r in ratios], padding=8)
        ax.axhline(1, color='#555555', lw=1.2, linestyle='--')
        ax.set_xticks(np.arange(len(cases)), self.labels(cases))
        ax.set_ylabel('GPU median latency / FPGA median latency')
        ax.set_xlabel('Raw bitstream size')
        ax.set_ylim(0, 1.95)
        ax.legend(handles=[Patch(color=COLORS['OPT12'], label='Above 1: FPGA faster'), Patch(color=COLORS['OPT17'], label='Below 1: GPU faster')], loc='upper right', fontsize=9)
        ax.grid(axis='y', alpha=.18)
        ax.set_axisbelow(True)
        self.figure(name, fig, title, 'Ratio of pooled medians for the same input and timing boundary. A value of 1.46× means the GPU path takes 1.46 times the FPGA latency. This is not an inference-only speedup. Values below one indicate a GPU advantage.')

    def setup(self):
        fig, axes = plt.subplots(2, 1, figsize=(10.4, 4.3))
        paths = [['Host + NIC\nRoCE-v2 traffic', 'U55C ingress\nTIMING START', 'Streaming pixels\nquantized CNN', 'FPGA verdict\nTIMING END'], ['Host + NIC\nRoCE-v2 traffic', 'U55C ingress\nring → PCIe P2P', 'MI210 GPU0\nfloat inference', 'GPU mailbox\nFPGA polls verdict']]
        for ax, variant, nodes in zip(axes, LABELS, paths):
            ax.set_xlim(-.2, 10.5)
            ax.set_ylim(-.2, 1.5)
            ax.axis('off')
            ax.text(0, 1.2, LABELS[variant], color=COLORS[variant], weight='bold')
            for n, text in enumerate(nodes):
                x=n*2.65
                ax.add_patch(FancyBboxPatch((x, .2), 2.25, .7, boxstyle='round,pad=.04', facecolor=COLORS[variant], alpha=.12))
                ax.text(x+1.125, .55, text, ha='center', va='center', fontsize=10)
                if n<3:
                    ax.annotate('', (x+2.58,.55), (x+2.3,.55), arrowprops={'arrowstyle':'->'})
        self.figure('03_setup', fig, '3 · Same network ingress; two inference paths', 'Both variants store the complete input in FPGA HBM. OPT17 also forwards input from its ring to GPU memory and polls the result autonomously. The host queues a finite batch of GPU work before measurement; NIC sending still uses host software. This is not an indefinitely autonomous or CPU-free service. U55C 81:00.0; MI210 GPU0 03:00.0; NIC data1 61:00.0. Both NET variants use the accepted 200 MHz application clock.')
        self.text('The timed start is application payload acceptance inside the FPGA, not sender submission or arrival at the Ethernet wire. Network receive durations can include application backpressure. File-to-verdict and host-to-verdict timings are not measured here.')

    def breakdown(self):
        fig, axes = plt.subplots(1, 2, figsize=(10.4, 4.8), sharey=True)
        for ax, variant in zip(axes, LABELS):
            receive = []
            tail = []
            for case in self.synthetic:
                rows = self.select(variant, case)
                receive.append(np.mean([r['metrics']['reception_ms'] for r in rows]))
                differences = [r['metrics']['verdict_ms']-r['metrics']['reception_ms'] for r in rows]
                assert min(differences)>=0
                tail.append(np.mean(differences))
            x = np.arange(len(self.synthetic))
            ax.bar(x, receive, .6, color=COLORS[variant], label='Until full input received')
            ax.bar(x, tail, .6, bottom=receive, color='#40546A', label='Remaining wait for verdict')
            for n,total in enumerate(np.array(receive)+tail):
                ax.text(n,total+.3,f'{total:.2f}',ha='center',fontsize=9)
            ax.set_title(LABELS[variant], fontsize=11)
            ax.set_xticks(x,self.labels(self.synthetic))
            ax.set_xlabel('Raw bitstream size')
            ax.set_ylim(0,23)
            ax.grid(axis='y',alpha=.18)
            ax.set_axisbelow(True)
            ax.legend(loc='upper left',fontsize=8)
        axes[0].set_ylabel('Mean first payload → verdict (ms)')
        self.figure('04_receive_and_tail',fig,'4 · Separate input reception from the remaining wait','Stacked means form an exact per-trial partition: first accepted payload → last input received, followed by last input received → verdict. These are measured event intervals, not isolated hardware operations. Preprocessing, inference and forwarding can overlap reception; the dark segment is not pure inference time. Means, rather than medians, ensure the two segments sum to the mean verdict latency. Neither segment is added to HBM storage time.')
        self.text('For larger inputs, reception occupies most of the elapsed interval. The GPU path has a longer measured reception interval, consistent with a different downstream flow-control path; this figure alone does not isolate its physical cause.')

    def repeatability(self):
        fig, axes=plt.subplots(1,2,figsize=(10.4,4.8))
        max_delta = {}
        for ax,variant in zip(axes,LABELS):
            for group,cases,marker in [('Synthetic',self.synthetic,'o'),('Real',self.real,'s')]:
                a=np.array([self.metric(variant,c,round_id=1) for c in cases])
                b=np.array([self.metric(variant,c,round_id=2) for c in cases])
                delta=(b/a-1)*100
                ax.scatter([self.inputs[c]['bytes']/2**20 for c in cases],delta,label=group,marker=marker,color=COLORS[variant],s=48,facecolors='none' if marker=='s' else COLORS[variant])
            all_delta = [abs((self.metric(variant,c,round_id=2)/self.metric(variant,c,round_id=1)-1)*100) for c in self.synthetic+self.real]
            max_delta[variant]=max(all_delta)
            ax.axhline(0,color='#777777',lw=1)
            ax.set_title(LABELS[variant],fontsize=11)
            ax.set_xlabel('Raw bitstream size (MiB)')
            ax.set_ylabel('Round 2 vs round 1 median change (%)')
            ax.grid(alpha=.18)
            ax.legend(fontsize=9)
        self.figure('05_programming_rounds',fig,'5 · Repeatability across two programming rounds','Each point compares 200 measurements after one programming event with 200 after another. The variant order was reversed in the second round. These are observed round differences, not confidence intervals; only two rounds were measured. Panel scales differ so small changes remain visible.')
        self.text('Largest absolute per-input median change between rounds: '+ '; '.join(f'{LABELS[v]}: <b>{d:.3f}%</b>' for v,d in max_delta.items())+'.')

    def real_scatter(self):
        fig,ax=plt.subplots(figsize=(10.4,4.9))
        for variant in LABELS:
            for round_id,marker in [(1,'o'),(2,'x')]:
                ax.scatter([self.inputs[c]['bytes']/2**20 for c in self.real],[self.metric(variant,c,round_id=round_id) for c in self.real],color=COLORS[variant],marker=marker,s=60,label=f'{LABELS[variant]} · round {round_id}')
        ax.set_xlabel('Real bitstream size (MiB)')
        ax.set_ylabel('First NET payload → FPGA verdict (ms)')
        ax.set_ylim(bottom=0)
        ax.grid(alpha=.18)
        ax.legend(fontsize=9)
        self.figure('A3_real_scatter',fig,'A3 · Real-input latency by size and programming round','Each marker is a 200-trial median. Circles denote round 1; crosses denote round 2. Markers may overlap when the measured medians are close. The smallest input is GPU-faster; larger real inputs favor FPGA streaming. No interpolation or model fit is implied.')

    def appendix(self):
        self.story.append(PageBreak())
        self.text('Appendix · Exact values and validation scope','Heading1')
        rows=[['Input','Bytes','FPGA median / p95 (ms)','GPU median / p95 (ms)','GPU / FPGA']]
        for case in self.synthetic+self.real:
            rows.append([self.names.get(case,self.labels([case])[0]).replace('\n',' '),str(self.inputs[case]['bytes']),f'{self.metric("OPT12",case):.3f} / {self.metric("OPT12",case,stat="p95"):.3f}',f'{self.metric("OPT17",case):.3f} / {self.metric("OPT17",case,stat="p95"):.3f}',f'{self.metric("OPT17",case)/self.metric("OPT12",case):.3f}×'])
        self.table(rows,[75,90,120,120,90])
        self.text('Validation passed before both sessions of each variant. OPT12: short changing-input test, exact output/reference parity and normal completion. OPT17: changing equal-length inputs, exact GPU acquire snapshots, CPU/GPU/FPGA score comparisons within the existing numerical contract, request identity/counters, full drain and context retirement.')
        self.text('A separate 32-case follow-up verified changing inputs, repeated mappings, delayed submission, GPU snapshots and numerical results. No ordering defect was demonstrated. These empirical checks do not constitute a universal PCIe/external-DMA visibility proof. The prior unvalidated round is preserved and excluded from these plots.')
        self.text('All inputs are four-byte aligned. The existing odd-length RoCE limitation remains. The largest synthetic input is 128 MiB minus 64 bytes. GPU and FPGA use different numerical implementations of the model; classification accuracy and power are not re-evaluated here.')
        self.story.append(PageBreak())
        self.text('Appendix · Measurement and reproducibility','Heading1')
        self.text('The raw source is revision008, run 2026-11-11_035305_OPT12_OPT17_NET_PROVISIONAL_20261110_2b8a3dd9. This presentation is a new output folder; the original automated report and earlier exploratory run remain unchanged.')
        self.table([['Metric','Meaning'],['Verdict latency','First accepted NET payload → verdict available at FPGA.'],['Reception','First accepted NET payload → complete input received. Includes any backpressure in the measured application path.'],['HBM storage','First accepted NET payload → complete input stored. Measured separately; not added to reception or verdict.'],['Deployment completion','Both verdict and stored input complete. Not partial reconfiguration execution.']], [140,355])
        deltas = []
        for variant in LABELS:
            for case in self.synthetic+self.real:
                rows = self.select(variant, case)
                deltas.extend(r['metrics']['deployment_complete_ms']-r['metrics']['verdict_ms'] for r in rows)
        self.text(f'In these measured trials, the maximum deployment-completion minus verdict interval is {max(deltas):.6f} ms. This comparison does not establish a PR allow/reject enforcement implementation.')
        self.text('Reproduce: run this folder\'s build_report.py with the project Python environment. data/statistics.csv contains pooled and per-round statistics; data/inputs.json binds input IDs to sizes and hashes; data/validation_receipts.json records the beginning checks, collection and cleanup outcomes. reproducibility_manifest.json pins every canonical trial file, receipt and the reused layout source.')
        self.text('Presentation review checks numerical reconciliation, page count, visible labels, clipping and standalone figure exports. The separate admission record explicitly changes the current benchmark status to accepted; original sealed records retain their historical labels and hashes.')

    def build(self):
        self.cover()
        self.latency(self.synthetic,'01_synthetic_latency','1 · Synthetic inputs: time until the FPGA has a verdict')
        self.speedup(self.synthetic,'02_synthetic_speedup','2 · Synthetic inputs: FPGA speedup over GPU')
        self.setup()
        self.breakdown()
        self.repeatability()
        self.latency(self.real,'A1_real_latency','A1 · Real bitstreams: time until verdict')
        self.speedup(self.real,'A2_real_speedup','A2 · Real bitstreams: FPGA speedup over GPU')
        self.real_scatter()
        self.appendix()
        def footer(canvas, doc):
            canvas.setFont('Helvetica',8)
            canvas.setFillColorRGB(.35,.4,.45)
            canvas.drawString(42,24,'NET inspection | Report: 15 November 2026 | Validated benchmark')
            canvas.drawRightString(A4[0]-42,24,str(doc.page))
        SimpleDocTemplate(str(OUTPUT/'net_validated_benchmarks.pdf'),pagesize=A4,rightMargin=42,leftMargin=42,topMargin=38,bottomMargin=42,title='Validated NET benchmarks: FPGA and GPU').build(self.story,onFirstPage=footer,onLaterPages=footer)
        write(OUTPUT/'data/figure_catalog.json',self.catalog)
        write(OUTPUT/'reproducibility_manifest.json',{'created':datetime.now().astimezone().isoformat(),'run':str(RUN),'scientific_admission':self.admission['scientific_admission'],'eligible_for_primary_results':self.admission['eligible_for_primary_results'],'admission_decision':str(RUN/'admission_decision.json'),'measured_trials':len(self.rows),'source_sha256':{str(p.relative_to(REPO)):digest(p) for p in self.sources},'output_sha256':{str(p.relative_to(OUTPUT)):digest(p) for p in sorted(OUTPUT.rglob('*')) if p.is_file() and p.suffix in ['.pdf','.png','.svg','.csv']}})
        with zipfile.ZipFile(OUTPUT/'standalone_figures.zip','w',zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(self.figures.iterdir()):
                archive.write(path,path.relative_to(OUTPUT))
        print(OUTPUT/'net_validated_benchmarks.pdf')


if __name__ == '__main__':
    Report().build()
