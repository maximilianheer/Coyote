#!/usr/bin/env python3
"""Real-input derivatives of the matched optimization plots.

Reads pinned October 13 measurements; emits only the two real-input ablation
figures. Existing NET figures and historical synthetic assets are untouched.
"""
import csv
import hashlib
import json
from datetime import datetime
from pathlib import Path

import numpy as np
from generate_net_journal_figures import (
    Diagram, title, legend, y_frame, text, rectangle, line, marker,
    BLUE, ORANGE, GREEN, INK, GRID, OPT_IDS, OPT, OUTPUT, ROOT,
)
from generate_local_inspection_figures import save

SIZES = [5540996, 12004440, 18876484, 30323588, 34162708, 41278872, 48540364, 55676772]
SOURCES = {}
FIGURES = []


def read_json(path):
    SOURCES[str(path.relative_to(ROOT))] = hashlib.sha256(path.read_bytes()).hexdigest()
    return json.loads(path.read_text())


def emit(diagram, stem, caption):
    save(diagram, stem, caption)
    FIGURES.append({"stem": stem, "caption": caption})


def opt_metric(opt, variant, size, name="arm_to_verdict_ms", stat="median"):
    return opt[variant]["statistics"][size][name][stat]


def load_real_data():
    campaign = read_json(OPT / "campaign.json")
    opt = {}
    for variant in OPT_IDS:
        folder = OPT / "jobs" / variant / "attempt_01/full"
        result = read_json(folder / "result.json")
        assert result["status"] == "passed"
        assert result["identity"]["bitstream_sha256"] == campaign["images"][variant]["bitstream_sha256"]
        path = folder / "derived.csv"
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        assert digest == result["files"]["derived.csv"]
        SOURCES[str(path.relative_to(ROOT))] = digest
        with path.open() as handle:
            rows = [row for row in csv.DictReader(handle)
                    if row["scope"] == "resident" and row["warmup"] == "0"
                    and row["case_id"] in {f"real_{size}" for size in SIZES}]
        statistics = {}
        for size in SIZES:
            selected = [row for row in rows if row["case_id"] == f"real_{size}"]
            assert len(selected) == 200
            summary = next(row for row in result["summaries"]
                           if row["scope"] == "resident" and row["case_id"] == f"real_{size}")
            statistics[size] = {}
            for metric in ["arm_to_verdict_ms", "preprocess_ms", "inference_ms"]:
                values = [float(row[metric]) for row in selected]
                stats = {"median": float(np.median(values)),
                         "p95": float(np.percentile(values, 95))}
                for name, value in stats.items():
                    assert np.isclose(value, summary["metrics"][metric][name], rtol=1e-12)
                statistics[size][metric] = stats
        opt[variant] = {"rows": rows, "statistics": statistics,
                        "resources": campaign["images"][variant]["resources"]["wrapper"]}
    return opt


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
        6,
        [0, 2, 4, 6],
    )
    for i, size in enumerate(SIZES):
        center = 0.9 + (i + 0.5) * 9.7 / len(SIZES)
        for offset, variant, color in [
            (-0.16, OPT_IDS[0], ORANGE),
            (0.16, OPT_IDS[1], BLUE),
        ]:
            median = opt_metric(opt, variant, size)
            p95 = opt_metric(opt, variant, size, stat="p95")
            rectangle(
                d,
                f"{variant} {size} median",
                center + offset - 0.13,
                y(median),
                0.26,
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
                center + offset - 0.28,
                y(max(median, p95)) - 0.28,
                0.56,
                0.24,
                11,
            )
        text(d, f"R{i + 1}\n{size / 2**20:.2f} MiB", center - 0.6, 3.8, 1.2, 0.43, 12)
    text(
        d,
        "B  Measured scheduling for R1 (5.28 MiB)",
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
            r for r in opt[variant]["rows"] if r["case_id"] == "real_5540996"
        ]
        row = min(
            choices,
            key=lambda r: abs(
                float(r["arm_to_verdict_ms"]) - opt_metric(opt, variant, 5540996)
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
        "real_bitstream_streaming",
        "Matched October13 optimization experiment, conducted before networking integration. Each bar has 200 measured resident-input trials; timing is accepted FPGA arm to verdict. Bottom lanes use nearest-median trials from that same cohort. CNN span includes input waiting; pixels and CNN overlap only in Streaming. These data quantify the local optimization, not a separately measured NET buffering ablation.",
    )
    return selected


def reuse(opt):
    """Match the stacked panels and visual scale of the real-input plots."""
    d = Diagram(width=11, height=7.9)
    title(d, "Arithmetic reuse: resources and latency")
    text(d, "U55C · R1 (5.28 MiB) · 200 trials per configuration",
         0.6, 0.65, 9.8, 0.30, 15)
    labels = ["Streaming", "B2", "Broader B2", "Aggressive B2"]
    variants = OPT_IDS[1:]
    left, width = 0.9, 9.2
    top, height = 1.42, 2.10
    maximum = 1600
    ticks = [0, 400, 800, 1200, 1600]
    y = y_frame(d, "A  Routed wrapper DSPs", left, top, width, height,
                maximum, ticks)
    for i, (variant, label) in enumerate(zip(variants, labels)):
        center = left + (i + 0.5) * width / len(variants)
        count = opt[variant]["resources"]["DSP"]
        rectangle(d, label + " DSP", center - 0.30, y(count),
                  0.60, y(0) - y(count), BLUE)
        text(d, f"{count} ({count / 9024 * 100:.2f}%)",
             center - 0.95, y(count) - 0.31, 1.9, 0.25, 13)
        text(d, label, center - 1.05, 3.65, 2.1, 0.30, 13)
    line(d, "Device utilization axis", left + width, top,
         left + width, top + height)
    for count in ticks:
        text(d, f"{count / 9024 * 100:.1f}%", 10.17, y(count) - 0.12,
             0.70, 0.24, 13)
    text(d, "U55C utilization", 8.72, 1.02, 2.15, 0.28, 13)
    text(d, "Reuse configuration", 2.5, 4.10, 6.0, 0.25, 14)

    top, height = 5.18, 1.79
    ymin, ymax = 1.095, 1.125
    xmin, xmax = 600, 1400
    text(d, "B  Accepted arm → verdict (ms; truncated axis)", left, top - 0.4,
         width, 0.28, 17, True, align="left")

    def position_x(count):
        return left + (count - xmin) / (xmax - xmin) * width

    def position_y(latency):
        return top + height - (latency - ymin) / (ymax - ymin) * height

    for value in [1.095, 1.10, 1.11, 1.12]:
        line(d, f"Latency grid {value}", left, position_y(value),
             left + width, position_y(value), GRID)
        tick_label = "1.095" if value == ymin else f"{value:.2f}"
        text(d, tick_label, left - 0.58, position_y(value) - 0.12,
             0.50, 0.24, 13)
    line(d, "Tradeoff x axis", left, top + height, left + width, top + height)
    line(d, "Tradeoff y axis", left, top, left, top + height)
    for count in [600, 800, 1000, 1200, 1400]:
        text(d, str(count), position_x(count) - 0.35, 7.08, 0.70, 0.25, 13)

    points = []
    for variant in variants:
        count = opt[variant]["resources"]["DSP"]
        latency = opt_metric(opt, variant, SIZES[0])
        points.append((position_x(count), position_y(latency)))
    for start, end in zip(points, points[1:]):
        line(d, "Reuse tradeoff", *start, *end, BLUE)
    for point, label in zip(points, labels):
        marker(d, label + " median", *point, "o", BLUE, 0.065)
        if label == "Aggressive B2":
            label_x, label_y = point[0] + 0.12, point[1] - 0.35
        elif label == "Broader B2":
            label_x, label_y = point[0] + 0.08, point[1] + 0.14
        else:
            label_x, label_y = point[0] - 0.85, point[1] - 0.35
        text(d, label, label_x, label_y, 1.70, 0.27, 13)

    text(d, "DSP count", 2.5, 7.40, 6.0, 0.25, 14)
    text(d, "Points show medians; lines connect tested configurations, not interpolated results.",
         0.50, 7.68, 10.0, 0.22, 13)
    emit(
        d,
        "real_bitstream_reuse",
        "Matched October 13 optimization cohort. Top bars show routed wrapper "
        "DSP counts and percentages of 9024 U55C DSPs. The bottom panel shows "
        "median accepted-arm-to-verdict latency for 200 measured R1 trials "
        "(5.28 MiB) versus DSP count. Its latency axis is intentionally truncated. "
        "Lines connect discrete configurations, not interpolated predictions. "
        "Weights and FIFO settings are unchanged across these configurations.",
    )



def main():
    opt = load_real_data()
    selected = streaming(opt)
    reuse(opt)
    net = read_json(OUTPUT / "net_journal_evidence.json")
    rows = [row for row in net["net_statistics"] if row["case"].startswith("real_")]
    drift = {}
    for variant in ("OPT12", "OPT17"):
        values = []
        for size in SIZES:
            rounds = {row["round"]: row["median"] for row in rows
                      if row["variant"] == variant and row["case"] == f"real_{size}"
                      and row["metric"] == "verdict_ms"}
            values.append(abs(rounds[2] / rounds[1] - 1) * 100)
        drift[variant] = max(values)
    evidence = {
        "created": datetime.now().astimezone().isoformat(),
        "input_bytes": SIZES,
        "net_measured_calls": 6400,
        "net_excluded_warmups": 640,
        "net_max_real_round_drift_percent": drift,
        "optimization_trials_per_input_variant": 200,
        "timing": "accepted FPGA arm to verdict, pre-networking optimization campaign",
        "statistics": {variant: data["statistics"] for variant, data in opt.items()},
        "resources": {variant: data["resources"] for variant, data in opt.items()},
        "streaming_selected_trials": selected,
        "figures": FIGURES,
        "sources": SOURCES,
        "generator_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
    }
    (OUTPUT / "real_bitstream_optimization_evidence.json").write_text(json.dumps(evidence, indent=2) + "\n")
    print(json.dumps({"round_drift": drift, "streaming_reductions": [
        100 * (1 - opt_metric(opt, OPT_IDS[1], size) / opt_metric(opt, OPT_IDS[0], size))
        for size in SIZES], "reuse_R1": [opt_metric(opt, v, SIZES[0]) for v in OPT_IDS[1:]]}, indent=2))


if __name__ == "__main__":
    main()
