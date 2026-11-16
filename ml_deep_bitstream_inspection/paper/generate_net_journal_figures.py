#!/usr/bin/env python3
"""Draw accepted NET and optimization evidence as editable PPTX/vector figures.

All inputs are read-only archived observations. No hardware operation is performed.
The common Diagram helper mirrors editable Office objects into PDF/PNG geometry.
"""

import csv
from datetime import datetime
import hashlib
import json
import os
import sys
from pathlib import Path

os.environ.setdefault("MPLCONFIGDIR", "/tmp/paper-net-journal-mpl")
import numpy as np
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE

from generate_background_figure import Diagram, plt
from generate_local_inspection_figures import rectangle, marker, line, save

PAPER = Path(__file__).resolve().parent
ROOT = PAPER.parent
OUTPUT = PAPER / "figures"
NET = (
    ROOT
    / "hls4ml/optimize/runs/experiment_queue/experiments/2026-11-10_130442_OPT12_OPT17_NET_PROVISIONAL_20261110_a10069/revisions/008/measurements/2026-11-11_035305_OPT12_OPT17_NET_PROVISIONAL_20261110_2b8a3dd9"
)
OPT = ROOT / "hls4ml/optimize/runs/opt_benchmarks_u55c02_20261013"
NET_BUILD = (
    ROOT / "hls4ml/optimize/runs/hbm_network_20261107/OPT_12_NET_STREAMING/attempt_07"
)
BLUE, ORANGE, GREEN, INK, GRID = "2878B5", "E98A25", "35A175", "243746", "E5E9ED"
VARIANTS = {"OPT12": "FPGA_HLS4ML", "OPT17": "GPU_P2P"}
OPT_IDS = [
    "OPT_0_NONSTREAMING",
    "OPT_1_STREAMING",
    "OPT_2_DSP_RESOURCES_B2",
    "OPT_4_DSP_B2_CONV34_RF72",
    "OPT_5_DSP_B2_RF72_RF288",
]
SIZES = [4194304, 16777216, 67108864, 134217664]
SOURCES = set()
CATALOG = []
CHECKS = 0


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    SOURCES.add(path)
    return json.loads(path.read_text())


def csv_rows(path):
    SOURCES.add(path)
    return list(csv.DictReader(path.open()))


def emit(d, stem, caption):
    save(d, stem, caption)
    CATALOG.append({"stem": stem, "caption": caption})


def text(d, label, x, y, w, h=0.3, size=16, bold=False, color=INK, align="center"):
    d.text(label, label, x, y, w, h, size=size, bold=bold, color=color, align=align)


def title(d, label):
    text(d, label, 0.2, 0.05, 10.6, 0.38, 22, True)


def y_frame(d, heading, x, top, width, height, maximum, ticks):
    text(d, heading, x, top - 0.4, width, 0.28, 17, True, align="left")
    bottom = top + height
    for tick in ticks:
        y = bottom - tick / maximum * height
        line(d, f"{heading} grid {tick}", x, y, x + width, y, GRID)
        text(d, f"{tick:g}", x - 0.58, y - 0.12, 0.45, 0.24, 13)
    line(d, heading + " x", x, bottom, x + width, bottom)
    line(d, heading + " y", x, top, x, bottom)
    return lambda value: bottom - value / maximum * height


def legend(d, entries, y=0.65):
    width = 10.2 / len(entries)
    for i, (name, color) in enumerate(entries):
        x = 0.6 + i * width
        if name.startswith("Black tick"):
            line(d, name + " swatch", x, y + 0.15, x + 0.2, y + 0.15, color)
        elif name.startswith("Full input"):
            marker(d, name + " swatch", x + 0.1, y + 0.15, "d", color, 0.06)
        else:
            rectangle(d, name + " swatch", x, y + 0.08, 0.19, 0.14, color)
        text(d, name, x + 0.28, y, width - 0.3, 0.3, 15, align="left")


def size_label(size):
    return "128 MiB\n− 64 B" if size == 134217664 else f"{size/2**20:g} MiB"


def load_data():
    global CHECKS
    definition = read(NET / "definition.json")
    rows = []
    for session in read(NET / "state.json")["sessions"]:
        assert session["status"] == "passed"
        attempt = NET / session["attempts"][-1]
        assert read(attempt / "status.json")["status"] == "passed"
        assert read(attempt / "02_admit/output.json")["status"] == "passed"
        assert read(attempt / "05_cleanup/output.json")["safe"]
        path = attempt / "03_collect/trials.jsonl"
        SOURCES.add(path)
        current = [json.loads(line) for line in path.read_text().splitlines()]
        current = [row for row in current if not row["warmup"]]
        assert len(current) == 2400 and all(row["valid"] for row in current)
        rows.extend(current)
    assert len(rows) == 9600
    inputs = {row["id"]: row for row in definition["inputs"]}
    statistics = {}
    for case in inputs:
        for variant in VARIANTS:
            for round_id in [0, 1, 2]:
                selected = [
                    r
                    for r in rows
                    if r["input"] == case
                    and r["variant"] == variant
                    and (not round_id or r["round"] == round_id)
                ]
                assert len(selected) == (400 if not round_id else 200)
                for metric in ["verdict_ms", "reception_ms", "hbm_storage_ms"]:
                    values = [r["metrics"][metric] for r in selected]
                    statistics[variant, case, round_id, metric] = dict(
                        median=float(np.median(values)),
                        p95=float(np.percentile(values, 95)),
                    )
                    CHECKS += 1
    config = read(OPT / "campaign.json")
    optimization = {}
    for variant in OPT_IDS:
        directory = OPT / "jobs" / variant / "attempt_01/full"
        result = read(directory / "result.json")
        assert (
            result["status"] == "passed"
            and result["identity"]["bitstream_sha256"]
            == config["images"][variant]["bitstream_sha256"]
        )
        raw = csv_rows(directory / "derived.csv")
        assert sha(directory / "derived.csv") == result["files"]["derived.csv"]
        selected = [r for r in raw if r["scope"] == "resident" and r["warmup"] == "0"]
        for size in SIZES:
            current = [r for r in selected if r["case_id"] == f"synthetic_{size}"]
            assert len(current) == 200
            summary = next(
                r
                for r in result["summaries"]
                if r["scope"] == "resident" and r["case_id"] == f"synthetic_{size}"
            )
            for metric in ["arm_to_verdict_ms", "inference_ms", "preprocess_ms"]:
                values = [float(r[metric]) for r in current]
                assert np.isclose(
                    np.median(values), summary["metrics"][metric]["median"], rtol=1e-12
                )
                assert np.isclose(
                    np.percentile(values, 95),
                    summary["metrics"][metric]["p95"],
                    rtol=1e-12,
                )
                CHECKS += 2
        optimization[variant] = {
            "rows": selected,
            "summaries": result["summaries"],
            "resources": config["images"][variant]["resources"]["wrapper"],
        }
    return definition, inputs, rows, statistics, optimization


def metric(stats, variant, case, name="verdict_ms", stat="median", round_id=0):
    return stats[variant, case, round_id, name][stat]


def opt_metric(opt, variant, size, name="arm_to_verdict_ms", stat="median"):
    row = next(
        r
        for r in opt[variant]["summaries"]
        if r["scope"] == "resident" and r["case_id"] == f"synthetic_{size}"
    )
    return row["metrics"][name][stat]


def topology():
    from generate_net_setup import draw_setup

    draw_setup(emit)


def net_comparison(inputs, stats, cases, stem, heading, maximum, ticks):
    d = Diagram(width=11, height=7.9)
    title(d, heading)
    legend(d, [("FPGA_HLS4ML", BLUE), ("GPU_P2P", ORANGE), ("Black tick: p95", INK)])
    y = y_frame(
        d,
        "A  First NET payload → FPGA verdict (ms)",
        0.9,
        1.42,
        9.7,
        2.35,
        maximum,
        ticks,
    )
    spacing = 9.7 / len(cases)
    for i, case in enumerate(cases):
        center = 0.9 + (i + 0.5) * spacing
        for offset, variant, color in [(-0.21, "OPT12", BLUE), (0.21, "OPT17", ORANGE)]:
            median = metric(stats, variant, case)
            p95 = metric(stats, variant, case, stat="p95")
            position = center + offset
            rectangle(
                d,
                f"{case} {variant}",
                position - 0.18,
                y(median),
                0.36,
                y(0) - y(median),
                color,
            )
            line(
                d,
                f"{case} {variant} p95",
                position - 0.11,
                y(p95),
                position + 0.11,
                y(p95),
            )
            text(
                d,
                f"{median:.2f}",
                position - 0.3,
                y(max(median, p95)) - 0.27,
                0.6,
                0.23,
                12,
            )
        size = inputs[case]["bytes"]
        label = (
            f"R{i+1}\n{size/2**20:.2f}"
            if case.startswith("real_")
            else size_label(size)
        )
        text(d, label, center - 0.55, 3.88, 1.1, 0.43, 13)
    text(d, "Input size (MiB)", 2.5, 4.34, 6, 0.25, 14)
    y = y_frame(
        d,
        "B  FPGA speedup (GPU / FPGA latency)",
        0.9,
        5.18,
        9.7,
        1.95,
        1.8,
        [0, 0.5, 1, 1.5],
    )
    line(d, "Equal latency", 0.9, y(1), 10.6, y(1), INK, dashed=True)
    for i, case in enumerate(cases):
        center = 0.9 + (i + 0.5) * spacing
        ratio = metric(stats, "OPT17", case) / metric(stats, "OPT12", case)
        rectangle(
            d,
            case + " speedup",
            center - 0.3,
            y(ratio),
            0.6,
            y(0) - y(ratio),
            BLUE if ratio >= 1 else ORANGE,
        )
        text(d, f"{ratio:.2f}×", center - 0.4, y(ratio) - 0.28, 0.8, 0.24, 14)
        label = (
            f"R{i+1}" if case.startswith("real_") else size_label(inputs[case]["bytes"])
        )
        text(d, label, center - 0.6, 7.23, 1.2, 0.39, 13)
    text(
        d,
        "Above 1× favors FPGA_HLS4ML; below 1× favors GPU_P2P.",
        0.7,
        7.66,
        9.8,
        0.23,
        13,
    )
    emit(
        d,
        stem,
        "Validated revision008 NET measurements. Each median/p95 pools 400 measured calls from two independent programming rounds (200 each), excluding warmups. Speedup is the ratio of pooled GPU to FPGA medians. Both timing endpoints are captured at the FPGA. The 128 MiB case contains 134217664 bytes. Model arithmetic differs: quantized FPGA versus float GPU.",
    )


def net_timeline(inputs, rows, stats):
    d = Diagram(width=11, height=6.4)
    title(d, "Measured reception and verdict timing")
    legend(
        d,
        [
            ("Input reception", "65A5CE"),
            ("Remaining wait", "40546A"),
            ("Full input stored in HBM", GREEN),
        ],
        y=0.62,
    )
    chosen = []
    for panel, (case, maximum, ticks) in enumerate(
        [
            ("real_5540996", 1.6, [0, 0.4, 0.8, 1.2, 1.6]),
            ("real_55676772", 9, [0, 2, 4, 6, 8]),
        ]
    ):
        top = 1.55 + panel * 2.35
        text(
            d,
            f'{chr(65+panel)}  {inputs[case]["bytes"]/2**20:.2f} MiB',
            0.35,
            top - 0.25,
            2.7,
            0.3,
            17,
            True,
            align="left",
        )
        start, width = 2.25, 7.95
        tx = lambda v: start + v / maximum * width
        for tick in ticks:
            line(
                d,
                f"{panel} grid {tick}",
                tx(tick),
                top + 0.25,
                tx(tick),
                top + 1.5,
                GRID,
            )
            text(d, f"{tick:g}", tx(tick) - 0.25, top + 1.6, 0.5, 0.25, 13)
        for j, variant in enumerate(VARIANTS):
            selected = [
                r for r in rows if r["variant"] == variant and r["input"] == case
            ]
            representative = min(
                selected,
                key=lambda r: abs(
                    r["metrics"]["verdict_ms"] - metric(stats, variant, case)
                ),
            )
            chosen.append(
                {
                    k: representative[k]
                    for k in ["variant", "input", "trial_id", "round", "metrics"]
                }
            )
            m = representative["metrics"]
            yy = top + 0.35 + j * 0.67
            text(d, VARIANTS[variant], 0.2, yy, 1.95, 0.3, 14, True)
            rectangle(
                d,
                f"{case} {variant} receive",
                tx(0),
                yy,
                tx(m["reception_ms"]) - tx(0),
                0.3,
                "65A5CE",
            )
            rectangle(
                d,
                f"{case} {variant} tail",
                tx(m["reception_ms"]),
                yy,
                tx(m["verdict_ms"]) - tx(m["reception_ms"]),
                0.3,
                "40546A",
            )
            marker(
                d,
                f"{case} {variant} HBM",
                tx(m["hbm_storage_ms"]),
                yy + 0.15,
                "d",
                GREEN,
                0.055,
            )
            line(
                d,
                f"{case} {variant} verdict",
                tx(m["verdict_ms"]),
                yy - 0.1,
                tx(m["verdict_ms"]),
                yy + 0.43,
                INK,
                dashed=True,
            )
            text(
                d,
                f'{m["verdict_ms"]:.3f}',
                tx(m["verdict_ms"]) - 0.37,
                yy - 0.36,
                0.74,
                0.25,
                13,
            )
        line(d, f"{panel} axis", start, top + 1.5, start + width, top + 1.5)
    text(
        d,
        "Time since first accepted NET payload (ms); panel scales differ",
        2.0,
        6.03,
        8.5,
        0.28,
        14,
    )
    emit(
        d,
        "net_journal_timeline",
        "Each row selects the trial nearest the pooled verdict median. The two adjacent segments partition the measured interval into reception and remaining wait; the latter is not isolated inference time. HBM storage is a separate measured endpoint and is not added to these intervals. Preprocessing, CNN consumption and forwarding may overlap reception. Panel scales differ.",
    )
    return chosen


def streaming(opt):
    d = Diagram(width=11, height=8.0)
    title(d, "Streaming overlaps pixel production and CNN execution")
    legend(d, [("Buffering", ORANGE), ("Streaming", BLUE), ("Black tick: p95", INK)])
    y = y_frame(
        d,
        "A  FPGA accepted arm → verdict (ms)",
        0.9,
        1.43,
        9.7,
        2.25,
        14,
        [0, 4, 8, 12],
    )
    for i, size in enumerate(SIZES):
        center = 0.9 + (i + 0.5) * 9.7 / 4
        for offset, variant, color in [
            (-0.23, OPT_IDS[0], ORANGE),
            (0.23, OPT_IDS[1], BLUE),
        ]:
            median = opt_metric(opt, variant, size)
            p95 = opt_metric(opt, variant, size, stat="p95")
            rectangle(
                d,
                f"{variant} {size} median",
                center + offset - 0.19,
                y(median),
                0.38,
                y(0) - y(median),
                color,
            )
            line(
                d,
                f"{variant} {size} p95",
                center + offset - 0.11,
                y(p95),
                center + offset + 0.11,
                y(p95),
            )
            text(
                d,
                f"{median:.2f}",
                center + offset - 0.35,
                y(max(median, p95)) - 0.28,
                0.7,
                0.24,
                13,
            )
        text(d, size_label(size), center - 0.7, 3.8, 1.4, 0.43, 14)
    text(
        d,
        "B  Measured scheduling at 4 MiB",
        0.9,
        4.44,
        9.7,
        0.3,
        17,
        True,
        align="left",
    )
    selected = []
    tx = lambda v: 2.45 + v / 1.6 * 7.75
    for tick in [0, 0.4, 0.8, 1.2, 1.6]:
        line(d, f"stream grid{tick}", tx(tick), 5.0, tx(tick), 7.37, GRID)
        text(d, f"{tick:g}", tx(tick) - 0.25, 7.47, 0.5, 0.25, 13)
    for j, (variant, label) in enumerate(
        [(OPT_IDS[0], "Buffering"), (OPT_IDS[1], "Streaming")]
    ):
        yy = 5.05 + j * 1.2
        choices = [
            r for r in opt[variant]["rows"] if r["case_id"] == "synthetic_4194304"
        ]
        row = min(
            choices,
            key=lambda r: abs(
                float(r["arm_to_verdict_ms"]) - opt_metric(opt, variant, 4194304)
            ),
        )
        selected.append(
            {
                "variant": variant,
                "trial": row["trial"],
                "case_id": row["case_id"],
                **{
                    k: float(row[k])
                    for k in [
                        "pp_first_ms",
                        "pp_last_ms",
                        "cnn_first_ms",
                        "logit_ms",
                        "arm_to_verdict_ms",
                    ]
                },
            }
        )
        text(d, label, 0.25, yy - 0.35, 2.0, 0.3, 15, True, align="left")
        for lane, start, end, color in [
            ("Pixels", "pp_first_ms", "pp_last_ms", GREEN),
            ("CNN span", "cnn_first_ms", "logit_ms", BLUE),
        ]:
            ylane = yy + (0 if lane == "Pixels" else 0.43)
            text(d, lane, 1.1, ylane, 1.1, 0.28, 12)
            rectangle(
                d,
                label + lane,
                tx(float(row[start])),
                ylane,
                tx(float(row[end])) - tx(float(row[start])),
                0.28,
                color,
            )
        line(
            d,
            label + " verdict",
            tx(float(row["arm_to_verdict_ms"])),
            yy - 0.1,
            tx(float(row["arm_to_verdict_ms"])),
            yy + 0.85,
            INK,
            dashed=True,
        )
    text(d, "Time since accepted arm (ms)", 2.45, 7.76, 7.75, 0.23, 14)
    emit(
        d,
        "net_journal_streaming",
        "Matched October13 optimization experiment, conducted before networking integration. Each bar has 200 measured resident-input trials; timing is accepted FPGA arm to verdict. Bottom lanes use nearest-median trials from that same cohort. CNN span includes input waiting; pixels and CNN overlap only in Streaming. These data quantify the local optimization, not a separately measured NET buffering ablation.",
    )
    return selected


def reuse(opt):
    d = Diagram(width=11, height=5.6)
    title(d, "Per-layer reuse reduces DSP cost with little latency change")
    labels = ["Baseline", "B2", "Broader B2", "Aggressive B2"]
    variants = OPT_IDS[1:]
    y = y_frame(
        d,
        "A  Routed wrapper DSPs",
        0.8,
        1.15,
        4.25,
        3.35,
        1600,
        [0, 400, 800, 1200, 1600],
    )
    for i, (variant, label) in enumerate(zip(variants, labels)):
        center = 0.8 + (i + 0.5) * 4.25 / 4
        count = opt[variant]["resources"]["DSP"]
        rectangle(d, label + " DSP", center - 0.3, y(count), 0.6, y(0) - y(count), BLUE)
        text(
            d,
            f"{count}\n{count/9024*100:.2f}%",
            center - 0.5,
            y(count) - 0.57,
            1,
            0.5,
            13,
        )
        text(d, label.replace(" ", "\n"), center - 0.55, 4.6, 1.1, 0.5, 12)
    # An explicit secondary axis expresses the same bar values as U55C capacity.
    for count in [0, 400, 800, 1200, 1600]:
        text(d, f"{count/9024*100:.1f}%", 5.08, y(count) - 0.12, 0.56, 0.24, 11)
    text(d, "Device %", 4.92, 0.76, 0.78, 0.25, 11)
    x0, top, width, height = 6.25, 1.15, 4.1, 3.35
    text(
        d,
        "B  Latency–resource tradeoff (4 MiB)",
        6.0,
        0.76,
        4.7,
        0.3,
        16,
        True,
        align="left",
    )
    xmin, xmax, ymin, ymax = 600, 1400, 1.095, 1.125
    tx = lambda v: x0 + (v - xmin) / (xmax - xmin) * width
    ty = lambda v: top + height - (v - ymin) / (ymax - ymin) * height
    for value in [1.10, 1.11, 1.12]:
        line(d, f"latencygrid{value}", x0, ty(value), x0 + width, ty(value), GRID)
        text(d, f"{value:.2f}", x0 - 0.58, ty(value) - 0.12, 0.5, 0.24, 12)
    for count in [600, 800, 1000, 1200, 1400]:
        text(d, str(count), tx(count) - 0.3, 4.6, 0.6, 0.25, 12)
    line(d, "trade x", x0, top + height, x0 + width, top + height)
    line(d, "trade y", x0, top, x0, top + height)
    points = []
    for variant, label in zip(variants, labels):
        count = opt[variant]["resources"]["DSP"]
        latency = opt_metric(opt, variant, 4194304)
        points.append((tx(count), ty(latency)))
    for start, end in zip(points, points[1:]):
        line(d, "reuse path", *start, *end, BLUE)
    for point, label, variant in zip(points, labels, variants):
        marker(d, label + " tradeoff", *point, "o", BLUE, 0.065)
        offset = -0.32 if label != "Baseline" else 0.12
        label_x = point[0] - 0.6
        if label == "Aggressive B2":
            label_x = point[0] + 0.02
        text(d, label, label_x, point[1] + offset, 1.2, 0.25, 11)
    text(d, "DSP count", 6.6, 5.0, 3.3, 0.27, 14)
    text(d, "Accepted arm → verdict, ms", 6.25, 1.01, 4.1, 0.18, 11)
    text(
        d,
        "51.2% fewer DSPs; 1.49% longer latency at 4 MiB.",
        0.45,
        5.27,
        10.1,
        0.25,
        15,
        True,
    )
    emit(
        d,
        "net_journal_reuse",
        "Matched October13 optimization cohort. Bars show routed application-wrapper DSP counts and percentages of 9024 device DSPs. The right panel plots accepted-arm-to-verdict medians for 200 measurements at 4MiB; its latency axis is intentionally truncated to reveal the small change. FIFO settings remain baseline settings across these four configurations. Broader B2 changes conv3/4 reuse to72; Aggressive B2 also changes conv5/6 to288.",
    )


def main():
    orchestration = ROOT / "hls4ml/optimize/orchestration"
    sys.path.insert(0, str(orchestration))
    from bench_common import validation_labels

    admission = validation_labels(NET)
    assert admission["scientific_admission"] == "standard"
    assert admission["eligible_for_primary_results"] is True
    SOURCES.update(
        [
            Path(admission["admission_decision"]),
            orchestration / "bench_admission.py",
            orchestration / "bench_common.py",
        ]
    )
    plt.rcParams.update({"font.family": "Liberation Sans", "pdf.fonttype": 42})
    definition, inputs, rows, stats, opt = load_data()
    real = sorted(
        [c for c in inputs if c.startswith("real_")], key=lambda c: inputs[c]["bytes"]
    )
    synthetic = sorted(
        [c for c in inputs if c.startswith("synthetic_")],
        key=lambda c: inputs[c]["bytes"],
    )
    topology()
    net_comparison(
        inputs,
        stats,
        synthetic,
        "net_journal_synthetic",
        "Network inspection: synthetic input sizes",
        22,
        [0, 5, 10, 15, 20],
    )
    net_comparison(
        inputs,
        stats,
        real,
        "net_journal_real",
        "Network inspection: real bitstreams",
        10,
        [0, 2, 4, 6, 8, 10],
    )
    net_trials = net_timeline(inputs, rows, stats)
    stream_trials = streaming(opt)
    reuse(opt)
    build = read(NET_BUILD / "verification.json")
    assert build["image_sha256"] == definition["variants"][0]["image"]["sha256"]
    resources = read(
        ROOT
        / "hls4ml/optimize/reports/optimizations/2026-11-10_net_fpga_hbm_gpu_comparison/data/resources.json"
    )["NET FPGA · OPT_12"]
    hierarchy = Path(resources["source"])
    SOURCES.add(hierarchy)
    assert sha(hierarchy) == resources["sha256"]
    reuse_configs = []
    for variant in OPT_IDS[1:]:
        cfg = read(ROOT / "hls4ml/optimize/iterations" / variant / "iteration.json")
        reuse_configs.append(
            {
                "variant": variant,
                "layers": {
                    f"conv{i}": cfg["hls"]["LayerName"][f"conv{i}"] for i in range(7)
                },
                "resources": opt[variant]["resources"],
                "latency_4mib_ms": opt_metric(opt, variant, 4194304),
            }
        )
    sources = [
        Path(__file__),
        PAPER / "generate_background_figure.py",
        PAPER / "generate_local_inspection_figures.py",
        PAPER / "generate_net_setup.py",
        PAPER / "generate_coyote_benchmark_setup.py",
        ROOT / "related_work/coyote-figure.pptx",
        ROOT / "related_work/[hls4ml] ML-Based Deep Bitstream Inspection for Serverless FPGAs .pptx",
    ]
    SOURCES.update(sources)
    summary = {
        "created": datetime.now().astimezone().isoformat(),
        "measurement_days": {"net": "2026-11-11", "optimizations": "2026-10-13"},
        "net_trials": len(rows),
        "admission": admission,
        "statistic_checks": CHECKS,
        "timing": {
            "net": "first accepted NET payload to FPGA verdict",
            "optimization": "accepted FPGA arm to verdict",
        },
        "net_statistics": [
            {"variant": v, "case": c, "round": r, "metric": m, **value}
            for (v, c, r, m), value in stats.items()
        ],
        "net_selected_trials": net_trials,
        "streaming_selected_trials": stream_trials,
        "streaming_values": [
            {
                "bytes": size,
                "buffering_ms": opt_metric(opt, OPT_IDS[0], size),
                "streaming_ms": opt_metric(opt, OPT_IDS[1], size),
                "reduction_percent": 100
                * (
                    1
                    - opt_metric(opt, OPT_IDS[1], size)
                    / opt_metric(opt, OPT_IDS[0], size)
                ),
            }
            for size in SIZES
        ],
        "reuse": reuse_configs,
        "net_resources": resources,
        "net_build_verification": build,
        "net_max_round_drift_percent": {
            v: max(
                abs(
                    (
                        metric(stats, v, c, round_id=2)
                        / metric(stats, v, c, round_id=1)
                        - 1
                    )
                    * 100
                )
                for c in inputs
            )
            for v in VARIANTS
        },
        "source_sha256": {str(p.relative_to(ROOT)): sha(p) for p in sorted(SOURCES)},
        "figures": CATALOG,
    }
    (OUTPUT / "net_journal_evidence.json").write_text(
        json.dumps(summary, indent=2) + "\n"
    )
    # The PowerPoint exports contain native shapes, not a flattened chart image.
    for entry in CATALOG:
        path = OUTPUT / (entry["stem"] + ".pptx")
        presentation = Presentation(path)
        assert not any(
            shape.shape_type == MSO_SHAPE_TYPE.PICTURE
            for slide in presentation.slides
            for shape in slide.shapes
        )
        assert len(presentation.slides[0].shapes) > 15
    print(
        json.dumps(
            {
                "figures": [entry["stem"] for entry in CATALOG],
                "checks": CHECKS,
                "net_trials": len(rows),
                "round_drift": summary["net_max_round_drift_percent"],
                "streaming": summary["streaming_values"],
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
